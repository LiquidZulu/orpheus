/* Plays takes while they render.
 *
 * A take arrives as blocks of a few seconds, in any order. The player puts the
 * ones it needs next back to back on the audio clock, going round when there
 * is a loop, and waits when it reaches one that isn't there yet. It moves to a
 * new take without stopping: the old one keeps playing until the new one can
 * take over at the same position.
 */
"use strict";

const LOOKAHEAD_S = 12;   // how far ahead of the playhead blocks are fetched
const SCHEDULE_S = 3;     // ... and put on the audio clock
const FADE_OUT_S = 0.004; // at the end of a loop, against clicks
const FADE_IN_S = 0.001;  // and at its start: short, for the sake of a drum on the one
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
    this.loop = null;           // { start, end } in seconds
    this.playing = false;
    this.pieces = [];           // what is on the clock: { at, from, length, block, source }
    this.cursor = null;         // what comes after it: { at, position }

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
    if (this.gain == null || !this.playing) param.value = gain / HEADROOM;
    else param.setTargetAtTime(gain / HEADROOM, this.ctx.currentTime, 0.2);
    this.gain = gain;
  }

  blockAt(position) {
    return Math.min(Math.floor(position / this.blockS), this.count - 1);
  }

  /* To the sample, so that neighbouring pieces meet exactly. */
  exact(seconds) {
    return Math.round(seconds * this.info.sample_rate) / this.info.sample_rate;
  }

  /* Where playing on from `position` has to stop or go round. */
  limit(position) {
    return this.loop && position < this.loop.end - 1e-6
      ? Math.min(this.loop.end, this.duration) : this.duration;
  }

  /* The position `seconds` after `position`. */
  advance(position, seconds) {
    const limit = this.limit(position);
    const on = position + seconds;
    if (on < limit) return on;
    return limit < this.duration || this.loop?.end >= this.duration
      ? this.loop.start + (on - limit) % (limit - this.loop.start) : this.duration;
  }

  /* The blocks played in the next while, in order. */
  upcoming(position) {
    const blocks = new Set();
    for (let left = LOOKAHEAD_S; left > 0;) {
      const limit = this.limit(position);
      const i = this.blockAt(position + 1e-6);
      blocks.add(i);
      const end = Math.min((i + 1) * this.blockS, limit);
      left -= Math.max(end - position, 1e-3);
      position = end;
      if (end < limit - 1e-6) continue;
      if (!this.loop || limit !== Math.min(this.loop.end, this.duration)) break;
      position = this.loop.start;
    }
    return blocks;
  }

  /* Load what comes next; true if it can play from `position` now. */
  prepare(position) {
    this.needed = this.upcoming(position);
    for (const i of this.needed) {
      if (this.progress[i] === 1 && !this.buffers.has(i)) this.fetchBlock(i);
    }
    return this.gain != null && !!this.buffers.get(this.blockAt(position + 1e-6));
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
      if (!this.needed?.has(old) && old !== i) this.buffers.delete(old);
    }
  }

  start(position, when) {
    this.stop(when);
    this.playing = true;
    this.cursor = { at: this.exact(when), position: this.exact(position) };
    this.schedule();
  }

  /* Put loaded audio on the clock, `ahead` seconds of it. */
  schedule(ahead = SCHEDULE_S) {
    const { ctx, cursor } = this;
    const now = ctx.currentTime;
    this.pieces = this.pieces.filter((p, i) => i === this.pieces.length - 1 || p.at + p.length > now);
    while (cursor.at < now + ahead && cursor.position < this.duration - 1e-6) {
      const { at, position } = cursor;
      const limit = this.limit(position);
      const block = this.blockAt(position + 1e-6);
      const buffer = this.buffers.get(block);
      if (!buffer) return;
      const end = Math.min((block + 1) * this.blockS, limit);
      const length = end - position;
      const round = this.loop && Math.abs(end - Math.min(this.loop.end, this.duration)) < 1e-6
        && position < this.loop.end;
      // a tab in the background may come late: drop what should have sounded
      const late = Math.max(0, now - at);
      if (late < length) {
        const source = ctx.createBufferSource();
        source.buffer = buffer;
        const seam = ctx.createGain();
        if (cursor.seam) {
          seam.gain.setValueAtTime(0, at);
          seam.gain.linearRampToValueAtTime(1, at + FADE_IN_S);
        }
        if (round) {
          seam.gain.setValueAtTime(1, Math.max(at + length - FADE_OUT_S, at + (cursor.seam ? FADE_IN_S : 0)));
          seam.gain.linearRampToValueAtTime(0, at + length);
        }
        source.connect(seam).connect(this.loudness);
        source.start(at + late, position - block * this.blockS + late, length - late);
        source.onended = () => seam.disconnect();
        this.pieces.push({ at, from: position, length, source });
      }
      cursor.at = at + length;
      cursor.position = round ? this.loop.start : end;
      cursor.seam = round;
    }
  }

  get position() {
    const now = this.ctx.currentTime;
    const piece = this.pieces.findLast((p) => p.at <= now) || this.pieces[0];
    if (!piece) return this.cursor.position;
    // a start is scheduled slightly ahead: until then, still where it starts
    return piece.from + Math.max(0, Math.min(now - piece.at, piece.length));
  }

  /* True once everything on the clock has been played. */
  get ranOut() {
    return this.ctx.currentTime >= this.cursor.at - 0.01;
  }

  stop(when = 0) {
    for (const { source } of this.pieces) source.stop(when);
    this.pieces = [];
    this.playing = false;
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
    this.loop = null;      // { start, end } in seconds: play this over and over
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
    this.bus = this.ctx.createGain(); // everything, before the volume
    this.bus.connect(this.volumeNode);
    this.analyser = this.ctx.createAnalyser();
    this.analyser.fftSize = 4096;
    this.analyser.smoothingTimeConstant = 0;
    this.bus.connect(this.analyser);
  }

  set volume(v) {
    this.volumeValue = v;
    if (this.ctx) this.volumeNode.gain.setTargetAtTime(v, this.ctx.currentTime, 0.02);
  }

  /* The take the screen should show: the newest one. */
  get shown() { return this.next || this.deck; }
  get sounding() { return !!this.deck?.playing; }
  get waiting() { return this.wantsPlay && !!this.shown && !this.sounding; }

  get position() {
    return this.sounding ? this.deck.position : this.held;
  }

  /* What the renderer should know about what is wanted first. */
  get aims() {
    return { ...this.ratio, loop: this.loop && [this.loop.start, this.loop.end] };
  }

  /* Go on with this take from where the playhead is, or from `position`. */
  load(info, position = null) {
    this.init();
    if (this.wantsPlay) this.ctx.resume();
    const deck = new Deck(this.ctx, this.bus, this.curve, info);
    deck.loop = this.loop;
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
    if (!deck.playing) {
      if (deck.prepare(position)) {
        deck.start(position, this.ctx.currentTime + 0.03);
        this.onchange();
      }
      return;
    }
    deck.prepare(position);
    deck.schedule();
    if (!deck.ranOut) return;
    if (deck.cursor.position >= deck.duration - 0.01) {
      this.halt(0);
      this.wantsPlay = false;
      this.finished = true;
    } else {
      this.halt(deck.cursor.position); // caught up with the renderer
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
      next.start(this.jump == null && this.sounding ? next.advance(at, lead) : at, when);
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

  /* Loop this stretch; null to stop looping. Going on where it is, unless
   * that is outside. */
  setLoop(loop) {
    const deck = this.shown;
    if (loop && deck) {
      loop = { start: deck.exact(Math.max(0, loop.start)),
               end: deck.exact(Math.min(loop.end, deck.duration)) };
      if (loop.end - loop.start < 0.05) loop = null;
    }
    this.loop = loop;
    for (const d of [this.deck, this.next]) if (d) d.loop = loop;
    const position = this.position;
    if (loop && (position < loop.start || position >= loop.end)) {
      this.finished = false;
      this.seek(loop.start);
      return;
    }
    if (this.sounding) { // what is on the clock already may go the wrong way
      const lead = 0.03;
      this.deck.start(this.deck.advance(position, lead), this.ctx.currentTime + lead);
    }
    if (deck && !deck.done) this.aim(deck, position);
    this.onchange();
  }

  aim(deck, playhead) {
    return fetch("/api/playhead", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ take: deck.info.take, playhead, ...this.aims }),
    });
  }

  /* Return to an earlier take, finishing it if it was left half rendered. */
  async recall(info, position = null) {
    const res = await this.aim({ info }, position ?? this.position);
    if (!res.ok) return this.onerror((await res.json()).error);
    this.load(info, position);
  }
}
