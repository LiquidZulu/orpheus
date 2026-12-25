/* Automation: knobs that follow a curve over the song, drawn or written as code
 * (automation.py). While a knob is automated, reading it gives where the curve
 * is at the playhead, and turning it puts a point there; its own setting stays
 * where it was, for when the curve is muted or gone. `store` does the asking,
 * so this goes for every knob and picture alike. */
"use strict";

const back = (f) => (u) => 1 - f(1 - u);
const EASES = { // as automation.py
  linear: (u) => u,
  smooth: (u) => u * u * (3 - 2 * u),
  ease_in: (u) => u ** 3,
  ease_out: back((u) => u ** 3),
  sharp_in: (u) => (1024 ** u - 1) / 1023,
  sharp_out: back((u) => (1024 ** u - 1) / 1023),
  hold: () => 0,
};
const EASE_NAMES = {
  linear: "straight", smooth: "smooth", ease_in: "slow start", ease_out: "slow end",
  sharp_in: "sharp end", sharp_out: "sharp start", hold: "hold, then jump",
};
const LANE_COLORS = ["#e8a33d", "#5fb3a1", "#d4766c", "#7aa2f7", "#c792ea", "#9ece6a", "#56c2d6", "#e0729d"];
const SAME_POINT_S = 0.2; // turning a knob this close to a point moves that point

const automation = {
  knobs: new Map(),  // path -> its item
  lists: new Map(),  // path of an equalizer or a chain of effects -> its item
  written: {},       // knob -> values of its code, evenly over the take
  errors: {},        // knob -> what is wrong with its code
  span: 1,           // seconds that `written` covers
  point: null,       // { knob, i }: the point last touched

  /* Which knobs there are: those in `items`, instead of the known ones under `prefix`. */
  learn(items, prefix = null) {
    for (const known of [this.knobs, this.lists]) {
      for (const path of known.keys()) if (prefix && path.startsWith(prefix)) known.delete(path);
    }
    for (const item of items.flatMap(settingsIn)) {
      if (item.type === "slider") this.knobs.set(item.path, item);
      if (item.type === "eq" || item.type === "chain") this.lists.set(item.path, item);
    }
  },

  /* A knob by its path, or undefined if this song, or this sound, has none. */
  knob(path) {
    const { list, i, name } = this.inList(path);
    if (!list) return this.knobs.get(path);
    const entry = this.lists.has(list) && store.rest(list)?.[i];
    if (!entry) return undefined;
    if (list.endsWith(".chain")) {
      const effect = effectOf(entry);
      const knob = effect.settings.find((s) => s.path === name && s.type === "slider");
      return knob && { ...knob, path, label: `${effect.label} ${knob.label.toLowerCase()}` };
    }
    const band = this.lists.get(list).band[name];
    return band && { ...band, path, label: `band ${i + 1} ${band.label.replace("narrow ", "")}` };
  },

  /* A setting that is in a list: which, whose, and its name there. */
  inList(path) {
    const [, list, i, name] = path.match(/^(.+\.(?:eq|chain))\.(\d+)\.(\w+)$/) || [];
    return { list, i: +i, name };
  },

  title(path) {
    const part = partOf(path);
    const label = this.knob(path)?.label || path.split(".").at(-1).replaceAll("_", " ");
    const whose = part ? partName(part) : path.startsWith("fx.master") ? "master" : path.startsWith("tempo.") ? "tempo" : "";
    const what = path.endsWith(".activation") ? "enters at" : label.toLowerCase();
    return what.startsWith(whose) ? what : `${whose} ${what}`.trim();
  },

  get lanes() { return store.rest("automation") || []; },
  lane(knob) { return this.lanes.find((l) => l.knob === knob); },

  /* The lane that has hold of a knob, if one does. */
  active(knob) {
    const lane = this.lane(knob);
    return lane && !lane.muted && this.knob(knob) && !this.knob(knob).still
      && (lane.kind === "code" ? this.written[knob] && !this.errors[knob] : this.fits(lane)) ? lane : null;
  },

  /* A curve made for another sound may have a knob of the same name here, and
   * nothing in common with it. */
  fits(lane) {
    const { min, max } = this.knob(lane.knob);
    return lane.points.some((p) => p.value >= min && p.value <= max);
  },

  /* Where a lane's knob is at a moment; null if that is not known (yet). */
  valueAt(lane, seconds) {
    const item = this.knob(lane.knob);
    if (lane.kind === "code") {
      const values = this.written[lane.knob];
      if (!values?.length) return null;
      const x = clamp(seconds / this.span, 0, 1) * (values.length - 1);
      const i = Math.min(Math.floor(x), values.length - 2);
      return values.length < 2 ? values[0] : values[i] + (values[i + 1] - values[i]) * (x - i);
    }
    const { points } = lane;
    if (!item || !points.length) return null;
    const next = points.findIndex((p) => p.at > seconds);
    const held = (p) => clamp(p.value, item.min, item.max);
    if (next === 0) return held(points[0]);
    if (next < 0) return held(points.at(-1));
    const [a, b] = [points[next - 1], points[next]];
    const turn = scaleOf({ ...item, step: 0 });
    const u = EASES[a.ease]((seconds - a.at) / (b.at - a.at));
    const [from, to] = [turn.to(a.value), turn.to(b.value)];
    return item.min + (item.max - item.min) * (from + (to - from) * u) ** (item.curve || 1);
  },

  /* ------------------------------------------------- between store and knobs */
  get now() { return store.at ?? player.position; },

  /* What a setting is right now, given what it is set to. */
  over(path, value) {
    if (path === "automation" || !this.lanes.length) return value;
    if (this.lists.has(path)) {
      return value?.map((entry, i) => Object.fromEntries(Object.entries(entry).map(([name, v]) =>
        [name, typeof v === "number" ? this.over(`${path}.${i}.${name}`, v) : v])));
    }
    const lane = this.active(path);
    return lane ? this.valueAt(lane, this.now) ?? value : value;
  },

  /* What a setting is at some other moment. */
  during(path, seconds) {
    const lane = this.active(path);
    return (lane && this.valueAt(lane, seconds)) ?? store.rest(path);
  },

  /* Settings about to be stored: those of automated knobs become points. */
  take(values) {
    if ("automation" in values || !this.lanes.length) return values;
    const points = [];
    const left = {};
    for (const [path, value] of Object.entries(values)) {
      if (this.lists.has(path) && value?.length === store.rest(path)?.length) {
        const now = store.get(path);
        left[path] = value.map((band, i) => Object.fromEntries(Object.entries(band).map(([name, v]) => {
          const knob = `${path}.${i}.${name}`;
          if (typeof v !== "number" || !this.active(knob)) return [name, v];
          if (!same(v, now[i][name])) points.push([knob, v]);
          return [name, store.rest(path)[i][name]];
        })));
      } else if (this.active(path)) points.push([path, value]);
      else left[path] = value;
    }
    if (!points.length) return left;
    const lanes = this.lanes.map((lane) => {
      const [, value] = points.find(([knob]) => knob === lane.knob) || [];
      if (value === undefined) return lane;
      if (lane.kind === "code") {
        setStatus(`“${laneName(lane)}” is run by code: mute it to turn the knob by hand`);
        return lane;
      }
      return { ...lane, points: this.placed(lane, this.now, value) };
    });
    return { ...left, automation: lanes };
  },

  /* A lane's points with one more, or the one that is already there moved. */
  placed(lane, at, value) {
    const near = lane.points.reduce((best, p, i) =>
      (Math.abs(p.at - at) < Math.abs((lane.points[best]?.at ?? Infinity) - at) ? i : best), -1);
    if (near >= 0 && Math.abs(lane.points[near].at - at) < SAME_POINT_S) {
      this.point = { knob: lane.knob, i: near };
      return lane.points.map((p, i) => (i === near ? { ...p, value } : p));
    }
    const i = lane.points.filter((p) => p.at < at).length;
    this.point = { knob: lane.knob, i };
    const ease = lane.points[i - 1]?.ease || "linear";
    return lane.points.toSpliced(i, 0, { at: +at.toFixed(3), value, ease });
  },

  /* ---------------------------------------------------------------- changes */
  add(knob, kind = "points") {
    if (this.lane(knob)) return desk.select(`automation:${knob}`);
    const rest = this.restOf(knob);
    const used = this.lanes.map((l) => l.color);
    const item = this.knob(knob);
    const points = [0, desk.duration || +store.rest("duration")].map((at) => ({ at: +at.toFixed(3), value: rest, ease: "linear" }));
    const code = `// t: seconds into the song; now: its beat, bar, section... The result: ${item.label.toLowerCase()}, ${fmt(item.min)} to ${fmt(item.max)}\n`
      + "const f = (t, { bar, section }) => {\n  const wave = Math.sin(bar / 4 * 2 * Math.PI) // once in 4 bars\n"
      + "  return mix(min, max, 0.5 + 0.5 * wave)\n}\n";
    store.set("automation", [...this.lanes, {
      knob, muted: false, kind, points, code: kind === "code" ? code : "", name: this.title(knob),
      color: LANE_COLORS.find((c) => !used.includes(c)) || LANE_COLORS[this.lanes.length % LANE_COLORS.length] }]);
    desk.select(`automation:${knob}`);
  },

  /* `quiet`: only looks change, so there is nothing to render. */
  change(knob, values, { live = false, quiet = false } = {}) {
    store.set("automation", this.lanes.map((l) => (l.knob === knob ? { ...l, ...values } : l)), live, quiet);
  },

  remove(knob) {
    store.set("automation", this.lanes.filter((l) => l.knob !== knob));
  },

  removePoint(knob, i) {
    const lane = this.lane(knob);
    if (lane.points.length < 2) return setStatus("a curve needs a point: remove the automation instead");
    this.point = null;
    this.change(knob, { points: lane.points.filter((_, k) => k !== i) });
  },

  /* The lanes once a list is in another order: `order` says for each entry
   * which one it was. Automation goes along, or goes with what is gone. */
  reordered(path, order) {
    return this.lanes.flatMap((lane) => {
      const { list, i, name } = this.inList(lane.knob);
      if (list !== path) return [lane];
      const now = order.indexOf(i);
      return now < 0 ? [] : [{ ...lane, knob: `${path}.${now}.${name}` }];
    });
  },

  /* Where a knob stands when nothing moves it. */
  restOf(path) {
    const { list, i, name } = this.inList(path);
    return list ? store.rest(list)[i][name] : store.rest(path);
  },

  /* Turn the knobs on the page along with the music. */
  follow(position) {
    if (position === this.shownAt || !this.lanes.some((l) => this.active(l.knob))) return;
    this.shownAt = position;
    for (const wrap of document.querySelectorAll(".ctl.automated")) refreshControl(wrap);
  },

  /* What the right mouse button offers on a knob. */
  menu(item, count) {
    const many = count > 1 ? count : 0;
    const lane = this.lane(item.path);
    const what = many ? ` ${item.label.toLowerCase()}` : "";
    // in a long list, only what can be done (code is a click away in the lane)
    if (item.still) return many > 4 ? [] : [{ label: `${item.label} cannot be automated: ${item.still}` }];
    if (!lane) {
      return [{ label: `automate${what}`, run: () => this.add(item.path) },
              ...(many > 4 ? [] : [{ label: `automate${what} with code`, run: () => this.add(item.path, "code") }])];
    }
    return [
      { label: `open “${laneName(lane)}”`, run: () => desk.select(`automation:${lane.knob}`) },
      { label: lane.muted ? `unmute “${laneName(lane)}”` : `mute “${laneName(lane)}”`, run: () => this.change(lane.knob, { muted: !lane.muted }) },
      { label: `remove “${laneName(lane)}”`, run: () => this.remove(lane.knob) }];
  },
};

const laneName = (lane) => lane.name || automation.title(lane.knob);
const laneColor = (lane) => lane.color || LANE_COLORS[0];

/* ------------------------------------------------------------------- menus */
function closeMenu() { $("#menu").hidden = true; }

/* `entries`: { label, run, icon, checked }; without `run` it only tells. */
function openMenu(x, y, title, entries) {
  const menu = $("#menu");
  menu.replaceChildren(el("div", { className: "title", textContent: title }), ...entries.map(({ label, run, icon, checked }) => {
    const button = el("button", { role: "menuitem", disabled: !run }, ...(icon ? [icon] : []), label);
    if (checked) button.setAttribute("aria-current", "true");
    button.addEventListener("click", () => { closeMenu(); run(); });
    return button;
  }));
  menu.hidden = false;
  menu.style.left = `${clamp(x, 4, innerWidth - menu.offsetWidth - 4)}px`;
  menu.style.top = `${clamp(y, 4, innerHeight - menu.offsetHeight - 4)}px`;
  menu.querySelector("button:enabled")?.focus({ preventScroll: true });
}

function easeIcon(ease) {
  const line = Array.from({ length: 17 }, (_, i) =>
    `${2 + i * 1.25} ${(14 - 12 * EASES[ease](i / 16)).toFixed(1)}`).join(" L ");
  return svg("svg", { viewBox: "0 0 24 16", class: "ease", "aria-hidden": "true" },
    svg("path", { d: `M ${line}${ease === "hold" ? " L 22 2" : ""}` }));
}

document.addEventListener("contextmenu", (e) => {
  const at = [e.clientX || e.target.getBoundingClientRect().left, e.clientY || e.target.getBoundingClientRect().bottom];
  const knob = e.target.closest?.("[data-knob]");
  const drawn = !knob && e.target.closest?.(".shape");
  const items = knob ? [automation.knob(knob.dataset.knob)]
    : drawn ? (e.target.itemsAt?.(e) || refreshers.get(drawn)?.paths || []).map((p) => automation.knob(p)) : [];
  const known = items.filter(Boolean);
  if (!known.length) return;
  e.preventDefault();
  openMenu(...at, known.length === 1 ? automation.title(known[0].path)
    : (e.target.closest(".card")?.querySelector("b") || drawn.querySelector("label")).textContent,
    known.flatMap((item) => automation.menu(item, known.length)));
});
document.addEventListener("pointerdown", (e) => { if (!e.target.closest?.("#menu")) closeMenu(); }, true);
window.addEventListener("scroll", (e) => { if (e.target !== $("#menu")) closeMenu(); }, true);
window.addEventListener("blur", closeMenu);
document.addEventListener("keydown", (e) => {
  const menu = $("#menu");
  if (menu.hidden) return;
  if (e.key === "Escape") { closeMenu(); e.stopImmediatePropagation(); }
  const step = { ArrowDown: 1, ArrowUp: -1 }[e.key];
  if (!step) return;
  e.preventDefault();
  const buttons = [...menu.querySelectorAll("button:enabled")];
  buttons.at((buttons.indexOf(document.activeElement) + step) % buttons.length)?.focus();
}, true);

/* ------------------------------------------------------------ a drawn curve
 * The canvas in an automation's lane. Click to put a point there, drag points,
 * right-click for the easing of the line under the pointer. */
const CURVE_PAD = 8;

function curveCanvas(knob) {
  const canvas = el("canvas", { tabIndex: 0, role: "img" });
  const lane = () => automation.lane(knob);
  const item = () => automation.knob(knob);
  const turn = () => scaleOf(item());
  const xOf = (s) => s / desk.duration * canvas.clientWidth;
  const yOf = (v) => CURVE_PAD + (1 - turn().to(v)) * (canvas.clientHeight - 2 * CURVE_PAD);
  const where = (e) => {
    const { left, top } = canvas.getBoundingClientRect();
    return [e.clientX - left, e.clientY - top];
  };
  const nearest = (x, y, reach = 11) => lane().points
    .map((p, i) => ({ i, far: Math.hypot(xOf(p.at) - x, yOf(p.value) - y) }))
    .filter(({ far }) => far < reach).sort((a, b) => a.far - b.far)[0]?.i ?? null;
  const editable = () => lane()?.kind === "points" && item() && !item().still && desk.duration;
  const tell = (i) => {
    const p = lane().points[i];
    const { left, top } = canvas.getBoundingClientRect();
    bubbleAt(left + xOf(p.at), top + yOf(p.value) - 12, `${clock(p.at, 2)}   ${exactly(p.value)}`);
  };

  let held = null; // { i, x, y, last, before, isNew }
  let addedAt = 0;
  const follow = (e) => {
    const { points } = lane();
    const near = (k, by) => (points[k] ? points[k].at + by : null);
    let at = clamp(held.x / canvas.clientWidth, 0, 1) * desk.duration;
    if (!e.shiftKey) at = desk.snap(at);
    at = clamp(at, near(held.i - 1, 0.02) ?? 0, near(held.i + 1, -0.02) ?? desk.duration);
    const value = turn().from(1 - (held.y - CURVE_PAD) / (canvas.clientHeight - 2 * CURVE_PAD), e.shiftKey);
    automation.change(knob, { points: points.map((p, k) => (k === held.i ? { ...p, at: +at.toFixed(3), value } : p)) }, { live: true });
    tell(held.i);
  };
  canvas.addEventListener("pointerdown", (e) => {
    if (e.button) return;
    desk.select(`automation:${knob}`);
    if (!editable()) return;
    const [x, y] = where(e);
    const before = store.snapshot();
    let i = nearest(x, y);
    const isNew = i === null;
    canvas.setPointerCapture(e.pointerId);
    dragging = true;
    if (isNew) {
      const { points } = lane();
      const at = clamp(e.shiftKey ? x / canvas.clientWidth * desk.duration : desk.snap(x / canvas.clientWidth * desk.duration), 0, desk.duration);
      i = points.filter((p) => p.at <= at).length;
      // clicked right above a point that is there: that one, then
      const there = points.findIndex((p) => Math.abs(p.at - at) < 0.02);
      if (there >= 0) i = there;
      else {
        automation.change(knob, { points: points.toSpliced(i, 0, { at: +at.toFixed(3), value: item().min, ease: points[i - 1]?.ease || "linear" }) }, { live: true });
      }
      addedAt = performance.now();
    }
    const p = lane().points[i];
    held = { i, x: isNew ? x : xOf(p.at), y: isNew ? y : yOf(p.value), last: [x, y], before, moved: isNew };
    automation.point = { knob, i };
    if (isNew) follow(e); else tell(i);
    desk.showEditor();
  });
  canvas.addEventListener("pointermove", (e) => {
    const at = where(e);
    if (!held) {
      canvas.style.cursor = !editable() ? "pointer" : nearest(...at) === null ? "crosshair" : "grab";
      return;
    }
    const pace = e.shiftKey ? 0.1 : 1;
    const [dx, dy] = [at[0] - held.last[0], at[1] - held.last[1]];
    if (!dx && !dy) return;
    held.x += dx * pace;
    held.y += dy * pace;
    held.last = at;
    held.moved = true;
    follow(e);
  });
  const drop = (cancelled) => {
    if (!held) return;
    const { before, moved } = held;
    held = null;
    dragging = false;
    bubble(null);
    if (cancelled) { automation.point = null; store.restore(before); } else if (moved) store.setAll({});
    desk.showEditor();
  };
  canvas.addEventListener("pointerup", () => drop(false));
  canvas.addEventListener("pointercancel", () => drop(true));
  canvas.addEventListener("dblclick", (e) => {
    const i = editable() ? nearest(...where(e)) : null;
    if (i !== null && performance.now() - addedAt > 600) automation.removePoint(knob, i);
  });
  canvas.addEventListener("contextmenu", (e) => {
    e.preventDefault();
    if (!editable()) return;
    const [x, y] = where(e);
    const { points } = lane();
    const point = nearest(x, y);
    // the line from this point on, or the one under the pointer
    const from = point ?? points.findLastIndex((p) => xOf(p.at) <= x);
    const entries = from < 0 || from >= points.length - 1 ? [] : Object.keys(EASES).map((ease) => ({
      label: EASE_NAMES[ease], icon: easeIcon(ease), checked: points[from].ease === ease,
      run: () => automation.change(knob, { points: points.map((p, k) => (k === from ? { ...p, ease } : p)) }) }));
    if (point !== null) {
      automation.point = { knob, i: point };
      desk.select(`automation:${knob}`);
      entries.push({ label: "remove this point", run: () => automation.removePoint(knob, point) });
    }
    openMenu(e.clientX, e.clientY, entries.length > 1 ? "how it gets to the next point" : "point",
      entries.length ? entries : [{ label: "level from here to the end" }]);
  });
  canvas.addEventListener("keydown", (e) => {
    if (held && e.key === "Escape") return drop(true);
    const i = automation.point?.knob === knob && editable() ? automation.point.i : null;
    const p = lane()?.points[i];
    if (!p) return;
    if (e.key === "Delete" || e.key === "Backspace") {
      e.preventDefault();
      return automation.removePoint(knob, i);
    }
    const [across, up] = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, 1], ArrowDown: [0, -1] }[e.key] || [];
    if (across === undefined) return;
    e.preventDefault();
    const pace = e.shiftKey ? 0.1 : 1;
    const at = across ? clamp(p.at + across * pace * 60 / desk.bpm, (lane().points[i - 1]?.at ?? -0.02) + 0.02,
      (lane().points[i + 1]?.at ?? desk.duration + 0.02) - 0.02) : p.at;
    const value = up ? turn().from(turn().to(p.value) + up * pace / 50, true) : p.value;
    automation.change(knob, { points: lane().points.map((q, k) => (k === i ? { ...p, at: +at.toFixed(3), value } : q)) });
  });

  canvas.redraw = () => {
    const { g, w, h } = sized(canvas);
    g.clearRect(0, 0, w, h);
    if (!lane() || !desk.duration) return;
    desk.drawSections(g, w, h);
    canvas.setAttribute("aria-label", `Curve of ${automation.title(knob)}. Arrow keys move the selected point, Delete removes it`);
    g.font = "10px ui-monospace, monospace";
    if (!item() || item().still) {
      g.fillStyle = "#8a94a6";
      g.textBaseline = "middle";
      g.fillText(item()?.still || "this sound has no such knob: the curve waits for one that has", 8, h / 2);
      return;
    }
    const tint = laneColor(lane());
    // where the knob stands without it
    g.fillStyle = "#ffffff30";
    const rest = automation.restOf(knob);
    if (typeof rest === "number") for (let x = 0; x < w; x += 8) g.fillRect(x, yOf(rest), 4, 1);
    g.beginPath();
    let any = false;
    for (let x = 0; x <= w; x++) {
      const v = automation.valueAt(lane(), x / w * desk.duration);
      if (v === null) break;
      any = true;
      g.lineTo(x, yOf(v));
    }
    if (any) {
      g.lineWidth = 2;
      g.lineJoin = "round";
      g.strokeStyle = tint;
      g.stroke();
      g.lineTo(w, h);
      g.lineTo(0, h);
      g.fillStyle = `${tint}26`;
      g.fill();
    } else {
      g.fillStyle = "#8a94a6";
      g.textBaseline = "middle";
      g.fillText(automation.errors[knob] || (lane().kind === "code" ? "drawn once it is rendered" : "click to put a point"), 8, h / 2);
    }
    if (h > 40) {
      g.fillStyle = "#6d788c";
      g.textBaseline = "top";
      g.fillText(fmt(item().max), 4, 3);
      g.textBaseline = "bottom";
      g.fillText(fmt(item().min), 4, h - 2);
    }
    if (lane().kind !== "points") return;
    lane().points.forEach((p, i) => {
      const chosen = automation.point?.knob === knob && automation.point.i === i;
      g.beginPath();
      g.arc(clamp(xOf(p.at), 4, w - 4), yOf(p.value), chosen ? 6 : 4.5, 0, 7);
      g.fillStyle = chosen ? "#fff" : tint;
      g.fill();
      g.lineWidth = 1.5;
      g.strokeStyle = chosen ? tint : "#0e1116";
      g.stroke();
    });
  };
  return canvas;
}

/* ------------------------------------------------------------------- editor
 * Under the lanes, for the automation that is open: its look, the point last
 * touched, or its code. */
const EXAMPLES = {
  "rise through every build": "const f = (t, { section }) =>\n  section.name === \"build\" ? mix(rest, max, section.progress ** 2) : rest\n",
  "only in the peaks": "const f = (t, { section }) => (section.name === \"peak\" ? max : rest)\n",
  "sweep up to a peak, in its last 4 bars before": "const f = (t, { section, next }) => {\n  if (next?.name !== \"peak\") return rest\n  const left = section.bars - section.bar // bars until it comes\n  return mix(max, rest, clamp(left / 4, 0, 1))\n}\n",
  "with each section's energy": "const f = (t, { section }) => mix(min, max, section.energy)\n",
  "wave, once in 4 bars": "const f = (t, { bar }) =>\n  mix(min, max, 0.5 + 0.5 * Math.sin(bar / 4 * 2 * Math.PI))\n",
  "duck on every beat": "const f = (t, { beat }) => {\n  const since = beat % 1 // 0 on the beat, almost 1 before the next\n  return mix(min, rest, clamp(since * 2, 0, 1))\n}\n",
  "wander": "const f = (t) => rest + (max - min) * 0.2 * noise(t / 4)\n",
  "climb to the end": "const f = (t, { progress }) => mix(rest, max, progress ** 2)\n",
  "steps, one a bar": "const steps = [0.2, 0.5, 0.3, 0.9]\nconst f = (t, { bar }) =>\n  mix(min, max, steps[Math.floor(bar) % steps.length])\n",
};

function automationEditor(knob) {
  const lane = () => automation.lane(knob);
  const item = automation.knob(knob);
  const choose = (kind, label, title) => {
    const button = el("button", { textContent: label, title });
    button.addEventListener("click", () => {
      if (lane().kind === kind) return;
      const code = kind === "code" && !lane().code.trim() ? { code: EXAMPLES["wave, once in 4 bars"] } : {};
      automation.change(knob, { kind, ...code });
    });
    return button;
  };
  const draw = choose("points", "draw", "a curve through points");
  const write = choose("code", "code", "a function f(t, now), in JavaScript");
  const mute = el("button", { title: "muted, the knob goes back to where it was set" });
  mute.addEventListener("click", () => automation.change(knob, { muted: !lane().muted }));
  const gone = el("button", { textContent: "remove" });
  gone.addEventListener("click", () => automation.remove(knob));
  const body = el("div", { className: "group" });
  const panel = [
    el("h1", {}, styleBar(() => ({ name: laneName(lane()), color: laneColor(lane()), height: lane().height }),
      (values) => automation.change(knob, values, { quiet: true })),
      el("span", { className: "hint", textContent: `moves ${automation.title(knob)}` })),
    el("div", { className: "tools" }, el("span", { className: "either" }, draw, write), mute, gone), body];

  // ---- points
  const chosen = () => (automation.point?.knob === knob ? lane().points[automation.point.i] : undefined);
  const put = (values, live) => {
    const { i } = automation.point;
    automation.change(knob, { points: lane().points.map((p, k) => (k === i ? { ...p, ...values } : p)) }, { live });
  };
  const pointTools = () => {
    if (!item || !chosen()) {
      return [el("span", { className: "hint", textContent: "Click in the lane to add a point and drag to shape the curve. "
        + "Points go to the beat (Shift: anywhere, and finely). Right-click a line for how it gets there; double-click a point to remove it. "
        + "Or stop the song somewhere and turn the knob: that puts a point there." })];
    }
    const { i } = automation.point;
    const time = { label: "seconds", min: (lane().points[i - 1]?.at ?? -0.02) + 0.02,
                   max: (lane().points[i + 1]?.at ?? desk.duration + 0.02) - 0.02, step: 0.01 };
    const at = knobBox(time, { get: () => chosen()?.at ?? 0, set: (v, live) => put({ at: v }, live) });
    const value = knobBox({ ...item, path: null }, { get: () => chosen()?.value ?? item.min, set: (v, live) => put({ value: v }, live) });
    const eases = el("div", { className: "eases" }, ...Object.keys(EASES).map((ease) => {
      const button = el("button", { title: EASE_NAMES[ease], disabled: i >= lane().points.length - 1 }, easeIcon(ease));
      button.setAttribute("aria-label", EASE_NAMES[ease]);
      button.dataset.ease = ease;
      button.addEventListener("click", () => put({ ease }));
      return button;
    }));
    const away = el("button", { textContent: "remove point" });
    away.addEventListener("click", () => automation.removePoint(knob, automation.point.i));
    return [el("b", { textContent: `point ${i + 1}` }), at, value,
            el("div", {}, el("div", { className: "hint", textContent: "to the next point" }), eases), away];
  };

  // ---- code
  const text = el("textarea", { spellcheck: false, rows: 9 });
  text.setAttribute("aria-label", "f(t, now) in JavaScript");
  const wrong = el("div", { className: "wrong", role: "status" });
  let typing = null;
  const commit = () => {
    clearTimeout(typing);
    typing = null;
    if (lane() && text.value !== lane().code) automation.change(knob, { code: text.value });
  };
  text.addEventListener("input", () => { clearTimeout(typing); typing = setTimeout(commit, 500); });
  text.addEventListener("blur", commit);
  text.addEventListener("keydown", (e) => {
    if (e.key === "Escape") { e.stopPropagation(); text.blur(); }
    if (e.key === "Tab" && !e.shiftKey) { // as an editor does; Esc, then Tab, to leave
      e.preventDefault();
      text.setRangeText("  ", text.selectionStart, text.selectionEnd, "end");
    }
    if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) commit();
  });
  const examples = el("select", { "aria-label": "Examples" }, el("option", { value: "", textContent: "examples…" }),
    ...Object.keys(EXAMPLES).map((name) => el("option", { value: name, textContent: name })));
  examples.addEventListener("change", () => {
    text.value = EXAMPLES[examples.value];
    examples.value = "";
    commit();
  });
  const help = el("div", { className: "hint help" });
  const range = item ? `${fmt(item.min)} to ${fmt(item.max)}` : "";
  help.innerHTML = "<p><code>f(t, now)</code> gets the seconds into the song, and what is going on there. "
    + `It returns the knob's value, <b>${range}</b>; outside of that it is held to the nearest end.</p>`
    + "<p>Take what you need of <code>now</code>: <code>(t, { bar, section }) => …</code><br>"
    + "<code>beat bar</code> so far: <code>beat % 1</code> is 0 on every beat<br>"
    + "<code>progress</code> 0 to 1 through the song<br>"
    + "<code>section.name</code> such as <code>\"peak\"</code>; <code>.nth</code> of that name, from 1, <code>.count</code> of them<br>"
    + "<code>section.progress</code> 0 to 1 through it; <code>.t .beat .bar</code> since it began<br>"
    + "<code>section.length .bars .start .end .index</code><br>"
    + "<code>section.energy .tension .brightness</code> its mood<br>"
    + "<code>next previous</code> sections, or null: <code>next?.name</code></p>"
    + "<p><code>min max rest</code> the knob's range, and where it was set<br>"
    + "<code>duration bpm sections</code> of the song<br>"
    + "<code>mix(a, b, x)</code> from a to b as x goes 0 to 1<br>"
    + "<code>clamp(x, lo, hi)</code>, <code>beat(t)</code> at any time<br>"
    + "<code>noise(x, seed)</code> wanders smoothly between -1 and 1, the same every time</p>";

  let shown = null;
  panel.show = () => {
    const now = lane();
    draw.setAttribute("aria-pressed", now.kind === "points");
    write.setAttribute("aria-pressed", now.kind === "code");
    mute.textContent = now.muted ? "unmute" : "mute";
    mute.setAttribute("aria-pressed", now.muted);
    panel[0].firstChild.show();
    const i = automation.point?.knob === knob ? automation.point.i : null;
    // the box for the time has its neighbours for limits
    const key = JSON.stringify([now.kind, i, now.points.length, now.points[i - 1]?.at, now.points[i + 1]?.at]);
    if (key !== shown) {
      shown = key;
      body.replaceChildren(...(now.kind === "code"
        ? [el("div", { className: "code" }, el("div", {}, text, wrong), el("div", {}, examples, help))]
        : [el("div", { className: "numbers" }, ...pointTools())]));
    }
    body.querySelectorAll(".turn").forEach((k) => k.show());
    body.querySelectorAll("[data-ease]").forEach((b) => b.setAttribute("aria-pressed", b.dataset.ease === chosen()?.ease));
    if (document.activeElement !== text && !typing) text.value = now.code;
    wrong.textContent = automation.errors[knob] || "";
  };
  return panel;
}

/* A lane's colour, name and height, to change. */
function styleBar(get, set) {
  const tint = el("input", { type: "color", title: "colour" });
  tint.setAttribute("aria-label", "Colour");
  tint.addEventListener("input", () => set({ color: tint.value }));
  const name = el("input", { type: "text", className: "name", title: "name", size: 16 });
  name.setAttribute("aria-label", "Name");
  name.addEventListener("change", () => set({ name: name.value.trim() }));
  name.addEventListener("keydown", (e) => {
    if (e.key === "Enter") name.blur();
    if (e.key === "Escape") { e.stopPropagation(); bar.show(true); name.blur(); }
  });
  const height = el("select", { title: "height" }, ...["small", "normal", "tall"].map((h) =>
    el("option", { value: h, textContent: h })));
  height.setAttribute("aria-label", "Height");
  height.addEventListener("change", () => set({ height: height.value }));
  const bar = el("span", { className: "style" }, tint, name, height);
  bar.show = (all = false) => {
    const now = get();
    tint.value = now.color;
    if (all || document.activeElement !== name) name.value = now.name;
    height.value = now.height || "normal";
  };
  bar.show();
  return bar;
}
