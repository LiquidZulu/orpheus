/* One control per setting: a knob (or a picture that turns like one, looks.js),
 * a menu, switch or seed box on a dot-path of the doc. `store` holds the doc's values and what the user changed. Settings
 * that make a shape together are drawn in shapes.js. */
"use strict";

const $ = (s, root = document) => root.querySelector(s);

function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k === "dataset") Object.assign(node.dataset, v);
    else if (k.startsWith("aria-") || k === "role") node.setAttribute(k, v);
    else node[k] = v;
  }
  node.append(...children);
  return node;
}

function svg(tag, attributes = {}, ...children) {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [k, v] of Object.entries(attributes)) node.setAttribute(k, v);
  node.append(...children);
  return node;
}

const same = (a, b) => a === b
  || (typeof a === "number" && typeof b === "number" && Math.abs(a - b) < 1e-9)
  || (a && b && typeof a === "object" && JSON.stringify(a) === JSON.stringify(b));

const clamp = (x, lo, hi) => Math.min(hi, Math.max(lo, x));

const store = {
  base: {},       // path -> the doc's value
  overrides: {},  // path -> the user's
  onchange: () => {},

  at: null,       // the moment a drag began, which is what it is about

  /* What it is set to, and what it is right now: automation may move it. */
  rest(path) {
    const section = form.at(path);
    if (section) return form.value(section);
    return path in this.overrides ? this.overrides[path] : this.base[path];
  },
  get(path) { return automation.over(path, this.rest(path)); },
  changed(path) {
    const section = form.at(path);
    return section ? form.has(section) : path in this.overrides;
  },

  set(path, value, live = false, quiet = false) { this.setAll({ [path]: value }, live, quiet); },

  /* Several at once, as one change. `live`: a drag that is still going on.
   * `quiet`: something that is not heard. */
  setAll(values, live = false, quiet = false) {
    values = form.fold(automation.take(values));
    for (const [path, value] of Object.entries(values)) {
      if (same(value, this.base[path])) delete this.overrides[path];
      else this.overrides[path] = value;
    }
    this.onchange(Object.keys(values), live, quiet);
    refreshControls();
  },

  /* As it all was, for taking a drag back. */
  snapshot() { return { ...this.overrides }; },
  restore(overrides) {
    const paths = new Set([...Object.keys(overrides), ...Object.keys(this.overrides)]);
    this.overrides = overrides;
    // a sound comes back with its knobs, which picking one would clear
    this.onchange([...paths].filter((p) => !p.endsWith(".aux_patch")));
    refreshControls();
  },
  reset(paths) { this.setAll(Object.fromEntries(paths.map((p) => [p, this.base[p]]))); },
};

function fmt(v) {
  if (typeof v !== "number") return typeof v === "object" ? "drawn" : String(v);
  if (Math.abs(v) >= 100) return v.toFixed(0);
  return String(+v.toPrecision(3));
}

const exactly = (v) => String(+v.toPrecision(5));

/* Between a setting's value and how far it is turned, 0..1. A curve gives more
 * of the turn to the low end. `fine` turning also has steps a tenth the size,
 * except where only whole ones make sense. */
function scaleOf({ min, max, step, curve = 1 }) {
  return {
    to: (v) => clamp((v - min) / (max - min), 0, 1) ** (1 / curve),
    from(t, fine = false) {
      const v = min + (max - min) * clamp(t, 0, 1) ** curve;
      const by = fine && step < 1 ? step / 10 : step;
      return by ? clamp(+(min + Math.round((v - min) / by) * by).toFixed(6), min, max)
        : +v.toPrecision(fine ? 5 : 3);
    },
  };
}

/* ------------------------------------------------------------- dragging
 * As in Blender or Resolve: press and drag as far as you like, the cursor out
 * of the way, and find it where you left it. `move(dx, dy, event)` gets each
 * step, `end(moved, cancelled)` the outcome; Esc cancels. */
let dragging = false;

function grab(down, { move, end, slack = 0 }) {
  if (down.button || dragging) return;
  down.preventDefault();
  const target = down.currentTarget;
  let [travelled, moved, locked] = [0, false, false];
  dragging = true;

  const lock = () => {
    if (down.pointerType === "touch" || !target.requestPointerLock) return;
    // without it (refused, or gone already) the cursor just stays in sight
    Promise.resolve(target.requestPointerLock()).then(() => {
      locked = true;
      document.body.classList.add("locked");
      if (!dragging) document.exitPointerLock();
    }, () => {});
  };
  const onmove = (e) => {
    const [dx, dy] = [e.movementX, e.movementY];
    if (Math.abs(dx) > 400 || Math.abs(dy) > 400) return; // locking can jump
    travelled += Math.abs(dx) + Math.abs(dy);
    if (!moved) {
      if (travelled <= slack || !travelled) return;
      moved = true;
      document.body.classList.add("dragging");
      if (slack) lock();
    }
    move(dx, dy, e);
  };
  const finish = (cancelled) => {
    if (!dragging) return;
    dragging = false;
    document.body.classList.remove("dragging", "locked");
    if (moved) swallowClick();
    window.removeEventListener("pointermove", onmove);
    window.removeEventListener("pointerup", onup);
    window.removeEventListener("blur", onup);
    document.removeEventListener("pointerlockchange", onlock);
    window.removeEventListener("keydown", onkey, true);
    if (document.pointerLockElement) document.exitPointerLock();
    end(moved, cancelled);
  };
  const onup = () => finish(false);
  const onlock = () => { if (locked && !document.pointerLockElement) finish(true); };
  // the browser takes Esc for itself while the cursor is locked, and unlocks it
  const onkey = (e) => { if (e.key === "Escape") { e.stopPropagation(); finish(true); } };
  window.addEventListener("keydown", onkey, true);
  window.addEventListener("pointermove", onmove);
  window.addEventListener("pointerup", onup);
  window.addEventListener("blur", onup);
  document.addEventListener("pointerlockchange", onlock);
  if (!slack) lock(); // at once, so the cursor comes back to the very spot
}

/* The exact value, over what is being turned; null to put it away. */
function bubble(node, item, value) {
  if (!node) { $("#bubble").hidden = true; return; }
  const { left, width, top, bottom } = node.getBoundingClientRect();
  bubbleAt(left + width / 2, top - 6, `${item.label} ${exactly(value)}`, bottom + 6);
}

/* `under`: where it goes if there is no room above. */
function bubbleAt(x, y, text, under = y + 24) {
  const note = $("#bubble");
  note.hidden = false;
  note.textContent = text;
  note.style.left = `${clamp(x, 60, innerWidth - 60)}px`;
  const above = y > 84;
  note.style.top = `${above ? y : under}px`;
  note.classList.toggle("below", !above);
}

/* The click that follows a drag is no click on whatever it ended over. */
function swallowClick() {
  const swallow = (e) => e.stopPropagation();
  window.addEventListener("click", swallow, true);
  setTimeout(() => window.removeEventListener("click", swallow, true));
}

const TURN_PX = 220; // from one end to the other; ten times that with Shift

/* Dragging that turns a setting: right and up is more. */
function turnable(node, item, { get, set, slack = 0, click = () => {} }) {
  const scale = scaleOf(item);
  node.addEventListener("pointerdown", (down) => {
    if (node === document.activeElement && node.matches("input")) return; // typing
    if (down.button || dragging) return;
    const undo = store.snapshot();
    store.at = automation.now;
    const before = get();
    let turned = scale.to(before);
    if (!slack) bubble(node, item, before);
    grab(down, {
      slack,
      move(dx, dy, e) {
        turned = clamp(turned + (dx - dy) / TURN_PX * (e.shiftKey ? 0.1 : 1), 0, 1);
        const value = scale.from(turned, e.shiftKey);
        if (!same(value, get())) set(value, true);
        bubble(node, item, get());
      },
      end(moved, cancelled) {
        bubble(null);
        if (cancelled) store.restore(undo);
        else if (moved) set(get());
        store.at = null;
        if (!cancelled && !moved) click();
      },
    });
  });
}

function turnByKeys(node, item, { get, set }) {
  const scale = scaleOf(item);
  node.addEventListener("keydown", (e) => {
    const steps = { ArrowUp: 1, ArrowRight: 1, ArrowDown: -1, ArrowLeft: -1,
                    PageUp: 10, PageDown: -10 }[e.key];
    if (!steps) return;
    e.preventDefault();
    const by = steps * (item.step || 0);
    const value = by && !item.curve ? clamp(get() + by, item.min, item.max)
      : scale.from(scale.to(get()) + steps / 100);
    set(+value.toFixed(6));
  });
}

/* A number that can be typed, or dragged like a knob. */
function numberBox(item, { get, set }) {
  const box = el("input", { type: "text", className: "val", autocomplete: "off",
                            "aria-label": `${item.label}, exact` });
  if (item.path) box.dataset.knob = item.path;
  box.addEventListener("change", () => {
    const typed = parseFloat(box.value.replace(",", "."));
    if (Number.isFinite(typed)) set(clamp(typed, item.min, item.max));
    show();
  });
  box.addEventListener("blur", () => show());
  box.addEventListener("focus", () => { box.value = exactly(get()); });
  box.addEventListener("keydown", (e) => { if (e.key === "Enter") box.blur(); });
  turnable(box, item, { get, set, slack: 3, click: () => { box.focus(); box.select(); } });
  const show = () => { if (document.activeElement !== box) box.value = fmt(get()); };
  box.show = show;
  return box;
}

/* ---------------------------------------------------------------- knobs */
const SWEEP = 270; // degrees

function arc(from, to, r) {
  const at = (t) => {
    const a = (t * SWEEP - SWEEP / 2 - 90) * Math.PI / 180;
    return `${(24 + r * Math.cos(a)).toFixed(2)} ${(24 + r * Math.sin(a)).toFixed(2)}`;
  };
  const [a, b] = from < to ? [from, to] : [to, from];
  return `M ${at(a)} A ${r} ${r} 0 ${(b - a) * SWEEP > 180 ? 1 : 0} 1 ${at(b)}`;
}

/* A knob by itself: { node, show(value, base) }. */
function knob(item, { get, set, reset }) {
  const scale = scaleOf(item);
  const lit = svg("path", { class: "lit" });
  const mark = svg("path", { class: "doc" });
  const hand = svg("g", {}, svg("circle", { cx: 24, cy: 24, r: 14.5, class: "cap" }),
                   svg("line", { x1: 24, y1: 12.5, x2: 24, y2: 18.5, class: "pointer" }));
  const node = el("div", { className: "knob", tabIndex: 0, role: "slider",
    "aria-label": item.label, "aria-valuemin": item.min, "aria-valuemax": item.max });
  if (item.path) node.dataset.knob = item.path;
  node.append(svg("svg", { viewBox: "0 0 48 48", "aria-hidden": "true" },
    svg("path", { class: "groove", d: arc(0, 1, 20) }), lit, mark,
    svg("circle", { cx: 24, cy: 24, r: 16.5, class: "body" }), hand));
  turnable(node, item, { get, set, click: () => node.focus() });
  node.addEventListener("dblclick", reset);
  turnByKeys(node, item, { get, set });
  // a range around zero lights up from there
  const rest = item.min < 0 && item.max > 0 ? scale.to(0) : 0;
  return {
    node,
    show(value, base) {
      if (typeof value !== "number") return;
      // automated: it follows the lane, and marks where it would stand without
      const lane = item.path && automation.active(item.path);
      node.classList.toggle("follows", !!lane);
      if (lane) {
        node.style.setProperty("--lane", laneColor(lane));
        base = automation.restOf(item.path);
      }
      const t = scale.to(value);
      lit.setAttribute("d", Math.abs(t - rest) < 0.002 ? "" : arc(rest, t, 20));
      hand.setAttribute("transform", `rotate(${t * SWEEP - SWEEP / 2} 24 24)`);
      node.setAttribute("aria-valuenow", value);
      node.title = `${item.label} ${exactly(value)}` + (lane ? `\nfollows “${laneName(lane)}”; without it, ${exactly(base)}`
        : item.path && !item.still ? "\nright-click to automate" : "");
      const moved = typeof base === "number" && !same(value, base);
      mark.setAttribute("d", moved ? arc(scale.to(base) - 0.004, scale.to(base) + 0.004, 20) : "");
    },
  };
}

/* What a control does to its setting. */
const setting = (path) => ({
  get: () => store.get(path),
  set: (value, live) => store.set(path, value, live),
  reset: () => store.reset([path]),
});

/* ------------------------------------------------------------- controls */
const refreshers = new WeakMap(); // a control's element -> { paths, show }

function buildControl(item) {
  if (item.type in shapes) return buildShape(item);
  if (item.type === "switch") return switchControl(item);
  const { nodes, input, show, className } = ({
    slider: item.look ? lookControl : knobControl, seed: seedControl, sound: soundControl,
  }[item.type] || menuControl)(item, (v) => store.set(item.path, v));
  const paths = [item.path, item.fl?.path, item.instrument].filter(Boolean);
  const wrap = el("div", { className: `ctl ${className}` });
  const label = el("label", { textContent: item.label,
                              title: `${item.path}\ndouble-click: back to the doc's value` });
  label.addEventListener("dblclick", () => store.reset(paths));
  input.id = `ctl-${item.path}`;
  label.htmlFor = input.id;
  wrap.append(label, ...nodes);
  return register(wrap, item.path, paths, show);
}

function register(wrap, path, paths, show) {
  wrap.classList.add("ctl");
  wrap.dataset.path = path;
  refreshers.set(wrap, { paths, show });
  refreshControl(wrap);
  return wrap;
}

function refreshControl(wrap) {
  const { path } = wrap.dataset;
  const { paths, show } = refreshers.get(wrap);
  wrap.classList.toggle("changed", paths.some((p) => store.changed(p)));
  wrap.classList.toggle("automated", automation.lanes.some((l) =>
    paths.some((p) => l.knob === p || l.knob.startsWith(`${p}.`))));
  show(store.get(path), store.base[path]);
}

function refreshControls() {
  document.querySelectorAll(".ctl").forEach(refreshControl);
}

/* A small knob with its number and name, for beside a picture. */
function knobBox(item, { get, set }, reset = () => {}) {
  const turn = knob(item, { get, set, reset });
  const val = numberBox(item, { get, set });
  const box = el("div", { className: "turn small" }, turn.node, val,
                 el("span", { className: "name", textContent: item.label }));
  box.show = (base) => { turn.show(get(), base); val.show(); };
  return box;
}

function knobControl(item) {
  const turn = knob(item, setting(item.path));
  const val = numberBox(item, setting(item.path));
  return {
    className: "turn", nodes: [turn.node, val], input: turn.node,
    show(value, base) {
      turn.show(value, base);
      val.show();
    },
  };
}

/* On or off: a button, all of it. */
function switchControl({ path, label }) {
  const button = el("button", { id: `ctl-${path}`, role: "switch" },
    el("span", { textContent: label }), el("span", { className: "slot" }));
  button.addEventListener("click", () => store.set(path, !store.get(path)));
  return register(el("div", { className: "switch" }, button), path, [path],
    (on) => button.setAttribute("aria-checked", String(!!on)));
}

/* What a switch does and what speaks for either side, at its right while the pointer is
 * over it or the keyboard is on it. */
function explained(node, { about, on, off }) {
  const box = $("#explain");
  const side = (name, text) => el("p", {}, el("b", { textContent: name }), ` ${text}`);
  const show = () => {
    box.of = node;
    box.replaceChildren(el("p", { textContent: about }), side("On:", on), side("Off:", off));
    box.hidden = false;
    place();
  };
  const place = () => {
    if (box.of !== node) return;
    const { left, right, top, bottom } = node.getBoundingClientRect();
    const { offsetWidth: w, offsetHeight: h } = box;
    const beside = right + 8 + w <= innerWidth - 4; // on a narrow screen: under or over it
    box.style.left = `${beside ? right + 8 : clamp(left, 4, Math.max(4, innerWidth - w - 4))}px`;
    box.style.top = `${beside ? clamp(top, 4, Math.max(4, innerHeight - h - 4)) 
      : bottom + 8 + h <= innerHeight - 4 ? bottom + 8 : Math.max(4, top - h - 8)}px`;
  };
  const hide = () => {
    if (box.of !== node) return;
    box.of = null;
    box.hidden = true;
  };
  node.addEventListener("pointerenter", show);
  node.addEventListener("pointerleave", hide);
  node.addEventListener("focusin", (e) => { if (e.target.matches(":focus-visible")) show(); });
  node.addEventListener("focusout", hide);
  window.addEventListener("scroll", place, true);
  new ResizeObserver(place).observe(document.body); // what is above it may grow, too
  node.querySelector("button").setAttribute("aria-describedby", box.id);
  return node;
}

function seedControl(item, commit) {
  const input = el("input", { type: "text", placeholder: "(default)" });
  input.addEventListener("change", () => commit(input.value));
  const dice = el("button", { textContent: "🎲", title: "reroll this cue" });
  dice.addEventListener("click", () => commit(Math.random().toString(36).slice(2, 8)));
  return {
    className: "menu", nodes: [el("div", { className: "seedbox" }, input, dice)],
    input, show: (v) => { input.value = v || ""; },
  };
}

/* The menu of instruments, by family; drums have kits. `option(name, text)` makes each. */
function instrumentOptions(kits, option) {
  return Object.entries(kits ? { Kits: catalog.kits } : catalog.instruments).map(([label, names]) =>
    el("optgroup", { label }, ...names.map((name) => option(name, name || "soundfont kit"))));
}

/* The sounds that were imported from FL Studio (docs/FL.md), if any. */
const flOptions = (item, option) => Object.entries(item.fl.families).map(([label, names]) =>
  el("optgroup", { label }, ...names.map((name) => option(name, name))));

/* What a part sounds like. Picking an instrument also lets go of the synth,
 * which would otherwise go on playing in its place. */
function soundControl(item) {
  const option = (kind) => (name, text = name) => el("option", { value: `${kind}:${name}`,
    textContent: text.replaceAll("_", " ") });
  const input = el("select", {},
    ...(item.patches.length
      ? [el("optgroup", { label: "Synths" }, ...item.patches.map((name) => option("synth")(name)))] : []),
    ...instrumentOptions(item.kits, option("instrument")),
    ...flOptions(item, option("fl")));
  input.addEventListener("change", () => {
    const [kind, name] = input.value.split(":");
    // behind these, the instrument is only a stand-in: the doc's will do
    const instrument = kind === "instrument" ? name : store.base[item.instrument];
    store.setAll({ [item.path]: kind === "synth" ? name : "", [item.fl.path]: kind === "fl" ? name : "",
                   [item.instrument]: instrument });
  });
  return {
    className: "menu", nodes: [input], input,
    show(patch) {
      const bought = store.get(item.fl.path);
      input.value = item.patches.includes(patch) ? `synth:${patch}`
        : Object.values(item.fl.families).flat().includes(bought) ? `fl:${bought}`
        : `instrument:${store.get(item.instrument) || ""}`;
    },
  };
}

function menuControl(item, commit) {
  const options = item.type === "soundfont" ? catalog.soundfonts : item.options;
  const input = el("select", {}, ...options.map((value) =>
    el("option", { value, textContent: value.replaceAll("_", " ") })));
  input.addEventListener("change", () => commit(input.value));
  return { className: "menu", nodes: [input], input, show: (v) => { input.value = String(v ?? ""); } };
}

function controlGroup(title, items, note) {
  return el("div", { className: "group" },
    el("h2", { textContent: title }, ...(note ? [el("span", { className: "hint", textContent: note })] : [])),
    el("div", { className: "rows" }, ...items.map(buildControl)));
}
