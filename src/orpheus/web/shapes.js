/* Settings shown as the shape they make together: an equalizer over the
 * sound's live spectrum, an envelope, an arrangement, a drum hit... They are
 * pictures to drag by their points, with a knob beside them for each setting. (One setting by itself is a knob, or one of looks.js.) */
"use strict";

const SAMPLE_RATE = 44100;
const [LOWEST, HIGHEST] = [20, 20000]; // Hz, the axis of every spectrum

const hzAt = (t) => LOWEST * (HIGHEST / LOWEST) ** t;
const atHz = (hz) => Math.log(hz / LOWEST) / Math.log(HIGHEST / LOWEST);
const fmtHz = (hz) => (hz >= 1000 ? `${+(hz / 1000).toPrecision(3)}k` : `${Math.round(hz)}`);

/* ----------------------------------------------------- the sound right now */

/* Windowed FFT magnitudes, in dB, of 4096 samples (a full-scale sine is 0). */
const FFT_SIZE = 4096;
const fft = (() => {
  const n = FFT_SIZE;
  const bits = Math.log2(n);
  const order = Uint16Array.from({ length: n }, (_, i) => {
    let r = 0;
    for (let b = 0; b < bits; b++) r |= ((i >> b) & 1) << (bits - 1 - b);
    return r;
  });
  const window = Float32Array.from({ length: n }, (_, i) => 0.5 - 0.5 * Math.cos(2 * Math.PI * i / n));
  const cos = Float32Array.from({ length: n / 2 }, (_, i) => Math.cos(2 * Math.PI * i / n));
  const sin = Float32Array.from({ length: n / 2 }, (_, i) => -Math.sin(2 * Math.PI * i / n));
  const [re, im] = [new Float32Array(n), new Float32Array(n)];
  return (samples) => {
    for (let i = 0; i < n; i++) { re[order[i]] = (samples[i] || 0) * window[i]; im[i] = 0; }
    for (let size = 2; size <= n; size *= 2) {
      const half = size / 2;
      for (let at = 0; at < n; at += size) {
        for (let k = 0, w = 0; k < half; k++, w += n / size) {
          const [i, j] = [at + k, at + k + half];
          const x = re[j] * cos[w] - im[j] * sin[w];
          const y = re[j] * sin[w] + im[j] * cos[w];
          re[j] = re[i] - x; im[j] = im[i] - y;
          re[i] += x; im[i] += y;
        }
      }
    }
    return Float32Array.from({ length: n / 2 }, (_, i) =>
      10 * Math.log10((re[i] ** 2 + im[i] ** 2) * (4 / n) ** 2 + 1e-14));
  };
})();

/* What is heard at the playhead: of one part, from its track; or of the whole
 * song, from the player. */
const listening = {
  pieces: new Map(), // "track/i" -> mono samples, or null while loading

  /* `length` samples up to the playhead, or null. */
  samples(part, length) {
    if (!part) {
      if (!player.analyser || !player.sounding) return null;
      const all = new Float32Array(player.analyser.fftSize);
      player.analyser.getFloatTimeDomainData(all);
      return all.subarray(all.length - length);
    }
    const info = player.deck?.info;
    if (!info?.tracks_made[part] || !player.sounding) return null;
    const end = Math.round(player.position * SAMPLE_RATE);
    const i = Math.floor(end / info.track_frames);
    const now = this.piece(info, part, i);
    if ((end % info.track_frames) / info.track_frames > 0.5) this.piece(info, part, i + 1);
    if (!now) return null;
    const at = end - i * info.track_frames;
    return at < length ? now.subarray(0, length) : now.subarray(at - length, at);
  },

  piece(info, part, i) {
    // by track, not take: an unchanged part needs no second look
    const key = `${info.tracks_made[part]}/${i}`;
    if (this.pieces.has(key)) return this.pieces.get(key);
    this.pieces.set(key, null);
    fetch(`/api/track?take=${info.take}&part=${part}&i=${i}`)
      .then((r) => (r.ok ? r.arrayBuffer() : Promise.reject()))
      .then((raw) => {
        const stereo = new Float32Array(raw);
        this.pieces.set(key, Float32Array.from({ length: stereo.length / 2 },
          (_, k) => (stereo[2 * k] + stereo[2 * k + 1]) / 2));
        for (const old of this.pieces.keys()) if (this.pieces.size > 6) this.pieces.delete(old);
      })
      // past the end, or not rendered yet: ask again in a while
      .catch(() => setTimeout(() => this.pieces.delete(key), 500));
    return null;
  },
};

/* A spectrum that falls slowly, drawn behind a curve. */
class Spectrum {
  constructor(part) { this.part = part; this.levels = new Float32Array(120).fill(-120); }

  draw(g, w, h, tint) {
    const samples = listening.samples(this.part, FFT_SIZE);
    const bins = samples && fft(samples);
    const n = this.levels.length;
    for (let i = 0; i < n; i++) {
      let level = -120;
      if (bins) {
        const from = hzAt(i / n) / SAMPLE_RATE * FFT_SIZE;
        const to = Math.max(from + 1, hzAt((i + 1) / n) / SAMPLE_RATE * FFT_SIZE);
        for (let b = Math.floor(from); b < to && b < bins.length; b++) level = Math.max(level, bins[b]);
      }
      this.levels[i] = Math.max(level, this.levels[i] - (bins ? 1.2 : 2));
    }
    const top = Math.max(this.top || -40, ...this.levels) ;
    this.top = Math.max(-60, top - 0.05); // follows how loud the part is
    g.beginPath();
    g.moveTo(0, h);
    this.levels.forEach((level, i) =>
      g.lineTo((i + 0.5) / n * w, h - h * 0.92 * clamp((level - this.top + 72) / 72, 0, 1)));
    g.lineTo(w, h);
    g.fillStyle = tint;
    g.fill();
  }
}

/* ----------------------------------------------------------------- pictures */
const pictures = new Set(); // on the page, drawn every frame

/* A canvas that redraws itself: `draw(g, w, h)`. */
function picture(className, label, draw) {
  const canvas = el("canvas", { className, role: "img", "aria-label": label });
  pictures.add({ canvas, draw });
  return canvas;
}

function drawPictures() {
  for (const p of pictures) {
    if (!p.canvas.isConnected) { if (p.seen) pictures.delete(p); continue; }
    p.seen = true;
    if (p.canvas.offsetParent === null) continue;
    const { top, bottom } = p.canvas.getBoundingClientRect();
    if (bottom < 0 || top > innerHeight) continue;
    const { g, w, h } = sized(p.canvas);
    g.clearRect(0, 0, w, h);
    p.draw(g, w, h);
  }
}

function gridHz(g, w, h) {
  g.font = "10px ui-monospace, monospace";
  g.textBaseline = "alphabetic";
  for (const hz of [50, 100, 200, 500, 1000, 2000, 5000, 10000]) {
    const x = atHz(hz) * w;
    g.fillStyle = "#ffffff0d";
    g.fillRect(x, 0, 1, h);
    g.fillStyle = "#6d788c";
    g.fillText(fmtHz(hz), x + 3, h - 4);
  }
}

function dot(g, x, y, { fill, selected, text }) {
  g.beginPath();
  g.arc(x, y, selected ? 8 : 6.5, 0, 2 * Math.PI);
  g.fillStyle = fill;
  g.fill();
  g.lineWidth = selected ? 2 : 1;
  g.strokeStyle = selected ? "#fff" : "#0e1116";
  g.stroke();
  if (!text) return;
  g.fillStyle = "#0e1116";
  g.font = "bold 9px ui-monospace, monospace";
  g.textAlign = "center";
  g.textBaseline = "middle";
  g.fillText(text, x, y + 0.5);
  g.textAlign = "left";
}

/* Points on a picture that follow the pointer. `points()` lists them as
 * { x, y, ... } in pixels; `move(point, x, y)` returns the settings for one
 * dragged there. With `anywhere`, the only point comes to the pointer. Shift
 * makes the point go a tenth as far as the pointer. */
function draggable(canvas, { points, move, anywhere = false, select = () => {}, miss = () => {} }) {
  const where = (e) => {
    const { left, top } = canvas.getBoundingClientRect();
    return [e.clientX - left, e.clientY - top];
  };
  const nearest = (e, reach = 18) => {
    const [x, y] = where(e);
    return points().map((p) => ({ p, far: Math.hypot(p.x - x, p.y - y) }))
      .filter(({ far }) => far < reach).sort((a, b) => a.far - b.far)[0]?.p;
  };
  let held = null;
  let undo = null;
  const follow = () => {
    held.moved = true;
    store.setAll(move(held, held.x, held.y), true);
  };
  canvas.addEventListener("pointerdown", (e) => {
    if (e.button) return;
    held = nearest(e, anywhere ? Infinity : 18);
    select(held);
    if (!held) return;
    store.at = automation.now;
    undo = store.snapshot();
    dragging = true;
    canvas.setPointerCapture(e.pointerId);
    held.last = where(e);
    if (nearest(e)) return; // taken hold of where it is: no jump
    [held.x, held.y] = held.last;
    follow();
  });
  canvas.addEventListener("pointermove", (e) => {
    canvas.style.cursor = held ? "grabbing" : nearest(e) ? "grab" : "";
    if (!held) return;
    const at = where(e);
    const pace = e.shiftKey ? 0.1 : 1;
    held.x += (at[0] - held.last[0]) * pace;
    held.y += (at[1] - held.last[1]) * pace;
    held.last = at;
    follow();
  });
  const drop = (cancelled) => {
    if (!held) return;
    const { moved } = held;
    held = null;
    dragging = false;
    if (cancelled === true) store.restore(undo);
    else if (moved) store.setAll({}); // the same settings, now for good
    store.at = null;
  };
  canvas.addEventListener("pointerup", drop);
  canvas.addEventListener("pointercancel", drop);
  document.addEventListener("keydown", (e) => { if (held && e.key === "Escape") drop(true); });
  canvas.addEventListener("dblclick", (e) => miss(nearest(e), ...where(e)));
  return { nearest };
}

/* A picture with its name, and knobs beside it, as one control. */
function shapeControl(item, paths, canvas, extras, show = () => {}) {
  const label = el("label", { textContent: item.label,
    title: "double-click: back to the doc's values" });
  label.addEventListener("dblclick", () => store.reset(paths));
  return register(el("div", { className: "shape" }, label,
    el("div", { className: "beside" }, canvas, extras)), item.path, paths, show);
}

const partOf = (path) => path.match(/^parts\.(\w+)/)?.[1] || null;
const tintOf = (part, alpha) => (part ? color(part, 60, alpha) : `hsl(168 36% 54% / ${alpha})`);

/* -------------------------------------------------------------- equalizer */
const EQ_DB = 24; // top and bottom of the picture

/* |H|^2 of a second-order section at `hz`. */
function power([b0, b1, b2], [a0, a1, a2], hz) {
  const w = 2 * Math.PI * hz / SAMPLE_RATE;
  const [c1, c2] = [2 * Math.cos(w), 2 * Math.cos(2 * w)];
  const of = (x, y, z) => x * x + y * y + z * z + (x * y + y * z) * c1 + x * z * c2;
  return of(b0, b1, b2) / of(a0, a1, a2);
}

/* The same filters as native/src/fx.rs. */
function cutFilter(kind, hz) {
  const w = 2 * Math.PI * Math.min(hz, SAMPLE_RATE * 0.49) / SAMPLE_RATE;
  const [c, alpha] = [Math.cos(w), Math.sin(w) / Math.SQRT2];
  const b = kind === "low" ? [(1 + c) / 2, -(1 + c), (1 + c) / 2] : [(1 - c) / 2, 1 - c, (1 - c) / 2];
  return [b, [1 + alpha, -2 * c, 1 - alpha]];
}

function bandFilter({ type, hz, db, q }) {
  const a = 10 ** (db / 40);
  const w = 2 * Math.PI * hz / SAMPLE_RATE;
  const [c, alpha] = [Math.cos(w), Math.sin(w) / (2 * q)];
  if (type === "peak") {
    return [[1 + alpha * a, -2 * c, 1 - alpha * a], [1 + alpha / a, -2 * c, 1 - alpha / a]];
  }
  const s = 2 * Math.sqrt(a) * alpha;
  const [p, m] = [a + 1, a - 1];
  const k = type === "low_shelf" ? 1 : -1;
  return [[a * (p - k * m * c + s), k * 2 * a * (m - k * p * c), a * (p - k * m * c - s)],
          [p + k * m * c + s, -k * 2 * (m + k * p * c), p + k * m * c - s]];
}

function equalizer(item) {
  const { low, high, band } = item;
  const limits = Object.fromEntries(Object.entries(band).map(([k, v]) => [k, [v.min, v.max]]));
  const part = partOf(item.path);
  const spectrum = new Spectrum(part);
  let selected = null; // "low", "high" or a band's index
  const bands = () => store.get(item.path) || [];
  const lowOff = () => store.get(low.path) <= Math.max(low.min, 10);
  const highOff = () => store.get(high.path) >= Math.min(high.max, 19999);
  const yOf = (db, h) => h / 2 - db / EQ_DB * (h / 2 - 10);
  const change = (i, values, live) =>
    store.set(item.path, bands().map((b, k) => (k === i ? { ...b, ...values } : b)), live);

  const canvas = picture("eq", "Equalizer. Arrow keys move the selected band, Delete removes it", (g, w, h) => {
    spectrum.draw(g, w, h, tintOf(part, 0.25));
    gridHz(g, w, h);
    for (const db of [-12, 0, 12]) {
      g.fillStyle = db ? "#ffffff0d" : "#ffffff22";
      g.fillRect(0, yOf(db, h), w, 1);
      g.fillStyle = "#6d788c";
      g.fillText(db > 0 ? `+${db}` : db, 4, yOf(db, h) - 3);
    }
    const filters = [
      ...(lowOff() ? [] : [cutFilter("low", store.get(low.path))]),
      ...bands().map(bandFilter),
      ...(highOff() ? [] : [cutFilter("high", store.get(high.path))]),
    ];
    g.beginPath();
    for (let x = 0; x <= w; x += 2) {
      const hz = hzAt(x / w);
      const db = filters.reduce((sum, [b, a]) => sum + 10 * Math.log10(power(b, a, hz) + 1e-9), 0);
      g.lineTo(x, clamp(yOf(db, h), -5, h + 5));
    }
    g.lineWidth = 2;
    g.strokeStyle = tintOf(part, 1);
    g.stroke();
    g.lineTo(w, yOf(0, h));
    g.lineTo(0, yOf(0, h));
    g.fillStyle = tintOf(part, 0.13);
    g.fill();
    for (const p of points()) {
      dot(g, p.x, p.y, { fill: p.id === "low" || p.id === "high" ? "#8a94a6" : tintOf(part, 1),
                         selected: p.id === selected, text: p.text });
    }
  });

  canvas.tabIndex = 0;
  const points = () => {
    const [w, h] = [canvas.clientWidth, canvas.clientHeight];
    return [
      { id: "low", x: clamp(atHz(Math.max(store.get(low.path), LOWEST)) * w, 9, w - 9), y: yOf(-3, h), text: "‹" },
      { id: "high", x: clamp(atHz(store.get(high.path)) * w, 9, w - 9), y: yOf(-3, h), text: "›" },
      ...bands().map((b, i) => ({ id: i, x: atHz(b.hz) * w, y: yOf(b.db, h), text: i + 1 })),
    ];
  };
  const pick = (id) => { selected = id; showNumbers(); };
  const place = (id, hz, db) => {
    if (id === "low") return { [low.path]: hz <= LOWEST * 1.05 ? low.min : Math.round(clamp(hz, low.min, low.max)) };
    if (id === "high") return { [high.path]: hz >= HIGHEST / 1.03 ? high.max : Math.round(clamp(hz, high.min, high.max)) };
    return { [item.path]: bands().map((b, k) => (k !== id ? b : {
      ...b, hz: +clamp(hz, ...limits.hz).toPrecision(3), db: +clamp(db, ...limits.db).toFixed(1) })) };
  };
  const { nearest } = draggable(canvas, {
    points,
    select: (p) => { if (p) pick(p.id); },
    move: (p, x, y) => place(p.id, hzAt(clamp(x / canvas.clientWidth, 0, 1)),
      (canvas.clientHeight / 2 - y) / (canvas.clientHeight / 2 - 10) * EQ_DB),
    miss(p, x, y) { // a double-click takes a band away, or puts one there
      if (p?.id === "low") store.set(low.path, low.min);
      else if (p?.id === "high") store.set(high.path, high.max);
      else if (p) remove(p.id);
      else add(hzAt(x / canvas.clientWidth), (canvas.clientHeight / 2 - y) / (canvas.clientHeight / 2 - 10) * EQ_DB);
    },
  });
  const add = (hz, db) => {
    if (bands().length >= item.bands) return;
    selected = bands().length;
    store.set(item.path, [...bands(), { type: "peak", hz: +hz.toPrecision(3), db: +db.toFixed(1), q: 1 }]);
  };
  const remove = (i) => {
    selected = null;
    store.setAll({ [item.path]: store.rest(item.path).filter((_, k) => k !== i),
                   automation: automation.reordered(item.path, store.rest(item.path).map((_, k) => k).filter((k) => k !== i)) });
  };
  // the right mouse button is about the point it is on
  canvas.itemsAt = (e) => {
    const id = nearest(e, 24)?.id;
    if (id !== undefined) pick(id);
    return id === "low" ? [low.path] : id === "high" ? [high.path]
      : id === undefined ? null : ["hz", "db", "q"].map((k) => `${item.path}.${id}.${k}`);
  };
  let settle; // the wheel has no end of its own
  canvas.addEventListener("wheel", (e) => {
    const p = nearest(e, 24);
    if (typeof p?.id !== "number") return; // else the page scrolls
    e.preventDefault();
    pick(p.id);
    const q = bands()[p.id].q * 1.1 ** -Math.sign(e.deltaY);
    change(p.id, { q: +clamp(q, ...limits.q).toPrecision(3) }, true);
    clearTimeout(settle);
    settle = setTimeout(() => store.setAll({}), 300);
  }, { passive: false });
  canvas.addEventListener("keydown", (e) => {
    if ((e.key === "Delete" || e.key === "Backspace") && typeof selected === "number") {
      e.preventDefault();
      remove(selected);
    }
    const step = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, 1], ArrowDown: [0, -1] }[e.key];
    const p = step && points().find((q) => q.id === selected);
    if (!p) return;
    e.preventDefault();
    const hz = typeof selected === "number" ? bands()[selected].hz : store.get((selected === "low" ? low : high).path);
    store.setAll(place(selected, Math.max(hz, LOWEST) * 1.03 ** step[0], (bands()[selected]?.db ?? 0) + step[1] * 0.5));
  });

  const numbers = el("div", { className: "numbers" });
  let shown = null; // which band's boxes are up
  const showNumbers = () => {
    if (typeof selected === "number" && !bands()[selected]) selected = null;
    const kind = typeof selected === "number" ? `${selected}/${bands()[selected].type}` : "cuts";
    if (kind !== shown) {
      shown = kind;
      numbers.replaceChildren(...boxes());
    }
    numbers.querySelectorAll(".turn").forEach((k) => k.show());
  };
  const boxes = () => {
    const plus = el("button", { textContent: "+ band", title: "or double-click in the picture" });
    plus.addEventListener("click", () => add(1000, 0));
    const cuts = [low, high].map((cut) => knobBox({ ...cut, label: `${cut.label} Hz` }, setting(cut.path), setting(cut.path).reset));
    if (typeof selected !== "number") {
      return [plus, ...cuts, el("span", { className: "hint", textContent:
        "drag the points; double-click to add or remove one; scroll on one for its width" })];
    }
    const i = selected;
    const type = el("select", { "aria-label": "Shape" }, ...["peak", "low_shelf", "high_shelf"].map((t) =>
      el("option", { value: t, textContent: t.replace("_", " "), selected: bands()[i].type === t })));
    type.addEventListener("change", () => change(i, { type: type.value }));
    const turn = (key, rest) => knobBox({ ...band[key], path: `${item.path}.${i}.${key}` },
      { get: () => bands()[i]?.[key] ?? rest, set: (v, live) => change(i, { [key]: v }, live) },
      () => change(i, { [key]: rest }));
    const gone = el("button", { textContent: "remove" });
    gone.addEventListener("click", () => remove(i));
    return [plus, ...cuts, el("b", { textContent: `band ${i + 1}` }), type,
            turn("hz", 1000), turn("db", 0), turn("q", 1), gone];
  };
  return shapeControl(item, [item.path, low.path, high.path], canvas, numbers, showNumbers);
}

/* --------------------------------------------------------------- envelope */
function envelope(item) {
  const part = partOf(item.path);
  const { attack, decay, sustain, release } = item;
  const stages = [attack, decay, sustain, release].filter(Boolean); // a soundfont has no sustain
  const scales = Object.fromEntries(stages.map((k) => [k.path, scaleOf(k)]));
  const turned = (k) => scales[k.path].to(store.get(k.path));
  // each stage has a stretch of the picture, and fills it as far as it is turned
  const layout = () => {
    const [w, h] = [canvas.clientWidth - 24, canvas.clientHeight];
    const stage = w * 0.28;
    const [top, floor] = [14, h - 14];
    const peak = 12 + turned(attack) * stage;
    const settled = peak + 6 + turned(decay) * stage;
    const held = settled + w * 0.12;
    return { stage, top, floor, peak, settled, held, done: held + 6 + turned(release) * stage,
             level: floor - (sustain ? turned(sustain) : 0.55) * (floor - top) };
  };
  const points = () => {
    const at = layout();
    return [{ id: "attack", x: at.peak, y: at.top }, { id: "decay", x: at.settled, y: at.level },
            { id: "release", x: at.done, y: at.floor }];
  };
  const canvas = picture("envelope", "Envelope: how each note rises and falls", (g, w) => {
    const at = layout();
    g.beginPath();
    g.moveTo(12, at.floor);
    g.lineTo(at.peak, at.top);
    g.quadraticCurveTo(at.peak + (at.settled - at.peak) * 0.25, at.level, at.settled, at.level);
    g.lineTo(at.held, at.level);
    g.quadraticCurveTo(at.held + (at.done - at.held) * 0.25, at.floor, at.done, at.floor);
    g.lineWidth = 2;
    g.strokeStyle = tintOf(part, 1);
    g.stroke();
    g.fillStyle = tintOf(part, 0.15);
    g.fill();
    g.fillStyle = "#ffffff18";
    g.fillRect(0, at.floor, w, 1);
    for (const p of points()) dot(g, p.x, p.y, { fill: tintOf(part, 1) });
  });
  draggable(canvas, {
    points,
    move(p, x, y) {
      const at = layout();
      const set = (k, t) => ({ [k.path]: scales[k.path].from(t) });
      if (p.id === "attack") return set(attack, (x - 12) / at.stage);
      if (p.id === "release") return set(release, (x - at.held - 6) / at.stage);
      return { ...set(decay, (x - at.peak - 6) / at.stage),
               ...(sustain && set(sustain, (at.floor - y) / (at.floor - at.top))) };
    },
  });
  return numbered(item, stages, canvas);
}

/* ----------------------------------------------------------------- filter
 * A patch's low-pass: cutoff in semitones, resonance 0..1 (auxlang's svf). For
 * a soundfont both are relative to the instrument's own, so the picture only
 * shows which way they go. */
function filter(item) {
  const { cutoff, resonance } = item;
  const part = partOf(item.path);
  const spectrum = new Spectrum(part);
  const hzOf = item.relative ? (v) => 4000 * 2 ** (4 * v)
    : (semitones) => 440 * 2 ** ((semitones - 69) / 12);
  const cutoffAt = item.relative ? (hz) => Math.log2(hz / 4000) / 4
    : (hz) => 69 + 12 * Math.log2(hz / 440);
  const digits = item.relative ? 2 : 1;
  const [top, bottom] = [26, -30]; // dB
  const yOf = (db, h) => (top - db) / (top - bottom) * h;
  const canvas = picture("filter", "Filter: brightness and resonance", (g, w, h) => {
    spectrum.draw(g, w, h, tintOf(part, 0.25));
    gridHz(g, w, h);
    const cut = hzOf(store.get(cutoff.path));
    const q = 0.5 + 9.5 * store.get(resonance.path);
    g.beginPath();
    for (let x = 0; x <= w; x += 2) {
      const r = hzAt(x / w) / cut;
      g.lineTo(x, yOf(-10 * Math.log10((1 - r * r) ** 2 + (r / q) ** 2), h));
    }
    g.lineWidth = 2;
    g.strokeStyle = tintOf(part, 1);
    g.stroke();
    g.lineTo(w, h);
    g.lineTo(0, h);
    g.fillStyle = tintOf(part, 0.13);
    g.fill();
    for (const p of points()) dot(g, p.x, p.y, { fill: tintOf(part, 1) });
  });
  const points = () => {
    const [w, h] = [canvas.clientWidth, canvas.clientHeight];
    const q = 0.5 + 9.5 * store.get(resonance.path);
    return [{ x: clamp(atHz(hzOf(store.get(cutoff.path))) * w, 7, w - 7), y: yOf(20 * Math.log10(q), h) }];
  };
  draggable(canvas, {
    points,
    move(p, x, y) {
      const cut = cutoffAt(hzAt(clamp(x / canvas.clientWidth, 0, 1)));
      const q = 10 ** ((top - y / canvas.clientHeight * (top - bottom)) / 20);
      return { [cutoff.path]: +clamp(cut, cutoff.min, cutoff.max).toFixed(digits),
               [resonance.path]: +clamp((q - 0.5) / 9.5, resonance.min, resonance.max).toFixed(3) };
    },
  });
  return numbered(item, [cutoff, resonance], canvas);
}

/* --------------------------------------------------------------- waveform */
function waveform(item) {
  let last = null;
  let loud = 0.01;
  const canvas = picture("waveform", "The part's waveform at the playhead", (g, w, h) => {
    const samples = listening.samples(item.part, 2048);
    if (samples) {
      // from where it crosses zero going up, so the picture holds still
      let from = 0;
      while (from < 1024 && !(samples[from] <= 0 && samples[from + 1] > 0)) from++;
      last = samples.slice(from, from + 1024);
      loud = Math.max(loud * 0.995, 1e-4, ...last.map(Math.abs));
    }
    g.fillStyle = "#ffffff18";
    g.fillRect(0, h / 2, w, 1);
    if (!last) return;
    g.beginPath();
    last.forEach((s, i) => g.lineTo(i / (last.length - 1) * w, h / 2 - s / loud * (h / 2 - 6)));
    g.lineWidth = 1.5;
    g.lineJoin = "round";
    g.strokeStyle = tintOf(item.part, samples ? 1 : 0.4);
    g.stroke();
  });
  return el("div", { className: "shape" }, el("label", { textContent: "Waveform",
    title: "as it comes out of this channel, while it plays" }), canvas);
}

/* ------------------------------------------------------------------- mood */
function mood(item) {
  const { energy, tension, brightness } = item;
  const [across, up] = [scaleOf(tension), scaleOf(energy)];
  const inset = 12;
  const canvas = picture("mood", "Mood: energy upwards, tension to the right", (g, w, h) => {
    const light = store.get(brightness?.path || "brightness") ?? 0.5;
    const wash = g.createLinearGradient(0, 0, w, 0);
    wash.addColorStop(0, `hsl(190 45% ${16 + 22 * light}%)`);
    wash.addColorStop(1, `hsl(350 50% ${13 + 20 * light}%)`);
    g.fillStyle = wash;
    g.fillRect(0, 0, w, h);
    const dim = g.createLinearGradient(0, 0, 0, h);
    dim.addColorStop(0, "#0000");
    dim.addColorStop(1, "#000a");
    g.fillStyle = dim;
    g.fillRect(0, 0, w, h);
    g.font = "11px ui-monospace, monospace";
    g.fillStyle = "#ffffff99";
    g.textBaseline = "top";
    g.fillText("uplifting", 10, 8);
    g.textBaseline = "bottom";
    g.fillText("calm", 10, h - 8);
    g.textAlign = "right";
    g.fillText("brooding", w - 10, h - 8);
    g.textBaseline = "top";
    g.fillText("urgent", w - 10, 8);
    g.textAlign = "left";
    const [p] = points();
    g.fillStyle = "#ffffff30";
    g.fillRect(p.x, 0, 1, h);
    g.fillRect(0, p.y, w, 1);
    dot(g, p.x, p.y, { fill: "#e8a33d", selected: true });
  });
  const points = () => {
    const [w, h] = [canvas.clientWidth - 2 * inset, canvas.clientHeight - 2 * inset];
    return [{ x: inset + across.to(store.get(tension.path)) * w,
              y: inset + (1 - up.to(store.get(energy.path))) * h }];
  };
  draggable(canvas, { points, anywhere: true, move: (p, x, y) => ({
    [tension.path]: across.from((x - inset) / (canvas.clientWidth - 2 * inset)),
    [energy.path]: up.from(1 - (y - inset) / (canvas.clientHeight - 2 * inset)) }) });
  return numbered(item, [energy, tension, ...(brightness ? [brightness] : [])], canvas);
}

/* ------------------------------------------------------------ arrangement
 * The energy of each section, and the level from which each part plays. */
function arrangement(item) {
  const { energy, entries, focus } = item;
  const names = entries.map((e) => partOf(e.path));
  const [top, bottom] = [16, 20];
  const canvas = picture("arrangement", "Arrangement: drag a part's line to where it should come in",
    (g, w, h) => {
      const song = desk.duration || 1;
      // the song's energy from here on; automation may move it, and the lines
      const slices = (s, draw) => {
        const [from, to] = [s.start / song * w, (s.start + s.length) / song * w - 1];
        const own = form.has({ i: s.index, name: "energy" }) ? form.value({ i: s.index, name: "energy" }) : null;
        const wide = automation.lanes.length ? 3 : to - from;
        for (let x = from; x < to; x += wide) {
          const at = x / w * song;
          draw(x, Math.min(wide, to - x), own ?? Math.min(1, automation.during(energy.path, at) * s.mult), at);
        }
      };
      g.font = "10px ui-monospace, monospace";
      for (const s of desk.sections) {
        const [x, wide] = [s.start / song * w, s.length / song * w];
        slices(s, (left, width, level) => {
          const y = yOf(level);
          g.fillStyle = "#e8a33d2e";
          g.fillRect(left, y, width, h - bottom - y);
          g.fillStyle = "#e8a33d";
          g.fillRect(left, y, width, 2);
        });
        g.fillStyle = "#8a94a6";
        g.textBaseline = "alphabetic";
        if (g.measureText(s.name).width + 4 < wide) g.fillText(s.name, x + 3, h - 6);
      }
      entries.forEach((entry, i) => {
        const strong = !focus || focus === names[i];
        const on = store.get(`parts.${names[i]}.enabled`);
        const [bright, dim] = [0.95, 0.18].map((a) => color(names[i], 60, a * (strong ? 1 : 0.3)));
        for (const s of desk.sections) {
          slices(s, (left, width, level, at) => {
            const from = automation.during(entry.path, at);
            const plays = form.ownOf({ i: s.index, part: names[i], name: "enabled" }) ?? (on && level >= from);
            g.fillStyle = plays ? bright : dim;
            g.fillRect(left, yOf(from) - 1, width, plays ? 2.5 : 1);
          });
        }
      });
      for (const p of points()) {
        dot(g, p.x, p.y, { fill: p.fill });
        g.fillStyle = "#dde3ec";
        g.textBaseline = "middle";
        g.fillText(p.name === "energy" ? p.name : partName(p.name), p.x + 10, p.y - 8);
      }
    });
  const yOf = (level) => top + (1 - level) * (canvas.clientHeight - top - bottom);
  const points = () => {
    const w = canvas.clientWidth;
    const peak = desk.sections.filter((s) => !form.has({ i: s.index, name: "energy" }))
      .reduce((a, s) => (!a || s.mult > a.mult ? s : a), null);
    const list = entries.map((entry, i) => ({ item: entry, x: 14 + i * Math.min(82, (w - 40) / 7),
      y: yOf(store.get(entry.path)), fill: color(names[i], 60), name: names[i] }))
      .filter((p, i) => !focus || focus === names[i]);
    if (peak && !focus) {
      list.push({ item: energy, mult: peak.mult, name: "energy", fill: "#e8a33d",
        x: Math.min((peak.start + peak.length / 2) / desk.duration * w, w - 60),
        y: yOf(Math.min(1, store.get(energy.path) * peak.mult)) });
    }
    return list;
  };
  draggable(canvas, { points, move: (p, x, y) => {
    const level = 1 - (y - top) / (canvas.clientHeight - top - bottom);
    return { [p.item.path]: +clamp(level / (p.mult || 1), 0, 1).toFixed(2) };
  } });
  const mine = focus ? entries.filter((e, i) => names[i] === focus) : entries;
  return numbered(item, mine.map((e) => (focus ? { ...e, label: "enters at energy" } : e)), canvas);
}

/* ------------------------------------------------------------------ tempo */
function tempo(item) {
  const { low, high } = item;
  const [scale, pad] = [scaleOf(low), 12];
  const xOf = (bpm) => pad + scale.to(bpm) * (canvas.clientWidth - 2 * pad);
  const canvas = picture("strip", "Tempo: the slowest and fastest it may be", (g, w, h) => {
    const [a, b] = points();
    const y = h / 2;
    g.fillStyle = "#ffffff18";
    g.fillRect(pad, y - 1, w - 2 * pad, 2);
    g.fillStyle = "#5fb3a188";
    g.fillRect(a.x, y - 4, b.x - a.x, 8);
    g.font = "10px ui-monospace, monospace";
    g.fillStyle = "#6d788c";
    g.textAlign = "center";
    g.textBaseline = "alphabetic";
    for (let bpm = 40; bpm <= 200; bpm += 20) g.fillText(bpm, xOf(bpm), h - 4);
    if (desk.bpm) { // what it came to, beating
      const beat = player.sounding ? desk.beatAt(player.position) % 1 : 1;
      const bpm = desk.bpmAt(player.position);
      g.fillStyle = "#e8a33d";
      g.fillRect(xOf(bpm) - 1, y - 14 - 5 * (1 - beat), 2, 28 + 10 * (1 - beat));
      g.fillText(Math.round(bpm), clamp(xOf(bpm), 14, w - 14), 10);
    }
    g.textAlign = "left";
    dot(g, a.x, a.y, { fill: "#5fb3a1" });
    dot(g, b.x, b.y, { fill: "#5fb3a1" });
  });
  const points = () => [low, high].map((k) =>
    ({ item: k, x: xOf(store.get(k.path)), y: canvas.clientHeight / 2 }));
  draggable(canvas, { points, move(p, x) {
    const bpm = scale.from((x - pad) / (canvas.clientWidth - 2 * pad));
    return p.item === low ? { [low.path]: Math.min(bpm, store.get(high.path)) }
      : { [high.path]: Math.max(bpm, store.get(low.path)) };
  } });
  return numbered(item, [low, high], canvas);
}

/* ----------------------------------------------------------------- stereo */
function stereo(item) {
  const { pan, width } = item;
  const part = partOf(item.path);
  const canvas = picture("compact", "Stereo: left to right, and how wide", (g, w, h) => {
    const [cx, cy, r] = [w / 2, h - 6, Math.min(w / 2, h) - 10];
    g.strokeStyle = "#ffffff18";
    g.lineWidth = 1;
    for (const k of [0.5, 1]) { g.beginPath(); g.arc(cx, cy, r * k, Math.PI, 0); g.stroke(); }
    const middle = -Math.PI / 2 + store.get(pan.path) * Math.PI * 0.42;
    const half = 0.05 + store.get(width.path) * 0.36;
    g.beginPath();
    g.moveTo(cx, cy);
    g.arc(cx, cy, r, Math.max(-Math.PI, middle - half), Math.min(0, middle + half));
    g.fillStyle = tintOf(part, 0.45);
    g.fill();
    g.fillStyle = "#6d788c";
    g.font = "10px ui-monospace, monospace";
    g.textBaseline = "alphabetic";
    g.fillText("L", 6, h - 5);
    g.fillText("R", w - 12, h - 5);
    const [p] = points();
    dot(g, p.x, p.y, { fill: tintOf(part, 1) });
  });
  const [side, wide] = [scaleOf(pan), scaleOf(width)];
  const points = () => [{
    x: 14 + side.to(store.get(pan.path)) * (canvas.clientWidth - 28),
    y: 12 + (1 - wide.to(store.get(width.path))) * (canvas.clientHeight - 28) }];
  draggable(canvas, { points, anywhere: true, move(p, x, y) {
    const at = side.from((x - 14) / (canvas.clientWidth - 28));
    return { [pan.path]: Math.abs(at) < 0.06 ? 0 : at, // easy to centre again
             [width.path]: wide.from(1 - (y - 12) / (canvas.clientHeight - 28)) };
  } });
  return numbered(item, [pan, width], canvas);
}

/* --------------------------------------------------------------- register
 * The keyboard, with the keys the part really plays lit. */
function register_(item) {
  const { octave, reach, part, both_ways: bothWays } = item;
  const [first, last] = [21, 108];
  const black = new Set([1, 3, 6, 8, 10]);
  const whites = Array.from({ length: last - first + 1 }, (_, i) => first + i).filter((p) => !black.has(p % 12));
  const wide = () => canvas.clientWidth / whites.length;
  const xOf = (pitch) => {
    const i = whites.findIndex((p) => p >= pitch);
    return ((i < 0 ? whites.length : i) - (black.has(((pitch % 12) + 12) % 12) ? 0 : -0.5)) * wide();
  };
  const span = () => {
    const at = 12 * (store.get(octave.path) + 1);
    const far = reach ? store.get(reach.path) : 12;
    return bothWays ? [at - far / 2, at, at + far / 2] : [at, at, at + far];
  };
  const canvas = picture("keyboard", "Register: which octave, and how far it reaches", (g, w, h) => {
    const played = new Map();
    let most = 1;
    for (const n of desk.notes[part] || []) {
      played.set(n[2], (played.get(n[2]) || 0) + 1);
      most = Math.max(most, played.get(n[2]));
    }
    const keys = h - 22;
    const key = (pitch, x, kw, kh, plain) => {
      g.fillStyle = plain;
      g.fillRect(x, 22, kw, kh);
      if (!played.has(pitch)) return;
      g.fillStyle = color(part, 55, 0.45 + 0.55 * played.get(pitch) / most);
      g.fillRect(x, 22, kw, kh);
    };
    whites.forEach((p, i) => key(p, i * wide(), wide() - 1, keys, "#aab3c2"));
    whites.forEach((p, i) => {
      if (black.has((p + 1) % 12)) key(p + 1, (i + 0.68) * wide(), wide() * 0.64, keys * 0.6, "#1a202b");
    });
    const [lo, , hi] = span();
    g.fillStyle = color(part, 60, 0.35);
    g.fillRect(xOf(lo), 5, Math.max(4, xOf(hi) - xOf(lo)), 10);
    for (const p of points()) dot(g, p.x, p.y, { fill: color(part, 60), text: p.item === octave ? "↔" : "" });
  });
  const points = () => {
    const [, at, hi] = span();
    const middle = bothWays ? at : (at + hi) / 2;
    return [{ item: octave, x: xOf(middle), y: 10, shift: middle - at },
            ...(reach ? [{ item: reach, x: xOf(hi), y: 10 }] : [])];
  };
  const pitchAt = (x) => whites[clamp(Math.floor(x / wide()), 0, whites.length - 1)];
  draggable(canvas, { points, move(p, x) {
    if (p.item === octave) {
      return { [octave.path]: clamp(Math.round((pitchAt(x) - p.shift) / 12) - 1, octave.min, octave.max) };
    }
    const far = pitchAt(x) - span()[1];
    return { [reach.path]: clamp(bothWays ? 2 * far : far, reach.min, reach.max) };
  } });
  return numbered(item, [octave, reach].filter(Boolean), canvas);
}

/* ------------------------------------------------------------------- echo */
function echo(item) {
  const { mix, repeats } = item;
  const part = partOf(item.path);
  const taps = 12;
  const height = (k) => (k ? store.get(mix.path) * store.get(repeats.path) ** (k - 1) : 1);
  const yOf = (v) => canvas.clientHeight - 6 - v * (canvas.clientHeight - 22);
  const xOf = (k) => 16 + k * (canvas.clientWidth - 32) / (taps - 1);
  const canvas = picture("compact", "Echo: how loud, and how long it repeats", (g, w, h) => {
    for (let k = 0; k < taps; k++) {
      g.fillStyle = k ? tintOf(part, 0.85) : "#dde3ec";
      g.fillRect(xOf(k) - 3, yOf(height(k)), 6, h - 6 - yOf(height(k)));
    }
    for (const p of points()) dot(g, p.x, p.y, { fill: tintOf(part, 1) });
  });
  const points = () => [{ item: mix, x: xOf(1), y: yOf(height(1)) },
                        { item: repeats, x: xOf(3), y: yOf(height(3)) }];
  draggable(canvas, { points, move(p, x, y) {
    const v = clamp((canvas.clientHeight - 6 - y) / (canvas.clientHeight - 22), 0, 1);
    const value = p.item === mix ? v : Math.sqrt(v / Math.max(store.get(mix.path), 0.05));
    return { [p.item.path]: +clamp(value, p.item.min, p.item.max).toFixed(2) };
  } });
  return numbered(item, [mix, repeats], canvas);
}

/* --------------------------------------------------------------------- fm
 * Two cycles of the wave as it is struck; across is the ratio, up the index. */
function fm(item) {
  const { harshness, ratio } = item;
  const part = partOf(item.path);
  const [across, up] = [scaleOf(ratio), scaleOf(harshness)];
  const canvas = picture("compact", "FM wave: metal across, harshness upwards", (g, w, h) => {
    const [r, index] = [store.get(ratio.path), store.get(harshness.path)];
    g.beginPath();
    for (let x = 0; x <= w; x++) {
      const t = x / w * 2 * 2 * Math.PI;
      g.lineTo(x, h / 2 - Math.sin(t + index * Math.sin(r * t)) * (h / 2 - 8));
    }
    g.lineWidth = 1.5;
    g.strokeStyle = tintOf(part, 0.7);
    g.stroke();
    const [p] = points();
    dot(g, p.x, p.y, { fill: tintOf(part, 1) });
  });
  const points = () => [{ x: 10 + across.to(store.get(ratio.path)) * (canvas.clientWidth - 20),
                          y: 10 + (1 - up.to(store.get(harshness.path))) * (canvas.clientHeight - 20) }];
  draggable(canvas, { points, anywhere: true, move: (p, x, y) => ({
    [ratio.path]: across.from((x - 10) / (canvas.clientWidth - 20)),
    [harshness.path]: up.from(1 - (y - 10) / (canvas.clientHeight - 20)) }) });
  return numbered(item, [harshness, ratio], canvas);
}

/* -------------------------------------------------------------- drum hits
 * What one hit looks like: across is its length, up its pitch (or a hat's
 * harshness); a kick also starts from a higher pitch, its punch. */
function hit(item) {
  const { length, pitch, punch, noise, harshness, click } = item;
  const part = partOf(item.path);
  const height = pitch || harshness;
  const [across, up] = [scaleOf(length), height && scaleOf(height)];
  const grain = Float32Array.from({ length: 600 }, (_, i) => (Math.sin(i * 12.9898) * 43758.5453 % 1) * 1);
  const canvas = picture("compact", `${item.label}: length across, ${height?.label.toLowerCase() ?? ""} upwards`, (g, w, h) => {
    const seconds = length.max * 0.7;
    const long = store.get(length.path);
    const share = noise ? store.get(noise.path) : pitch ? 0 : 1;
    const tone = pitch ? store.get(pitch.path) : 0;
    let phase = 0;
    g.beginPath();
    for (let x = 0; x < w * 2; x++) { // two points to the pixel: it is quick
      const t = x / (w * 2) * seconds;
      const sweep = punch ? 1 + Math.exp(-t * 330) * (store.get(punch.path) - 1) : 1;
      phase += tone * sweep * seconds / (w * 2);
      const body = Math.sin(phase * 2 * Math.PI) * Math.exp(-t * 3 / long);
      const hiss = grain[x % 600] * Math.exp(-t * 5 / long);
      const snap = click ? store.get(click.path) * grain[x % 600] * Math.exp(-t * 400) : 0;
      g.lineTo(x / 2, h / 2 - ((1 - share) * body + share * hiss + snap) * (h / 2 - 8));
    }
    g.lineWidth = 1;
    g.strokeStyle = tintOf(part, 0.75);
    g.stroke();
    for (const p of points()) dot(g, p.x, p.y, { fill: tintOf(part, 1) });
  });
  const yOf = (scale, k) => 10 + (1 - scale.to(store.get(k.path))) * (canvas.clientHeight - 20);
  const points = () => [
    { main: true, x: 24 + across.to(store.get(length.path)) * (canvas.clientWidth - 34),
      y: height ? yOf(up, height) : canvas.clientHeight / 2 },
    ...(punch ? [{ x: 9, y: yOf(scaleOf(punch), punch) }] : []),
  ];
  draggable(canvas, { points, move(p, x, y) {
    const t = 1 - (y - 10) / (canvas.clientHeight - 20);
    if (!p.main) return { [punch.path]: scaleOf(punch).from(t) };
    return { [length.path]: across.from((x - 24) / (canvas.clientWidth - 34)),
             ...(height && { [height.path]: up.from(t) }) };
  } });
  return numbered(item, [length, pitch, punch, noise, harshness, click].filter(Boolean)
    .map((k) => ({ ...k, label: k.label.split(" ").at(-1) })), canvas);
}

/* ----------------------------------------------------------------- faders */
function faders(item) {
  const part = partOf(item.path);
  const levels = Object.values(item).filter((v) => v?.type === "slider");
  const canvas = picture("compact", "Levels of the kit's drums", (g, w, h) => {
    points().forEach((p, i) => {
      g.fillStyle = "#ffffff12";
      g.fillRect(p.x - 2, 10, 4, h - 34);
      g.fillStyle = tintOf(part, 0.8);
      g.fillRect(p.x - 2, p.y, 4, h - 24 - p.y);
      g.fillStyle = "#dde3ec";
      g.fillRect(p.x - 9, p.y - 4, 18, 8);
      g.fillStyle = "#0e1116";
      g.fillRect(p.x - 9, p.y - 0.5, 18, 1);
      g.fillStyle = "#8a94a6";
      g.font = "10px ui-monospace, monospace";
      g.textAlign = "center";
      g.textBaseline = "alphabetic";
      g.fillText(levels[i].label, p.x, h - 7);
      g.textAlign = "left";
    });
  });
  const points = () => levels.map((k, i) => ({ item: k,
    x: (i + 0.5) / levels.length * canvas.clientWidth,
    y: 10 + (1 - scaleOf(k).to(store.get(k.path))) * (canvas.clientHeight - 34) }));
  draggable(canvas, { points, move: (p, x, y) =>
    ({ [p.item.path]: scaleOf(p.item).from(1 - (y - 10) / (canvas.clientHeight - 34)) }) });
  return numbered(item, levels, canvas);
}

/* ------------------------------------------------------------------ pitch */
function pitchLine(item) {
  const { vibrato, detune } = item;
  const part = partOf(item.path);
  const [across, up] = [scaleOf(vibrato), scaleOf(detune)];
  const canvas = picture("compact", "Pitch: vibrato across, detune upwards", (g, w, h) => {
    g.fillStyle = "#ffffff22";
    g.fillRect(0, h / 2, w, 1);
    const [p] = points();
    const deep = store.get(vibrato.path) * 16;
    g.beginPath();
    for (let x = 0; x <= w; x++) g.lineTo(x, p.y + Math.sin(x / w * 12 * Math.PI) * deep * Math.min(1, x / w * 3));
    g.lineWidth = 2;
    g.strokeStyle = tintOf(part, 0.8);
    g.stroke();
    dot(g, p.x, p.y, { fill: tintOf(part, 1) });
  });
  const points = () => [{ x: 10 + across.to(store.get(vibrato.path)) * (canvas.clientWidth - 20),
                          y: 10 + (1 - up.to(store.get(detune.path))) * (canvas.clientHeight - 20) }];
  draggable(canvas, { points, anywhere: true, move(p, x, y) {
    const off = up.from(1 - (y - 10) / (canvas.clientHeight - 20));
    return { [vibrato.path]: across.from((x - 10) / (canvas.clientWidth - 20)),
             [detune.path]: Math.abs(off) < 0.04 ? 0 : off };
  } });
  return numbered(item, [vibrato, detune], canvas);
}

/* A picture with a knob beside it for each of its settings. */
function numbered(item, settings, canvas) {
  const knobs = settings.map((k) => {
    const box = knobBox(k, setting(k.path), setting(k.path).reset);
    const part = partOf(k.path);
    if (part && part !== "texture") box.style.setProperty("--part", color(part));
    return { path: k.path, box };
  });
  return shapeControl(item, settings.map((k) => k.path), canvas,
    el("div", { className: "numbers" }, ...knobs.map(({ box }) => box)),
    () => knobs.forEach(({ path, box }) => {
      if (item.entries && !item.focus) box.lastChild.textContent = partName(partOf(path));
      box.classList.toggle("changed", store.changed(path));
      box.show(store.base[path]);
    }));
}

const shapes = {
  eq: equalizer, envelope, filter, waveform, mood, arrangement, tempo, stereo,
  register: register_, echo, fm, hit, faders, pitch: pitchLine, // and chain, from effects.js
};
const buildShape = (item) => shapes[item.type](item);

/* Every setting in a control: itself, or all that a picture combines. */
const settingsIn = (item) => [
  ...(item.path ? [item] : []),
  ...Object.values(item).flat().filter((v) => v?.path)];
