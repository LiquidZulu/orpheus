// Runs the code of one automation (automation.py) and prints its values.
//
// The code defines f(t, now): seconds into the song, and what is going on there
// -> the knob's value. What it can know is in docs/AUTHORING.md. It may come
// with a doc from anywhere, so it runs in a bare context: the language and the
// names below, no node, no clock, no chance. It gets no object of ours, for one
// would lead back out, and node itself is started without permissions.
"use strict";

const vm = require("node:vm");

const PRELUDE = `(() => {
  "use strict";
  const { beats, beatsEvery, n, step, ...song } = JSON.parse(globalThis.__setup);
  const clamp = (x, lo, hi) => Math.min(hi, Math.max(lo, x));
  const mix = (a, b, x) => a + (b - a) * x;
  const beat = (t) => {
    if (!beats) return t * song.bpm / 60;
    const x = t / beatsEvery, i = clamp(Math.floor(x), 0, beats.length - 2);
    return mix(beats[i], beats[i + 1], x - i);
  };
  const noise = (x, seed = 0) => { // smooth, -1..1, and always the same
    const at = (i) => {
      let h = Math.imul(i ^ Math.imul(seed + 1, 0x9e3779b1), 0x85ebca6b);
      h = Math.imul(h ^ (h >>> 13), 0xc2b2ae35);
      return ((h ^ (h >>> 16)) >>> 0) / 2147483648 - 1;
    };
    const i = Math.floor(x), u = x - i;
    return mix(at(i), at(i + 1), u * u * (3 - 2 * u));
  };
  const { sections, duration } = song;
  for (const s of sections) Object.freeze(Object.assign(s, { length: s.end - s.start }));
  Object.freeze(sections);
  let k = 0; // time only goes on
  const moment = (t) => {
    while (k < sections.length - 1 && t >= sections[k + 1].start) k++;
    const s = sections[k], b = beat(t), from = s.firstBar * 4;
    const since = Math.max(0, b - from);
    return {
      t, progress: clamp(t / duration, 0, 1), beat: b, bar: b / 4,
      section: { ...s, t: t - s.start, progress: clamp((t - s.start) / s.length, 0, 1), beat: since, bar: since / 4 },
      previous: sections[k - 1] ?? null, next: sections[k + 1] ?? null,
    };
  };
  Math.random = () => { throw new Error("a song must come out the same every time: use noise(x)"); };
  delete globalThis.Date;
  delete globalThis.__setup;
  // as properties, so that the code may use the same names for its own
  Object.assign(globalThis, song, { clamp, mix, beat, noise });

  let last;
  globalThis.__keep = (value) => { last = value; delete globalThis.__keep; };
  globalThis.__sample = () => {
    const fn = typeof f === "function" ? f : last;
    if (typeof fn !== "function") throw new Error("define a function f(t, now)");
    const out = [];
    for (let i = 0; i < n; i++) {
      const t = i * step;
      const v = fn(t, moment(t));
      if (typeof v !== "number" || v !== v) {
        throw new Error("f(" + +t.toFixed(2) + ") gives " + (v !== v ? "NaN" : typeof v) + ", not a number");
      }
      // rounded, for engines may differ in the last digits
      out.push(+clamp(v, song.min, song.max).toPrecision(10));
    }
    return JSON.stringify(out);
  };
})()`;

function run({ code, setup }) {
  // import() fails with an error made by node, which is a way out of the box. A
  // keyword cannot be spelled in any other way, and code from strings is off.
  if (/\bimport\b/.test(code)) throw new Error("import is not available here (nor may the word be used)");
  const context = vm.createContext(Object.create(null), {
    codeGeneration: { strings: false, wasm: false },
    microtaskMode: "afterEvaluate",
  });
  const limits = { timeout: 2000 };
  vm.runInContext(`globalThis.__setup = ${JSON.stringify(JSON.stringify(setup))};`, context);
  vm.runInContext(PRELUDE, context);
  // a function by itself will do as well as one called f
  const bare = /^\s*(\([^()]*\)|[\w$]+)\s*=>|^\s*function\s*\(/.test(code);
  new vm.Script(bare ? `__keep(\n${code.trim().replace(/;$/, "")}\n)` : code,
    { filename: "code", lineOffset: bare ? -1 : 0 }).runInContext(context, limits);
  return vm.runInContext("__sample()", context, limits);
}

let input = "";
process.stdin.setEncoding("utf8");
process.stdin.on("data", (chunk) => { input += chunk; });
process.stdin.on("end", () => {
  let reply;
  try {
    const values = run(JSON.parse(input));
    if (typeof values !== "string") throw new Error("no values");
    reply = `{"values":${values}}`;
  } catch (e) {
    let message = "the code does not run";
    try {
      const line = /\bcode:(\d+)/.exec(String(e.stack))?.[1];
      message = (e.code === "ERR_SCRIPT_EXECUTION_TIMEOUT" ? "the code never ends" : String(e.message))
        + (line ? ` (line ${line})` : "");
    } catch { /* it threw something that is no error */ }
    reply = JSON.stringify({ error: message });
  }
  process.stdout.write(reply);
});
