/* One control per setting: a slider, menu, switch or seed box on a dot-path
 * of the doc. `store` holds the doc's values and what the user changed. */
"use strict";

const $ = (s, root = document) => root.querySelector(s);

function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k === "dataset") Object.assign(node.dataset, v);
    else if (k.startsWith("aria-")) node.setAttribute(k, v);
    else node[k] = v;
  }
  node.append(...children);
  return node;
}

const same = (a, b) => a === b
  || (typeof a === "number" && typeof b === "number" && Math.abs(a - b) < 1e-9)
  || (a && b && typeof a === "object" && JSON.stringify(a) === JSON.stringify(b));

const store = {
  base: {},       // path -> the doc's value
  overrides: {},  // path -> the user's
  onchange: () => {},

  get(path) { return path in this.overrides ? this.overrides[path] : this.base[path]; },
  changed(path) { return path in this.overrides; },

  set(path, value) { this.setAll({ [path]: value }); },

  /* Several at once, as one change. */
  setAll(values) {
    for (const [path, value] of Object.entries(values)) {
      if (same(value, this.base[path])) delete this.overrides[path];
      else this.overrides[path] = value;
    }
    this.onchange(Object.keys(values));
    refreshControls();
  },
  reset(paths) { this.setAll(Object.fromEntries(paths.map((p) => [p, this.base[p]]))); },
};

function fmt(v) {
  if (typeof v !== "number") return typeof v === "object" ? "drawn" : String(v);
  if (Math.abs(v) >= 100) return v.toFixed(0);
  return String(+v.toPrecision(3));
}

/* A slider's own scale: evenly spaced steps, or a curve with more room at the
 * low end. The curved ones run 0..1000 underneath. */
function scaleOf(item) {
  const { min, max, curve, step } = item;
  if (!curve) {
    return { min, max, step: step || (max - min) / 200, to: (v) => v,
             from: (x) => +(+x).toPrecision(6) };
  }
  return {
    min: 0, max: 1000, step: 1,
    to: (v) => 1000 * ((v - min) / (max - min)) ** (1 / curve),
    from: (x) => +(min + (max - min) * (x / 1000) ** curve).toPrecision(3),
  };
}

const refreshers = new WeakMap(); // a control's element -> { paths, show }

function buildControl(item) {
  const wrap = el("div", { className: "ctl", dataset: { path: item.path } });
  const label = el("label", { textContent: item.label,
                              title: `${item.path}\ndouble-click: back to the doc's value` });
  const paths = [item.path, item.instrument].filter(Boolean);
  label.addEventListener("dblclick", () => store.reset(paths));
  wrap.append(label);
  const build = { slider: sliderControl, toggle: toggleControl, seed: seedControl, sound: soundControl }[item.type]
    || menuControl;
  const { nodes, input, show } = build(item, (v) => store.set(item.path, v));
  input.id = `ctl-${item.path}`;
  label.htmlFor = input.id;
  wrap.append(...nodes);
  refreshers.set(wrap, { paths, show });
  refreshControl(wrap);
  return wrap;
}

function refreshControl(wrap) {
  const { path } = wrap.dataset;
  const { paths, show } = refreshers.get(wrap);
  wrap.classList.toggle("changed", paths.some((p) => store.changed(p)));
  show(store.get(path), store.base[path]);
}

function refreshControls() {
  document.querySelectorAll(".ctl").forEach(refreshControl);
}

function sliderControl(item, commit) {
  const scale = scaleOf(item);
  const input = el("input", { type: "range", min: scale.min, max: scale.max, step: scale.step });
  const mark = el("div", { className: "base-mark" });
  // the number can be typed too
  const val = el("input", { type: "text", className: "val", "aria-label": `${item.label}, exact` });
  input.addEventListener("input", () => { val.value = fmt(scale.from(+input.value)); });
  input.addEventListener("change", () => commit(scale.from(+input.value)));
  val.addEventListener("change", () => {
    const typed = parseFloat(val.value);
    if (Number.isFinite(typed)) commit(Math.min(item.max, Math.max(item.min, typed)));
    else refreshControls();
  });
  val.addEventListener("keydown", (e) => { if (e.key === "Enter") val.blur(); });
  return {
    nodes: [el("div", { className: "slider-wrap" }, mark, input), val],
    input,
    show(value, base) {
      if (typeof value === "number") {
        input.value = scale.to(value);
        if (document.activeElement !== val) val.value = fmt(value);
      }
      mark.hidden = typeof base !== "number";
      if (mark.hidden) return;
      const at = (scale.to(base) - scale.min) / (scale.max - scale.min);
      // the thumb is 14px wide, so its centre travels from 7px to (width - 7px)
      mark.style.left = `calc(7px + (100% - 14px) * ${Math.min(1, Math.max(0, at))})`;
      mark.title = `doc value: ${fmt(base)}`;
    },
  };
}

function toggleControl(item, commit) {
  const input = el("input", { type: "checkbox" });
  input.addEventListener("change", () => commit(input.checked));
  return { nodes: [input], input, show: (v) => { input.checked = !!v; } };
}

function seedControl(item, commit) {
  const input = el("input", { type: "text", placeholder: "(default)" });
  input.addEventListener("change", () => commit(input.value));
  const dice = el("button", { textContent: "🎲", title: "reroll this cue" });
  dice.addEventListener("click", () => commit(Math.random().toString(36).slice(2, 8)));
  return {
    nodes: [el("div", { className: "seedbox" }, input, dice)],
    input, show: (v) => { input.value = v || ""; },
  };
}

/* What a part sounds like. Picking an instrument also lets go of the synth,
 * which would otherwise go on playing in its place. */
function soundControl(item) {
  const option = (kind) => (name) => el("option", { value: `${kind}:${name}`,
    textContent: name.replaceAll("_", " ") });
  const input = el("select", {},
    ...(item.patches.length
      ? [el("optgroup", { label: "Synths" }, ...item.patches.map(option("synth")))] : []),
    ...(item.instrument
      ? Object.entries(catalog.instruments).map(([label, names]) =>
        el("optgroup", { label }, ...names.map(option("instrument"))))
      : [el("option", { value: "instrument:", textContent: "soundfont kit" })]));
  input.addEventListener("change", () => {
    const [kind, name] = input.value.split(":");
    // behind a synth, the instrument is only a stand-in: the doc's will do
    const instrument = kind === "synth" ? store.base[item.instrument] : name;
    store.setAll({ [item.path]: kind === "synth" ? name : "",
                   ...(item.instrument && { [item.instrument]: instrument }) });
  });
  return {
    nodes: [input], input,
    show(patch) {
      input.value = item.patches.includes(patch) ? `synth:${patch}`
        : `instrument:${item.instrument ? store.get(item.instrument) : ""}`;
    },
  };
}

function menuControl(item, commit) {
  const options = item.type === "soundfont" ? catalog.soundfonts : item.options;
  const input = el("select", {}, ...options.map((value) =>
    el("option", { value, textContent: value.replaceAll("_", " ") })));
  input.addEventListener("change", () => commit(input.value));
  return { nodes: [input], input, show: (v) => { input.value = String(v ?? ""); } };
}

function controlGroup(title, items, note) {
  return el("div", { className: "group" },
    el("h2", { textContent: title }, ...(note ? [el("span", { className: "hint", textContent: note })] : [])),
    el("div", { className: "rows" }, ...items.map(buildControl)));
}
