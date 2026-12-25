/* A track's chain of effects: a card for each, in the order the sound goes
 * through them. A card has a picture of what the effect does, with points to drag,
 * and its knobs and menus. Which effects there are, and their settings, comes from
 * the server (effects.py); only the pictures are made here. */
"use strict";

const effectOf = (entry) => catalog.effects.find((e) => e.name === entry.type);

function effectChain(item) {
  const { path } = item;
  const chain = () => store.rest(path) || [];
  const cards = el("div", { className: "cards" });

  /* The chain in another order; entries are the old ones, or new. */
  const arrange = (list) => {
    const before = chain();
    store.setAll({ [path]: list, automation: automation.reordered(path, list.map((e) => before.indexOf(e))) });
  };
  const add = el("select", { "aria-label": "Add an effect", className: "add" },
    el("option", { value: "", textContent: "+ add an effect…" }),
    ...Object.entries(Object.groupBy(catalog.effects, (e) => e.group)).map(([label, effects]) =>
      el("optgroup", { label }, ...effects.map((e) =>
        el("option", { value: e.name, textContent: e.label, title: e.about })))));
  add.addEventListener("change", () => {
    const effect = catalog.effects.find((e) => e.name === add.value);
    add.value = "";
    if (!effect || chain().length >= item.most) return;
    const own = partOf(path);
    arrange([...chain(), { type: effect.name, off: false, ...Object.fromEntries(effect.settings.map((s) =>
      [s.path, s.part && s.default === own ? s.options.find((o) => o !== own) : s.default])) }]);
    cards.lastElementChild?.scrollIntoView({ block: "nearest", behavior: "smooth" });
  });

  let built = null;
  const show = () => {
    const kinds = JSON.stringify(chain().map((e) => e.type));
    if (kinds !== built) { // else a knob would lose its focus, or a drag its hold
      built = kinds;
      cards.replaceChildren(...chain().map((e, i) => effectCard(path, i, arrange)));
    }
    add.disabled = chain().length >= item.most;
    // from the last take: the item here is as old as the page
    const slow = automation.lists.get(path)?.slow || {};
    [...cards.children].forEach((card, i) => card.show(slow[i]));
  };
  const wrap = el("div", { className: "shape chain" }, cards, add,
    el("span", { className: "hint", textContent: "after the equalizer, before stereo and reverb. 0 dB is how loud this track usually is" }));
  return register(wrap, path, [path], show);
}

shapes.chain = effectChain;

function effectCard(path, i, arrange) {
  const chain = () => store.rest(path) || [];
  const effect = effectOf(chain()[i]);
  const part = partOf(path);
  const now = () => store.get(path)?.[i] || {}; // where automation has it
  const set = (values, live = false) =>
    store.set(path, store.get(path).map((e, k) => (k === i ? { ...e, ...values } : e)), live);
  const knobs = effect.settings.filter((s) => s.type === "slider");
  const items = Object.fromEntries(knobs.map((k) => [k.path, k]));

  const button = (text, title, run) => {
    const b = el("button", { textContent: text, title });
    b.setAttribute("aria-label", title);
    b.addEventListener("click", run);
    return b;
  };
  const on = button("on", "take it in or out of the chain", () => set({ off: !chain()[i].off }));
  const move = (by) => () => {
    const list = [...chain()];
    list.splice(i + by, 0, ...list.splice(i, 1));
    arrange(list);
  };
  const [left, right] = [button("◀", "earlier in the chain", move(-1)), button("▶", "later in the chain", move(1))];
  const gone = button("✕", "remove", () => arrange(chain().filter((_, k) => k !== i)));
  const warning = el("div", { className: "slow", hidden: true });

  const boxes = [];
  const controls = effect.settings.map((s) => {
    if (s.type === "slider") {
      const box = knobBox({ ...s, path: `${path}.${i}.${s.path}` },
        { get: () => now()[s.path], set: (v, live) => set({ [s.path]: v }, live) },
        () => set({ [s.path]: s.default }));
      boxes.push(() => {
        box.classList.toggle("changed", now()[s.path] !== s.default);
        // not when the music sets the time
        box.classList.toggle("idle", (s.path === "rate" || s.path === "time") && now().sync !== "free" && "sync" in now());
        box.show(s.default);
      });
      return box;
    }
    const own = s.part ? desk.tracks.map((t) => t.name).filter((o) => o !== part) : s.options;
    const select = el("select", { "aria-label": s.label }, ...own.map((value) =>
      el("option", { value, textContent: value })));
    select.addEventListener("change", () => set({ [s.path]: select.value }));
    boxes.push(() => {
      select.value = now()[s.path];
      if (s.part) for (const o of select.options) o.textContent = partName(o.value);
    });
    return el("label", { className: "choice" }, s.label, select);
  });

  const look = effectLooks[effect.name];
  const parts = [];
  if (look) {
    const canvas = picture("", `${effect.label}: ${effect.about}`, (g, w, h) => {
      const v = now();
      if (!v.type) return;
      g.strokeStyle = g.fillStyle = v.off ? "#5a6475" : hex(part);
      g.lineWidth = 2;
      look.draw(g, w, h, v, part);
      for (const p of points()) dot(g, p.x, p.y, { fill: v.off ? "#5a6475" : tintOf(part, 1) });
    });
    const points = () => look.points?.(now(), canvas.clientWidth, canvas.clientHeight) || [];
    if (look.points) {
      draggable(canvas, { points, anywhere: look.anywhere, move(p, x, y) {
        const values = {};
        for (const [name, v] of Object.entries(p.set(x, y, now()))) {
          const { min, max, step } = items[name];
          const by = step || 0;
          values[name] = +clamp(by ? min + Math.round((v - min) / by) * by : +v.toPrecision(3), min, max).toFixed(6);
        }
        return { [path]: store.get(path).map((e, k) => (k === i ? { ...e, ...values } : e)) };
      } });
    }
    canvas.itemsAt = () => knobs.map((k) => `${path}.${i}.${k.path}`);
    parts.push(canvas);
  }
  const card = el("div", { className: "card" },
    el("div", { className: "head" }, on, el("b", { textContent: effect.label, title: effect.about }), left, right, gone),
    ...parts, el("div", { className: "numbers" }, ...controls), warning);
  card.style.setProperty("--wide", effect.settings.length > 7 ? 2 : 1);
  card.show = (slow) => {
    const { off } = chain()[i];
    card.classList.toggle("off", off);
    on.textContent = off ? "off" : "on";
    on.setAttribute("aria-pressed", !off);
    left.disabled = i === 0;
    right.disabled = i === chain().length - 1;
    warning.hidden = !slow;
    warning.textContent = `⏱ ${slow}`;
    boxes.forEach((b) => b());
  };
  return card;
}

/* ---------------------------------------------------------------- pictures
 * draw(g, w, h, settings, part), and points(settings, w, h): { x, y, set(x, y) },
 * which gives the settings for the point dragged there. */
const faint = "#ffffff22";
const line = (g, w, f, by = 2) => {
  g.beginPath();
  for (let x = 0; x <= w; x += by) g.lineTo(x, f(x / w));
  g.lineJoin = "round";
  g.stroke();
};
const under = (g, w, h) => { // fill below what was just drawn
  const { fillStyle } = g;
  g.lineTo(w, h);
  g.lineTo(0, h);
  g.globalAlpha = 0.14;
  g.fill();
  g.globalAlpha = 1;
  g.fillStyle = fillStyle;
};
const flat = (g, w, y) => { const s = g.fillStyle; g.fillStyle = faint; g.fillRect(0, y, w, 1); g.fillStyle = s; };

/* Level against level, both from -48 to +36 dB. */
const DB = [-48, 36];
const levelAt = (t) => DB[0] + (DB[1] - DB[0]) * t;
const atLevel = (db) => (db - DB[0]) / (DB[1] - DB[0]);
function dynamics(curve, points) {
  return {
    draw(g, w, h, v) {
      const tint = g.strokeStyle;
      g.strokeStyle = faint;
      g.lineWidth = 1;
      line(g, w, (t) => h - t * h);
      flat(g, w, h - atLevel(0) * h);
      g.fillStyle = faint;
      g.fillRect(atLevel(0) * w, 0, 1, h);
      g.strokeStyle = g.fillStyle = tint;
      g.lineWidth = 2;
      line(g, w, (t) => h - atLevel(curve(levelAt(t), v)) * h);
      under(g, w, h);
    },
    points: (v, w, h) => points(v).map((p) => ({
      x: clamp(atLevel(p.in) * w, 6, w - 6), y: clamp(h - atLevel(p.out ?? curve(p.in, v)) * h, 6, h - 6),
      set: (x, y) => p.set(levelAt(x / w), levelAt(1 - y / h)) })),
  };
}
const overKnee = (over, knee) => {
  const k = Math.max(knee, 0.01);
  return clamp(over + k / 2, 0, k) ** 2 / (2 * k) + Math.max(over - k / 2, 0);
};
const compressed = (db, v) => {
  const slope = 1 / v.ratio - 1;
  return db + slope * (overKnee(db - v.threshold, v.knee) - overKnee(9 - v.threshold, v.knee)) + v.makeup_db;
};

/* Gain over frequency, +-24 dB. */
const GAIN_DB = 26;
const yGain = (db, h) => h / 2 - db / GAIN_DB * h / 2;
const gainAt = (y, h) => (h / 2 - y) / (h / 2) * GAIN_DB;
function response(gain, points) {
  return {
    draw(g, w, h, v, part) {
      const tint = g.strokeStyle;
      gridHz(g, w, h);
      flat(g, w, h / 2);
      g.strokeStyle = g.fillStyle = tint;
      const f = gain(v, part);
      line(g, w, (t) => clamp(yGain(f(hzAt(t)), h), -4, h + 4));
      under(g, w, h);
    },
    points: points && ((v, w, h) => points(v, h).map((p) => ({
      x: clamp(atHz(p.hz) * w, 6, w - 6), y: clamp(yGain(p.db, h), 6, h - 6),
      set: (x, y) => p.set(hzAt(clamp(x / w, 0, 1)), gainAt(y, h)) }))),
  };
}
const biquads = (filters) => (hz) =>
  filters.reduce((sum, [b, a]) => sum + 10 * Math.log10(power(b, a, hz) + 1e-12), 0);
/* Of the textbook's filters: a function of the frequency over the corner. */
const steepness = {
  butterworth: (n) => (r) => 1 / (1 + r ** (2 * n)),
  "chebyshev 1": (n, v) => (r) => 1 / (1 + (10 ** (v.ripple_db / 10) - 1) * chebyshev(n, r) ** 2),
  "chebyshev 2": (n, v) => (r) => 1 / (1 + (10 ** (v.stop_db / 10) - 1) / (chebyshev(n, 1 / Math.max(r, 1e-6)) ** 2)),
};
const chebyshev = (n, r) => (r <= 1 ? Math.cos(n * Math.acos(r)) : Math.cosh(n * Math.acosh(r)));
const passGain = (v, high, family = "butterworth", order = Math.max(1, v.rolloff / 6)) => {
  const f = steepness[family](Math.round(order), v);
  return (hz) => 10 * Math.log10(f(high ? v.hz / hz : hz / v.hz) + 1e-12);
};
const corner = (v) => [{ hz: v.hz, db: -3, set: (hz) => ({ hz }) }];

/* A sound of four slices, and what an order of reading makes of it. */
const sliced = (read) => ({
  draw(g, w, h, v) {
    const bars = Math.floor(w / 4);
    for (let i = 0; i < bars; i++) {
      const t = i / bars * 4;
      const k = Math.floor(t);
      const p = read(t - k, v, k);
      const loud = Math.exp(-3.2 * (p % 1)) * (0.55 + 0.45 * Math.abs(Math.sin(p * 40 + k)));
      g.globalAlpha = 0.45 + 0.55 * loud;
      g.fillRect(i * 4, h / 2 - loud * (h / 2 - 8), 2.6, loud * (h - 16) + 1);
    }
    g.globalAlpha = 1;
    g.fillStyle = "#ffffff30";
    for (let k = 1; k < 4; k++) g.fillRect(k * w / 4 - 1, 0, 1, h);
  },
});

/* A wave over time, and points for how deep. */
const LFO = {
  sine: (t) => Math.sin(2 * Math.PI * t), triangle: (t) => 1 - 4 * Math.abs((t + 0.25) % 1 - 0.5),
  sawtooth: (t) => 2 * (t % 1) - 1, "inverse sawtooth": (t) => 1 - 2 * (t % 1), square: (t) => (t % 1 < 0.5 ? 1 : -1),
};

/* Echoes as bars: [when (0..1), how loud, higher by]. */
const echoes = (taps) => ({
  draw(g, w, h, v) {
    const list = taps(v);
    const span = Math.max(...list.map(([t]) => t), 0.01);
    g.globalAlpha = 1;
    list.forEach(([t, loud, up], i) => {
      const tall = loud * (h - 18);
      g.globalAlpha = i ? 0.8 : 1;
      g.fillRect(8 + t / span * (w - 22), h - 6 - tall - (up || 0) * 2, 5, Math.max(1, tall));
    });
    g.globalAlpha = 1;
  },
});

const bend = { // as distortion.rs
  "hard clip": (x, p) => clamp(x * p, -1, 1),
  "soft clip": (x, p) => x * p / (1 + (x * p) ** 4) ** 0.25,
  "soft overdrive": (x, p) => Math.tanh(x * p),
  "medium overdrive": (x, p) => Math.atan(x * p * 1.5) / (Math.PI / 2),
  "hard overdrive": (x, p) => Math.sign(x) * (1 - Math.exp(-Math.abs(x * p * 2))),
  cubic: (x, p) => { const v = clamp(x * p * 0.7, -1, 1); return 1.5 * v - 0.5 * v ** 3; },
  "even harmonics": (x, p, a) => Math.tanh(x * p * 0.8 + 0.6 * Math.sqrt(a)) - Math.tanh(0.6 * Math.sqrt(a)),
  "expand and compress": (x, p) => Math.sin(2 * Math.PI * clamp(x * p * 0.19, -1.25, 1.25)),
  leveller: (x, p, a) => Math.sign(x) * (Math.abs(x) + 1e-4) ** (1 / (1 + 4 * a)),
  rectifier: (x, p, a) => (x < 0 ? x * (1 - 2 * a) : x) * 0.4,
  "hard limiter": (x, p) => { const c = clamp(x * p, -1, 1); return c + 0.15 * Math.tanh(x * p - c); },
};

const EQ_BANDS = [31, 63, 125, 250, 500, 1000, 2000, 4000, 8000, 16000];
const curvePoints = (v) => [1, 2, 3, 4, 5, 6, 7, 8].map((k) => ({ hz: v[`hz_${k}`], db: v[`db_${k}`],
  set: (hz, db) => ({ [`hz_${k}`]: hz, [`db_${k}`]: db }) }));
const between = (points) => (hz) => {
  const next = points.findIndex((p) => p.hz > hz);
  if (next <= 0) return next ? points.at(-1).db : points[0].db;
  const [a, b] = [points[next - 1], points[next]];
  return a.db + (b.db - a.db) * Math.log(hz / a.hz) / Math.log(b.hz / a.hz);
};
const spectra = new Map(); // part -> its spectrum, for the pictures that show it

const effectLooks = {
  compressor: dynamics(compressed, (v) => [
    { in: v.threshold, set: (x) => ({ threshold: x }) },
    { in: 33, set: (x, y) => {
      // what slope brings the end of the line there
      const [a, b] = [33 - v.threshold, 9 - v.threshold].map((o) => overKnee(o, v.knee));
      const slope = (y - 33 - v.makeup_db) / Math.max(0.1, a - b);
      return { ratio: 1 / clamp(1 + slope, 0.05, 1) };
    } }]),
  limiter: dynamics((db, v) => { const x = db + v.gain_db;
    return x - Math.max(overKnee(x - v.ceiling + v.knee / 2, v.knee), x - v.ceiling, 0); },
  (v) => [{ in: 33, set: (x, y) => ({ ceiling: y }) }, { in: -30, set: (x, y) => ({ gain_db: y + 30 }) }]),
  noise_gate: dynamics((db, v) => (db > v.threshold ? db : db - v.reduction_db), (v) => [
    { in: v.threshold, out: v.threshold, set: (x) => ({ threshold: x }) },
    { in: (v.threshold + DB[0]) / 2, set: (x, y) => ({ reduction_db: (v.threshold + DB[0]) / 2 - y }) }]),
  amplify: { draw(g, w, h, v) {
    const size = clamp(10 ** (v.gain_db / 20) * 0.28, 0.01, 4);
    g.strokeStyle += "55";
    line(g, w, (t) => h / 2 - Math.sin(t * 25) * 0.28 * (h / 2 - 5));
    g.strokeStyle = g.fillStyle;
    line(g, w, (t) => h / 2 - Math.sin(t * 25) * size * (h / 2 - 5));
  } },
  normalize: { draw(g, w, h, v) {
    g.fillStyle = "#ffffff30";
    const y = (db) => h - atLevel(db) * h;
    g.fillRect(0, y(v.level), w, 1.5);
    g.fillStyle = g.strokeStyle;
    [-14, 9, -4, -20].forEach((db, i) => {
      const x = 14 + i * w / 4;
      g.globalAlpha = 0.3; g.fillRect(x, y(db), w / 10, h);
      g.globalAlpha = 0.9; g.fillRect(x + w / 10 + 2, y(v.level), w / 10, h);
    });
    g.globalAlpha = 1;
  }, points: (v, w, h) => [{ x: w / 2, y: h - atLevel(v.level) * h, set: (x, y) => ({ level: levelAt(1 - y / h) }) }] },
  auto_duck: {
    draw(g, w, h, v) {
      const seconds = 1 + (v.pause_ms + v.fade_down_ms + v.fade_up_ms) / 1000;
      const start = 0.15;
      line(g, w, (t) => {
        const s = t * seconds - start;
        const down = 1 - Math.exp(-3 * Math.max(0, s) / (v.fade_down_ms / 1000));
        const since = s - 0.25 - v.pause_ms / 1000;
        const depth = since > 0 ? Math.exp(-3 * since / (v.fade_up_ms / 1000)) : down;
        return 8 - v.amount_db * depth / 48 * (h - 16);
      });
      under(g, w, h);
      g.fillStyle = "#e8a33d";
      g.globalAlpha = 0.6;
      g.fillRect(start / seconds * w, h - 8, 0.25 / seconds * w, 5);
      g.globalAlpha = 1;
    },
    points: (v, w, h) => [{ x: w * 0.4, y: 8 - v.amount_db / 48 * (h - 16), set: (x, y) => ({ amount_db: -(y - 8) / (h - 16) * 48 }) }],
  },
  fade: {
    draw(g, w, h, v) {
      const song = desk.duration || 60;
      const shape = { linear: (t) => t, smooth: EASES.smooth, "slow start": EASES.ease_in, "fast start": EASES.ease_out }[v.shape];
      const along = (s, long) => (long > 0 ? clamp(s / long, 0, 1) : 1);
      line(g, w, (t) => h - 6 - shape(along(t * song, v.in_s)) * shape(along((1 - t) * song, v.out_s)) * (h - 14));
      under(g, w, h);
    },
    points: (v, w) => { const song = desk.duration || 60; return [
      { x: clamp(v.in_s / song * w, 6, w), y: 9, set: (x) => ({ in_s: x / w * song }) },
      { x: clamp(w - v.out_s / song * w, 0, w - 6), y: 9, set: (x) => ({ out_s: (1 - x / w) * song }) }]; },
  },

  pitch: {
    draw(g, w, h, v) {
      flat(g, w, h / 2);
      const wave = (t, up) => Math.sin(t * 22 * 2 ** (up / 12));
      g.globalAlpha = 0.3 + 0.7 * (1 - v.mix);
      line(g, w, (t) => h / 2 - wave(t, 0) * h * 0.13);
      g.globalAlpha = 0.2 + 0.8 * v.mix;
      line(g, w, (t) => h / 2 - v.semitones / 24 * (h / 2 - 16) - wave(t, v.semitones) * h * 0.13);
      g.globalAlpha = 1;
    },
    points: (v, w, h) => [{ x: w / 2, y: h / 2 - v.semitones / 24 * (h / 2 - 16), set: (x, y) => ({ semitones: (h / 2 - y) / (h / 2 - 16) * 24 }) }],
  },
  tape_speed: sliced((t, v) => t * v.speed),
  repeat: sliced((t, v) => (t * v.times) % 1 / v.times),
  reverse: sliced((t) => 1 - t),
  smear: { draw(g, w, h, v) {
    for (let i = 0; i < 26; i++) {
      const [x, y] = [(i * 0.618 % 1) * w, h * 0.2 + (i * 0.381 % 1) * h * 0.6];
      const wide = w * (0.1 + v.window_s * 0.35) * Math.sqrt(v.stretch);
      const wash = g.createRadialGradient(0, 0, 0, 0, 0, 1);
      wash.addColorStop(0, `${g.strokeStyle}40`);
      wash.addColorStop(1, `${g.strokeStyle}00`);
      g.save();
      g.translate(x, y);
      g.scale(wide, 9);
      g.fillStyle = wash;
      g.fillRect(-1, -1, 2, 2);
      g.restore();
    }
  } },

  bass_treble: response((v) => biquads([bandFilter({ type: "low_shelf", hz: 250, db: v.bass_db, q: Math.SQRT1_2 }),
                                        bandFilter({ type: "high_shelf", hz: 4000, db: v.treble_db, q: Math.SQRT1_2 })]),
  (v) => [{ hz: 80, db: v.bass_db, set: (hz, db) => ({ bass_db: db }) }, { hz: 10000, db: v.treble_db, set: (hz, db) => ({ treble_db: db }) }]),
  graphic_eq: response((v) => (hz) => {
    const place = clamp(Math.log2(hz / 31.25), 0, 9);
    const k = Math.min(8, Math.floor(place));
    const [a, b] = [v[`hz_${EQ_BANDS[k]}`], v[`hz_${EQ_BANDS[k + 1]}`]];
    return a + (b - a) * EASES.smooth(place - k);
  }, (v) => EQ_BANDS.map((hz) => ({ hz, db: v[`hz_${hz}`], set: (_, db) => ({ [`hz_${hz}`]: db }) }))),
  filter_curve: response((v) => between(curvePoints(v).sort((a, b) => a.hz - b.hz)), curvePoints),
  high_pass: response((v) => passGain(v, true), corner),
  low_pass: response((v) => passGain(v, false), corner),
  classic_filter: response((v) => passGain(v, v.side === "high", v.family, v.order), corner),
  notch: response((v) => (hz) => { const r = (hz / v.hz - v.hz / hz) ** 2; return 10 * Math.log10(r / (r + 1 / v.q ** 2) + 1e-9); },
    (v) => [{ hz: v.hz, db: -18, set: (hz) => ({ hz }) }]),
  shelf: response((v) => biquads([bandFilter({ type: `${v.side}_shelf`, hz: v.hz, db: v.gain_db, q: Math.SQRT1_2 })]),
    (v) => [{ hz: v.hz, db: v.gain_db / 2, set: (hz, db) => ({ hz, gain_db: db * 2 }) }]),

  noise_reduction: {
    draw(g, w, h, v, part) {
      if (!spectra.has(part)) spectra.set(part, new Spectrum(part));
      const tint = g.strokeStyle;
      spectra.get(part).draw(g, w, h, `${tint}55`);
      gridHz(g, w, h);
      g.fillStyle = tint;
      g.fillRect(0, -v.threshold / 80 * h, w, 2);
    },
    points: (v, w, h) => [{ x: w / 2, y: clamp(-v.threshold / 80 * h, 6, h - 6), set: (x, y) => ({ threshold: -y / h * 80 }) }],
  },
  clip_fix: {
    draw(g, w, h, v) {
      const cut = clamp((v.threshold + 12) / 36, 0.08, 1);
      const wave = (t) => Math.sin(t * 13) * (0.6 + 0.4 * Math.sin(t * 5));
      g.globalAlpha = 0.45;
      g.setLineDash([3, 3]);
      line(g, w, (t) => h / 2 - wave(t) * (h / 2 - 6));
      g.setLineDash([]);
      g.globalAlpha = 1;
      line(g, w, (t) => h / 2 - clamp(wave(t), -cut, cut) * (h / 2 - 6));
    },
    points: (v, w, h) => [{ x: w / 2, y: h / 2 - clamp((v.threshold + 12) / 36, 0.08, 1) * (h / 2 - 6),
      set: (x, y) => ({ threshold: (h / 2 - y) / (h / 2 - 6) * 36 - 12 }) }],
  },
  click_removal: { draw(g, w, h, v) {
    const wave = (t) => h / 2 - Math.sin(t * 14) * h * 0.25;
    line(g, w, wave);
    g.fillStyle = "#d4766c";
    const tall = clamp(v.threshold / 200, 0.03, 1) ** 0.5 * h * 0.45;
    for (const t of [0.23, 0.52, 0.81]) g.fillRect(t * w, wave(t) - tall, 1.5 + v.width_ms * 3, tall);
  } },

  delay: echoes((v) => {
    const out = [[0, 1]];
    let at = 0;
    for (let k = 1; k <= v.echoes; k++) {
      at += v.kind === "regular" ? 1 : v.kind === "bouncing" ? (v.echoes + 1 - k) / v.echoes : k / v.echoes;
      out.push([at, 10 ** (v.level_db * k / 20), v.semitones * k / 4]);
    }
    return out;
  }),
  echo: echoes((v) => Array.from({ length: 13 }, (_, k) => [k, v.decay ** k])),
  reverb: { draw: (g, w, h, v) => looks.reverb(g, w, h, 1, { room: [v.reverberance, v.room, 0] }) },

  distortion: {
    anywhere: true,
    draw(g, w, h, v) {
      const push = 0.15 * 100 ** v.amount;
      const f = (x) => bend[v.kind](x * 4, push, v.amount);
      const most = Math.max(...[-1, -0.6, -0.3, 0.3, 0.6, 1].map((x) => Math.abs(f(x))), 0.01);
      flat(g, w, h / 2);
      line(g, w, (t) => h / 2 - f(2 * t - 1) / most * (h / 2 - 8), 1);
    },
    points: (v, w, h) => [{ x: 10 + v.amount * (w - 20), y: h - 10, set: (x) => ({ amount: (x - 10) / (w - 20) }) }],
  },
  phaser: {
    draw(g, w, h, v) {
      gridHz(g, w, h);
      g.fillStyle = g.strokeStyle;
      const middle = 200 * 2 ** (2.25 * v.depth);
      line(g, w, (t) => {
        const turn = v.stages * Math.atan(hzAt(t) / middle); // through all of the allpasses
        const loud = Math.hypot(1 - v.mix + v.mix * Math.cos(turn), v.mix * Math.sin(turn));
        const sharp = loud ** (1 / (1 - 0.6 * Math.abs(v.feedback)));
        return h - 8 - sharp * (h - 18);
      });
      under(g, w, h);
    },
  },
  tremolo: {
    draw(g, w, h, v) {
      line(g, w, (t) => 8 + v.depth * (0.5 - 0.5 * LFO[v.wave](t * 4 + v.start / 360)) * (h - 16), 1);
      under(g, w, h);
    },
    points: (v, w, h) => [{ x: w / 2, y: 8 + v.depth * (h - 16), set: (x, y) => ({ depth: (y - 8) / (h - 16) }) }],
  },
  wahwah: {
    draw(g, w, h, v) {
      gridHz(g, w, h);
      g.fillStyle = g.strokeStyle;
      const at = (hz) => (t) => {
        const r = hzAt(t) / hz;
        return clamp(yGain(-10 * Math.log10((1 - r * r) ** 2 + (r / v.resonance) ** 2) - 6, h), -4, h + 4);
      };
      const swing = 2 ** (2 * v.depth);
      g.globalAlpha = 0.3;
      line(g, w, at(v.hz / swing));
      line(g, w, at(v.hz * swing));
      g.globalAlpha = 1;
      line(g, w, at(v.hz));
    },
    points: (v, w, h) => [{ x: atHz(v.hz) * w, y: clamp(yGain(20 * Math.log10(v.resonance) - 6, h), 6, h - 6),
      set: (x, y) => ({ hz: hzAt(clamp(x / w, 0, 1)), resonance: 10 ** ((gainAt(y, h) + 6) / 20) }) }],
  },
  vocoder: { draw(g, w, h, v) {
    const n = Math.round(v.bands);
    for (let i = 0; i < n; i++) {
      const tall = (0.25 + 0.75 * Math.abs(Math.sin(i * 1.7) * Math.cos(i * 0.31))) * (h - 12) * (1 - 0.5 * i / n);
      g.globalAlpha = 0.4 + 0.6 * v.mix;
      g.fillRect(6 + i * (w - 12) / n, h - 6 - tall, Math.max(1, (w - 12) / n - 1.5), tall);
    }
    g.globalAlpha = 1;
  } },
  center: { draw(g, w, h, v) {
    line(g, w, (t) => {
      const middle = Math.max(0, 1 - Math.abs(2 * t - 1) * 1.4) ** (4 / v.strength / 2);
      return h - 8 - (v.action === "isolate" ? middle : 1 - middle) * (h - 18);
    });
    under(g, w, h);
    g.fillStyle = "#6d788c";
    g.font = "10px ui-monospace, monospace";
    g.fillText("L", 5, 12);
    g.fillText("R", w - 12, 12);
  } },
};
