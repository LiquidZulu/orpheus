/* Plays takes while they render.
 *
 * A take arrives as blocks of a few seconds, in any order. The player schedules the ones
 * around the playhead back to back on the audio clock, waits when it reaches
 * one that isn't there yet, and moves to a new take without stopping: the old
 * one keeps playing until the new one can take over at the same position.
 */
"use strict";

const LOOKAHEAD_S = 12;   // how far past the playhead blocks are fetched and scheduled
const KEEP_S = 60;        // how much decoded audio is held per take (0.35 MB a second)
const SWITCH_S = 0.08;    // crossfade between takes
const HEADROOM = 4;       // the limiter's input range, in multiples of full scale

/* Same curve as `limit` in native/src/block.rs, so this sounds like the export. */
function limiterCurve() {
  const knee = 0.8, room = 0.891 - knee, n = 65537;
  const curve = new Float32Array(n);
  for (let i = 0; i < n; i++) {
    const x = (2 * i / (n - 1) - 1) * HEADROOM;
    const over = Math.abs(x) - knee;
    curve[i] = over <= 0 ? x : Math.sign(x) * (knee + room * Math.tanh(over / room));
  }
  return curve;
}

/* One take: its blocks, its loudness, and what is scheduled of it. */
class Deck {
  constructor(ctx, out, curve, info) {
    this.ctx = ctx;
    this.info = info;
    this.duration = info.frames / info.sample_rate;
    this.blockS = info.block_frames / info.sample_rate;
    this.count = Math.ceil(info.frames / info.block_frames);
    this.progress = new Array(this.count).fill(0);
    this.gain = null;
    this.done = false;
    this.buffers = new Map();   // block -> AudioBuffer, or null while loading
    this.sources = new Map();   // block -> scheduled source
    this.origin = null;         // audio-clock time of the song's start; null when stopped

    this.loudness = ctx.createGain();
    this.limiter = ctx.createWaveShaper();
    this.limiter.curve = curve;
    this.fader = ctx.createGain();
    this.fader.gain.value = info.level;
    this.loudness.connect(this.limiter).connect(this.fader).connect(out);
  }

  setGain(gain) {
    if (gain == null || gain === this.gain) return;
    const param = this.loudness.gain;
    // the estimate sharpens as blocks finish: glide, don't jump
    if (this.gain == null || this.origin == null) param.value = gain / HEADROOM;
    else param.setTargetAtTime(gain / HEADROOM, this.ctx.currentTime, 0.2);
    this.gain = gain;
  }

  blockAt(position) {
    return Math.min(Math.floor(position / this.blockS), this.count - 1);
  }

  /* Load the blocks around `position`; true if it can play from there now. */
  prepare(position) {
    const at = this.blockAt(position);
    for (let i = at; i <= Math.min(this.blockAt(position + LOOKAHEAD_S), this.count - 1); i++) {
      if (this.progress[i] === 1 && !this.buffers.has(i)) this.fetchBlock(i);
    }
    return this.gain != null && !!this.buffers.get(at);
  }

  async fetchBlock(i) {
    this.buffers.set(i, null);
    try {
      const res = await fetch(`/api/block?take=${this.info.take}&i=${i}`);
      if (!res.ok) throw new Error(res.statusText);
      const raw = new Float32Array(await res.arrayBuffer());
      const buffer = this.ctx.createBuffer(2, raw.length / 2, this.info.sample_rate);
      const [l, r] = [buffer.getChannelData(0), buffer.getChannelData(1)];
      for (let k = 0, f = 0; k < raw.length; k += 2, f++) { l[f] = raw[k]; r[f] = raw[k + 1]; }
      this.buffers.set(i, buffer);
    } catch {
      this.buffers.delete(i); // the next tick tries again
    }
    for (const old of this.buffers.keys()) {
      if (this.buffers.size * this.blockS <= KEEP_S) break;
      if (!this.sources.has(old) && old !== i) this.buffers.delete(old);
    }
  }

  start(position, when) {
    this.stop(when);
    this.origin = when - position;
    this.from = position;
    this.schedule(position);
  }

  /* Queue loaded blocks from `position` on; returns how far the song can play. */
  schedule(position) {
    for (let i = this.blockAt(position); i < this.count; i++) {
      if (this.sources.has(i)) continue;
      const buffer = this.buffers.get(i);
      if (!buffer) return i * this.blockS;
      const begins = this.origin + i * this.blockS;
      const from = Math.max(begins, this.origin + position, this.ctx.currentTime);
      const source = this.ctx.createBufferSource();
      source.buffer = buffer;
      source.connect(this.loudness);
      source.start(from, from - begins);
      source.onended = () => {
        if (this.sources.get(i) === source) this.sources.delete(i);
        source.disconnect();
      };
      this.sources.set(i, source);
    }
    return this.duration;
  }

  stop(when = 0) {
    for (const source of this.sources.values()) source.stop(when);
    this.sources.clear();
    this.origin = null;
  }

  fade(from, to, when) {
    const g = this.fader.gain;
    g.cancelScheduledValues(when);
    g.setValueAtTime(from * this.info.level, when);
    g.linearRampToValueAtTime(to * this.info.level, when + SWITCH_S);
  }

  dispose() {
    this.events?.close();
    this.fader.disconnect();
  }
}

class Player {
  /* `onchange()` after anything visible changed; `onerror(message)`. */
  constructor({ onchange, onerror }) {
    this.onchange = onchange;
    this.onerror = onerror;
    this.deck = null;      // the take being heard
    this.next = null;      // the take that will replace it as soon as it can
    this.wantsPlay = true; // until the user pauses
    this.held = 0;         // position while not sounding
    this.ratio = { back: 1, forward: 2 };
    this.volumeValue = 1;
    setInterval(() => this.tick(), 40);
  }

  init() {
    if (this.ctx) return;
    this.ctx = new AudioContext({ sampleRate: 44100 });
    this.curve = limiterCurve();
    this.volumeNode = this.ctx.createGain();
    this.volumeNode.gain.value = this.volumeValue;
    this.volumeNode.connect(this.ctx.destination);
  }

  set volume(v) {
    this.volumeValue = v;
    if (this.ctx) this.volumeNode.gain.setTargetAtTime(v, this.ctx.currentTime, 0.02);
  }

  /* The take the screen should show: the newest one. */
  get shown() { return this.next || this.deck; }
  get sounding() { return this.deck?.origin != null; }
  get waiting() { return this.wantsPlay && !!this.shown && !this.sounding; }

  get position() {
    if (!this.sounding) return this.held;
    // a start is scheduled slightly ahead: until then, still where it starts
    const at = Math.max(this.ctx.currentTime - this.deck.origin, this.deck.from);
    return Math.min(at, this.deck.duration);
  }

  /* Go on with this take from where the playhead is, or from `position`. */
  load(info, position = null) {
    this.init();
    if (this.wantsPlay) this.ctx.resume();
    const deck = new Deck(this.ctx, this.volumeNode, this.curve, info);
    this.next?.dispose();
    this.next = deck;
    this.jump = position; // where to enter it; null: wherever the old one is
    if (this.entry(deck) >= deck.duration) this.jump = 0;
    this.listen(deck);
    this.onchange();
  }

  entry(deck) {
    const at = this.jump ?? this.position;
    return at >= deck.duration ? 0 : at;
  }

  listen(deck) {
    deck.events?.close();
    const events = deck.events = new EventSource(`/api/events?take=${deck.info.take}`);
    events.onmessage = (msg) => {
      const state = JSON.parse(msg.data);
      deck.progress = state.progress;
      deck.setGain(state.gain);
      deck.done = state.done;
      if (state.done || state.error) events.close();
      if (state.error) this.onerror(state.error);
      this.tick();
      this.onchange();
    };
    events.onerror = () => {
      if (events.readyState === EventSource.CLOSED) this.onerror("lost the studio server");
    };
  }

  tick() {
    if (!this.ctx) return;
    this.takeOver();
    const deck = this.deck;
    if (!deck || !this.wantsPlay) return;
    const position = this.position;
    if (deck.origin == null) {
      if (deck.prepare(position)) {
        deck.start(position, this.ctx.currentTime + 0.03);
        this.onchange();
      }
      return;
    }
    deck.prepare(position);
    const playable = deck.schedule(position);
    if (position >= deck.duration - 0.01) {
      this.halt(0);
      this.wantsPlay = false;
      this.finished = true;
    } else if (position >= playable - 0.01) {
      this.halt(playable); // caught up with the renderer
    }
  }

  halt(position) {
    this.deck.stop();
    this.held = position;
    this.onchange();
  }

  /* Move to the next take once its audio at the playhead is loaded. */
  takeOver() {
    const next = this.next;
    if (!next) return;
    const old = this.deck;
    const lead = 0.05;
    const at = this.entry(next);
    if (!next.prepare(at)) return;
    if (this.wantsPlay) {
      const when = this.ctx.currentTime + lead;
      next.start(this.jump == null && this.sounding ? Math.min(at + lead, next.duration) : at, when);
      next.fade(0, 1, when);
      if (old) {
        old.fade(1, 0, when);
        old.stop(when + SWITCH_S);
      }
    } else {
      this.held = at;
    }
    if (old) setTimeout(() => old.dispose(), 500);
    this.deck = next;
    this.next = null;
    this.jump = null;
    this.onchange();
  }

  toggle() {
    if (!this.shown) return;
    if (this.wantsPlay) {
      this.wantsPlay = false;
      this.held = this.position;
      this.deck?.stop();
    } else {
      this.wantsPlay = true;
      this.ctx.resume();
    }
    this.finished = false;
    this.onchange();
  }

  /* Play from here, and have the renderer work outward from here. */
  seek(position) {
    const deck = this.shown;
    if (!deck) return;
    position = Math.max(0, Math.min(position, deck.duration - 0.05));
    if (this.next && this.jump != null) {
      this.jump = position; // another song is still playing: leave it be
    } else {
      this.deck?.stop();
      this.held = position;
    }
    if (!deck.done) this.aim(deck, position);
    this.tick();
    this.onchange();
  }

  aim(deck, playhead) {
    return fetch("/api/playhead", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ take: deck.info.take, playhead, ...this.ratio }),
    });
  }

  /* Return to an earlier take, finishing it if it was left half rendered. */
  async recall(info, position = null) {
    const res = await this.aim({ info }, position ?? this.position);
    if (!res.ok) return this.onerror((await res.json()).error);
    this.load(info, position);
  }
}
