/* The tracks: a lane of notes for each part, and an editor for the one
 * selected, with its synth, channel strip, playing and drum pattern. */
"use strict";

const HUES = { pad: 205, chords: 265, bass: 25, arp: 165, melody: 45, drums: 345 };
const PART_LIGHT = 62;

/* An added part's hue: by its name, and away from those of the usual ones. */
function hueOf(part) {
  if (part in HUES) return HUES[part];
  let h = 7;
  for (const c of part) h = (h * 31 + c.charCodeAt(0)) % 9973;
  return [95, 300, 5, 232, 65, 125, 185, 320][h % 8];
}

/* How the user likes a part to look: { name, color, height }. */
const partLook = (part) => store.rest(`parts.${part}.look`) || {};
const partName = (part) => partLook(part).name || part.replaceAll("_", " ");

/* A part's colour as [hue, saturation, light], the user's or its own. */
function tone(part) {
  const own = partLook(part).color;
  if (!own) return [hueOf(part), 60, PART_LIGHT];
  const [r, g, b] = [1, 3, 5].map((i) => parseInt(own.slice(i, i + 2), 16) / 255);
  const [hi, lo] = [Math.max(r, g, b), Math.min(r, g, b)];
  const [l, d] = [(hi + lo) / 2, hi - lo];
  if (!d) return [0, 0, 100 * l];
  const h = hi === r ? (g - b) / d : hi === g ? 2 + (b - r) / d : 4 + (r - g) / d;
  return [(h * 60 + 360) % 360, 100 * d / (1 - Math.abs(2 * l - 1)), 100 * l];
}

/* Lighter or darker, for a part whose own colour is about 62. */
function color(part, light = 65, alpha = 1) {
  const [h, s, l] = tone(part);
  return `hsl(${h} ${s}% ${clamp(light + (l - PART_LIGHT) * 0.7, 12, 94)}% / ${alpha})`;
}

/* The same as #rrggbb, which can take an alpha behind it. */
function hex(part) {
  const [h, s, l] = tone(part).map((v, i) => (i ? v / 100 : v));
  const f = (n) => {
    const k = (n + h / 30) % 12;
    const c = l - s * Math.min(l, 1 - l) * Math.max(-1, Math.min(k - 3, 9 - k, 1));
    return Math.round(255 * c).toString(16).padStart(2, "0");
  };
  return `#${f(0)}${f(8)}${f(4)}`;
}

const desk = {
  tracks: [],        // from the server (desk.py), for the take on screen
  notes: {},
  sections: [],
  duration: 0,
  barTimes: [0, 1],  // when each bar begins, in seconds
  selected: null,    // a part, "automation:<knob>" or "section:<i>"
  solo: new Set(),
  loop: null,        // { start, end, bars } in seconds
  lanes: new Map(),  // part -> its elements
  onsolo: () => {},
  onselect: () => {},        // (panel), or null
  onseek: () => {},          // (seconds)
  onloop: () => {},          // ({ start, end } in seconds)

  /* Show these tracks. The doc's own values are in `docSpec`. */
  show(tracks, docSpec) {
    this.tracks = tracks;
    for (const track of tracks) this.adoptDefaults(track, docSpec);
    for (const track of tracks) automation.learn(Object.values(track.groups).flat(), `parts.${track.name}.`);
    for (const track of tracks) if (!this.lanes.has(track.name)) this.addLane(track);
    for (const [name, { head, lane }] of this.lanes) {
      if (tracks.some((t) => t.name === name)) continue;
      head.remove();
      lane.remove();
      this.lanes.delete(name);
      this.solo.delete(name);
      if (this.selected === name) this.selected = null;
    }
    this.refresh();
    refreshControls();
  },

  /* The lanes and the editor, after any change. */
  refresh() {
    const { selected } = this;
    if (/^section:/.test(selected)) this.selected = this.panelFor(selected);
    for (const track of this.tracks) this.refreshLane(track);
    this.arrange();
    if (this.selected !== selected) { // its lane is gone
      for (const track of this.tracks) this.refreshLane(track);
      this.onselect(this.selected);
    }
    this.showEditor();
    form.show();
  },

  /* A knob nobody set stands at its own default. */
  adoptDefaults(track, docSpec) {
    const inDoc = docSpec.parts[track.name];
    const part = inDoc || catalog.roles[track.role];
    for (const path of Object.keys(store.base)) {
      if (path.startsWith(`parts.${track.name}.synth.`)) delete store.base[path];
    }
    // the doc's settings are for the doc's synth
    const { path } = track.source;
    const docSound = (part.aux_patch || "") === ((path in store.overrides
      ? store.overrides[path] : part.aux_patch) || "");
    for (const s of Object.values(track.groups).flat().flatMap(settingsIn)) {
      if (!s.path.startsWith(`parts.${track.name}.`)) continue; // the song's, or another's in the arrangement
      const own = getPath(inDoc, s.path.split(".").slice(2).join("."));
      // what an added part has if nobody said
      if (!("default" in s)) store.base[s.path] = own ?? getPath(catalog.roles[track.role], s.path.split(".").slice(2).join(".")) ?? "";
      else store.base[s.path] = docSound && typeof own === "number" ? own : s.default;
    }
    store.base[path] = part.aux_patch || "";
    store.base[track.source.fl.path] = part.fl_sound || "";
    store.base[track.source.instrument] = part.instrument || "";
    if (track.added) store.base[`parts.${track.name}.role`] = inDoc?.role;
    store.base[`parts.${track.name}.enabled`] = !!part.enabled;
    store.base[`parts.${track.name}.look`] = part.look || {};
    if (track.pattern) store.base[track.pattern.path] = part.grid ?? null;
  },

  /* The synth a part played with when it was last rendered, "" for none. */
  soundOf(name) {
    const track = this.tracks.find((t) => t.name === name);
    return track?.source.patches.includes(track.sound) ? track.sound : "";
  },

  addLane(track) {
    const { name } = track;
    const title = el("button", { className: "lane-name" });
    const sound = el("span", { className: "lane-sound" });
    const mute = el("button", { className: "ms", textContent: "M",
                                title: "part off (saved with the doc)" });
    mute.addEventListener("click", () => {
      const path = `parts.${name}.enabled`;
      store.set(path, !store.get(path));
    });
    const solo = el("button", { className: "ms", textContent: "S",
                                title: "hear only this part (not saved)" });
    solo.addEventListener("click", () => {
      if (!this.solo.delete(name)) this.solo.add(name);
      for (const t of this.tracks) this.refreshLane(t);
      this.onsolo();
    });
    // volume and pan at hand, for mixing
    const [volume, pan] = track.mix.map((item) => {
      const small = knob({ ...item, label: `${name} ${item.label.toLowerCase()}` }, setting(item.path));
      return register(el("div", { className: "mini", title: item.label }, small.node),
                      item.path, [item.path], small.show);
    });
    const head = el("div", { className: "lane-head", title: "open its sound" },
                    title, volume, pan, mute, solo, sound);
    // anywhere on it; the name is a button for the keyboard's sake
    head.addEventListener("click", (e) => {
      if (!e.target.closest(".ms, .knob")) this.select(this.selected === name ? null : name);
    });
    this.makeStylable(head, () => this.select(name));
    const canvas = el("canvas");
    const lane = el("div", { className: "lane" }, canvas);
    this.makeScrubber(lane);
    this.lanes.set(name, { head, title, sound, mute, solo, lane, canvas });
  },

  /* A double-click on a lane's name, or the right button on its box, is for
   * how it looks: the first things in its editor. */
  makeStylable(head, open) {
    const style = () => {
      open();
      const name = $("#editor input.name");
      name?.focus();
      name?.select();
    };
    head.querySelector(".lane-name").addEventListener("dblclick", style);
    head.addEventListener("contextmenu", (e) => {
      if (e.target.closest("[data-knob]")) return; // that has a menu of its own
      e.preventDefault();
      openMenu(e.clientX, e.clientY, head.querySelector(".lane-name").textContent,
        [{ label: "name, colour and height…", run: style }, ...(head.more?.() || [])]);
    });
  },

  /* ------------------------------------------------------ automation lanes */
  curves: new Map(), // knob -> the elements of its lane

  addCurve(knob) {
    const title = el("button", { className: "lane-name" });
    const about = el("span", { className: "lane-sound" });
    const mute = el("button", { className: "ms", textContent: "M", title: "let go of the knob: back to where it was set" });
    mute.addEventListener("click", () => automation.change(knob, { muted: !automation.lane(knob).muted }));
    const head = el("div", { className: "lane-head curve", title: "open this automation" }, title, mute, about);
    const key = `automation:${knob}`;
    head.addEventListener("click", (e) => {
      if (!e.target.closest(".ms")) this.select(this.selected === key && e.detail < 2 ? null : key);
    });
    head.more = () => [
      { label: automation.lane(knob).muted ? "unmute" : "mute", run: () => mute.click() },
      { label: "remove", run: () => automation.remove(knob) }];
    this.makeStylable(head, () => this.select(key));
    const canvas = curveCanvas(knob);
    const lane = el("div", { className: "lane curve" }, canvas);
    this.curves.set(knob, { head, title, about, mute, lane, canvas });
  },

  /* Every lane in its place: a part's automation right under the part, the
   * song's own at the end. */
  arrange() {
    const lanes = automation.lanes;
    for (const [knob, { head, lane }] of this.curves) {
      if (lanes.some((l) => l.knob === knob)) continue;
      head.remove();
      lane.remove();
      this.curves.delete(knob);
      if (this.selected === `automation:${knob}`) this.selected = this.panelFor(this.selected);
    }
    const order = [];
    const add = ({ head, lane }) => order.push(head, lane);
    const curves = (mine) => lanes.filter(mine).forEach((l) => {
      if (!this.curves.has(l.knob)) this.addCurve(l.knob);
      this.refreshCurve(l);
      add(this.curves.get(l.knob));
    });
    for (const { name } of this.tracks) {
      if (this.lanes.has(name)) add(this.lanes.get(name));
      curves((l) => partOf(l.knob) === name);
    }
    curves((l) => !this.lanes.has(partOf(l.knob)));
    // moved only when they must be: moving one ends a drag on it
    const box = $("#arrangement");
    const there = [...box.children].filter((c) => c.matches(".lane, .lane-head"));
    if (there.length !== order.length || there.some((c, i) => c !== order[i])) {
      order.forEach((c) => box.insertBefore(c, $("#loop")));
    }
    for (const { canvas } of this.curves.values()) canvas.redraw();
  },

  refreshCurve(lane) {
    const { head, title, about, mute, lane: box } = this.curves.get(lane.knob);
    const item = automation.knob(lane.knob);
    const selected = this.selected === `automation:${lane.knob}`;
    title.textContent = laneName(lane);
    title.setAttribute("aria-expanded", selected);
    about.textContent = automation.errors[lane.knob] ? `⚠ ${automation.errors[lane.knob]}`
      : !item ? "⚠ not on this sound"
      : lane.kind === "points" && !automation.fits(lane) ? "⚠ out of this knob's range" : `${lane.kind === "code" ? "ƒ " : "↗ "}${automation.title(lane.knob)}`;
    mute.classList.toggle("on", lane.muted);
    mute.setAttribute("aria-pressed", lane.muted);
    head.classList.toggle("selected", selected);
    head.style.setProperty("--part", laneColor(lane));
    for (const e of [head, box]) {
      e.classList.toggle("silent", lane.muted || !item);
      e.dataset.height = lane.height || "normal";
    }
  },

  refreshLane(track) {
    const lane = this.lanes.get(track.name);
    const on = !!store.get(`parts.${track.name}.enabled`);
    const solo = this.solo.has(track.name);
    const somewhere = on || form.entries().some((s) => s.parts?.[track.name]?.enabled);
    const heard = somewhere && (!this.solo.size || solo);
    lane.title.textContent = partName(track.name);
    lane.head.style.setProperty("--part", color(track.name));
    for (const e of [lane.head, lane.lane]) e.dataset.height = partLook(track.name).height || "normal";
    const effects = (store.rest(`parts.${track.name}.chain`) || []).filter((e) => !e.off).length;
    lane.sound.textContent = track.sound.replaceAll("_", " ") + (effects ? ` + ${effects} fx` : "");
    lane.mute.classList.toggle("on", !somewhere);
    lane.mute.classList.toggle("some", somewhere && !on);
    lane.mute.title = on || !somewhere ? "part off (saved with the doc)"
      : "plays only in sections that turn it on. Click: in the whole song, by its energy";
    lane.mute.setAttribute("aria-pressed", !on);
    lane.solo.classList.toggle("on", solo);
    lane.solo.setAttribute("aria-pressed", solo);
    lane.head.classList.toggle("selected", this.selected === track.name);
    lane.title.setAttribute("aria-expanded", this.selected === track.name);
    lane.lane.classList.toggle("silent", !heard);
    lane.head.classList.toggle("silent", !heard);
  },

  /* ------------------------------------------------------------- notes */
  setSong({ notes, sections, duration, bpm, steady, barTimes }) {
    Object.assign(this, { notes, sections, duration, bpm, steady, barTimes });
    form.show();
    if (/^section:/.test(this.selected)) this.showEditor(); // its name and times
    this.drawLanes();
  },

  /* Beats and seconds; the tempo may move. */
  beatAt(seconds) {
    const t = this.barTimes;
    let i = Math.max(0, t.findIndex((at) => at > seconds) - 1);
    if (seconds >= t.at(-1)) i = t.length - 2;
    return 4 * (i + (seconds - t[i]) / (t[i + 1] - t[i]));
  },
  secondsAt(beat) {
    const t = this.barTimes;
    const i = clamp(Math.floor(beat / 4), 0, t.length - 2);
    return t[i] + (t[i + 1] - t[i]) * (beat / 4 - i);
  },
  bpmAt(seconds) {
    const i = Math.floor(this.beatAt(seconds) / 4 + 1e-6);
    const [a, b] = [this.secondsAt(4 * i), this.secondsAt(4 * i + 4)];
    return this.bpm && b > a ? 240 / (b - a) : this.bpm;
  },
  /* The nearest beat, or end of the song. */
  snap(seconds) {
    const beat = this.secondsAt(Math.round(this.beatAt(seconds)));
    return [0, this.duration].reduce((a, b) => (Math.abs(b - seconds) < Math.abs(a - seconds) ? b : a), beat);
  },

  drawLanes() {
    for (const [name, { canvas }] of this.lanes) this.drawLane(name, canvas);
    for (const { canvas } of this.curves.values()) canvas.redraw();
  },

  drawSections(g, w, h) {
    const x = (s) => s / this.duration * w;
    form.sections.forEach((s, i) => {
      g.fillStyle = i % 2 ? "#ffffff05" : "#ffffff0b";
      g.fillRect(x(s.start), 0, x(s.length), h);
    });
  },

  drawLane(name, canvas) {
    const { g, w, h } = sized(canvas);
    g.clearRect(0, 0, w, h);
    if (!this.duration) return;
    const x = (s) => s / this.duration * w;
    this.drawSections(g, w, h);
    const notes = this.notes[name];
    if (!notes?.length) return;
    // drums get a row per drum; the rest is by pitch
    const pitches = [...new Set(notes.map((n) => n[2]))].sort((a, b) => a - b);
    const row = this.tracks.find((t) => t.name === name)?.role === "drums" ? new Map(pitches.map((p, i) => [p, i])) : null;
    const lo = pitches[0];
    const span = Math.max(row ? pitches.length : pitches.at(-1) - lo + 1, 8);
    const tall = Math.max(2, h / span - 0.5);
    for (const [start, length, pitch, vel] of notes) {
      const at = row ? row.get(pitch) : pitch - lo;
      g.fillStyle = color(name, 40 + 35 * vel / 127, 0.9);
      g.fillRect(x(start), h - (at + 1) * h / span, Math.max(1, x(length)), tall);
    }
  },

  /* Click to go there; drag to loop a stretch, in whole bars unless Shift
   * is down. */
  makeScrubber(box) {
    const seconds = (e) => {
      const { left, width } = box.getBoundingClientRect();
      return Math.min(1, Math.max(0, (e.clientX - left) / width)) * this.duration;
    };
    let from = null;   // { x, at } where the button went down
    let drawn = null;  // the loop being drawn, once it is a drag
    box.addEventListener("pointerdown", (e) => {
      if (e.button || !this.duration) return;
      box.setPointerCapture(e.pointerId);
      from = { x: e.clientX, at: seconds(e) };
      drawn = null;
    });
    box.addEventListener("pointermove", (e) => {
      if (!from || (!drawn && Math.abs(e.clientX - from.x) < 5)) return;
      drawn = this.stretch(from.at, seconds(e), !e.shiftKey);
      this.showLoop(drawn);
    });
    box.addEventListener("pointerup", (e) => {
      if (!from) return;
      if (drawn) this.onloop(drawn);
      else this.onseek(seconds(e));
      from = null;
    });
    box.addEventListener("pointercancel", () => {
      from = null;
      this.showLoop(this.loop);
    });
  },

  /* The bars that a drag from `a` to `b` touches, or exactly that stretch. */
  stretch(a, b, bars) {
    let [start, end] = a < b ? [a, b] : [b, a];
    if (bars) {
      start = this.secondsAt(4 * Math.floor(this.beatAt(start) / 4 + 0.01));
      end = Math.min(this.secondsAt(4 * Math.ceil(this.beatAt(end) / 4 - 0.01)), this.duration);
    }
    return { start, end, bars };
  },

  showLoop(loop) {
    const mark = $("#loop");
    mark.hidden = !loop || !this.duration;
    if (mark.hidden) return;
    const lane = $("#timeline");
    const x = (s) => s / this.duration * lane.clientWidth;
    mark.style.left = `${lane.offsetLeft + x(loop.start)}px`;
    mark.style.width = `${x(loop.end - loop.start)}px`;
  },

  /* ------------------------------------------------------------ editor */
  select(name) {
    if (this.selected === name) return;
    this.selected = name;
    this.refresh();
    this.onselect(name);
  },

  /* That panel if there is one; for an automation that is gone, its part's. */
  panelFor(name) {
    const section = name?.match(/^section:(\d+)$/)?.[1];
    if (section) return form.entries()[section] ? name : null;
    const knob = name?.match(/^automation:(.+)/)?.[1];
    if (knob && automation.lane(knob)) return name;
    const part = knob ? partOf(knob) : name;
    return this.tracks.some((t) => t.name === part) ? part : null;
  },

  showEditor() {
    const editor = $("#editor");
    const knob = this.selected?.match(/^automation:(.+)/)?.[1];
    if (knob && automation.lane(knob)) return this.showAutomation(editor, knob);
    const section = this.selected?.match(/^section:(\d+)$/)?.[1];
    if (section && form.entries()[section]) return this.showSection(editor, +section);
    const track = this.tracks.find((t) => t.name === this.selected);
    editor.hidden = !track;
    if (!track) { this.shape = null; return; }
    // rebuilt only when it has different controls, so a dial keeps its focus
    const shape = JSON.stringify([track.name, track.role, track.sound, track.groups.Sound.length]);
    if (shape !== this.shape) {
      this.shape = shape;
      const path = `parts.${track.name}.look`;
      this.style = styleBar(() => ({ name: partName(track.name), color: hex(track.name), height: partLook(track.name).height }),
        (values) => store.set(path, { ...partLook(track.name), ...values }, false, true));
      editor.replaceChildren(
        el("h1", {}, this.style,
          el("span", { className: "hint", textContent: "drag a knob or picture any way (Shift: finely); double-click to undo; right-click to automate" })),
        ...(track.pattern ? [pattern.element] : []),
        ...Object.entries(track.groups).map(([title, items]) => controlGroup(title, items)));
    }
    editor.style.setProperty("--part", color(track.name));
    this.style.show();
    if (track.pattern) pattern.show(track.pattern);
  },

  showSection(editor, i) {
    editor.hidden = false;
    const shape = `section:${i}/${this.tracks.map((t) => `${t.name}:${t.role}`)}`;
    if (this.shape !== shape) {
      this.shape = shape;
      this.panel = form.editor(i);
      editor.replaceChildren(...this.panel);
    }
    editor.style.setProperty("--part", "var(--accent)");
    this.panel.show();
  },

  showAutomation(editor, knob) {
    editor.hidden = false;
    const shape = `automation:${knob}/${!!automation.knob(knob)}`;
    if (shape !== this.shape) {
      this.shape = shape;
      this.panel = automationEditor(knob);
      editor.replaceChildren(...this.panel);
    }
    editor.style.setProperty("--part", laneColor(automation.lane(knob)));
    this.panel.show();
  },
};

/* A canvas's context, matched to its size on screen. */
function sized(canvas) {
  const [w, h] = [canvas.clientWidth, canvas.clientHeight];
  const scale = window.devicePixelRatio || 1;
  const [pw, ph] = [Math.round(w * scale), Math.round(h * scale)];
  if (canvas.width !== pw) canvas.width = pw;
  if (canvas.height !== ph) canvas.height = ph;
  const g = canvas.getContext("2d");
  g.setTransform(scale, 0, 0, scale, 0, 0);
  return { g, w, h };
}

/* --------------------------------------------------------------- drum grid
 * Rows are strings of steps, as in the doc (composer/grid.py): "." or 1-9. */
const pattern = {
  element: el("div", { className: "group pattern" }),
  strength: 7,
  rows: {},     // drum -> steps
  extra: new Set(), // rows added by hand that are still empty

  show(info) {
    this.info = info;
    if (this.painting) return;
    this.rows = { ...info.grid };
    this.draw();
  },

  get length() {
    return Math.max(this.info.steps, ...Object.values(this.rows).map((r) => r.length));
  },
  row(drum) { return (this.rows[drum] || "").padEnd(this.length, "."); },

  draw() {
    const { info } = this;
    const bars = this.length / info.steps;
    const core = new Set(["kick", "snare", "hat_closed", "hat_open"]);
    const shown = info.rows.filter((r) => core.has(r.drum) || this.extra.has(r.drum)
      || /[1-9]/.test(this.rows[r.drum] || ""));

    const tools = el("div", { className: "tools" });
    const choice = (label, options, current, pick) => {
      const select = el("select", { "aria-label": label }, ...options.map(([value, text]) =>
        el("option", { value, textContent: text, selected: value === current })));
      select.addEventListener("change", () => pick(select.value));
      tools.append(el("label", {}, `${label} `, select));
    };
    choice("draw", [[4, "soft"], [7, "normal"], [9, "loud"]], this.strength,
      (v) => { this.strength = +v; });
    choice("length", [1, 2, 4].map((n) => [n, `${n} bar${n > 1 ? "s" : ""}`]), bars,
      (n) => this.resize(+n));
    const hidden = info.rows.filter((r) => !shown.includes(r));
    choice("add", [["", "drum…"], ...hidden.map((r) =>
      [r.drum, r.label + (r.heard ? "" : " (not in this kit)")])], "",
      (drum) => { this.extra.add(drum); this.draw(); });
    const clear = el("button", { textContent: "clear" });
    clear.addEventListener("click", () => { this.rows = { kick: ".".repeat(info.steps) }; this.commit(); });
    const back = el("button", { textContent: "back to the style", disabled: !info.drawn,
      title: "forget the drawing and play the drum style again" });
    back.addEventListener("click", () => { this.extra.clear(); store.set(info.path, null); });
    tools.append(clear, back);

    const steps = el("div", { className: "steps" });
    steps.style.setProperty("--steps", this.length);
    for (const { drum, label, heard } of shown) {
      steps.append(el("span", { className: "drum" + (heard ? "" : " unheard"), textContent: label,
        title: heard ? "" : "the chosen kit has no sound for this drum" }));
      [...this.row(drum)].forEach((v, i) => steps.append(this.cell(drum, label, v, i)));
    }
    this.cells = steps;
    this.lit = null;
    this.element.replaceChildren(
      el("h2", { textContent: "Pattern" }, el("span", { className: "hint", textContent: info.drawn
        ? "yours; Fills still adds its own hits at phrase ends"
        : "what the style plays; draw to make it yours" })),
      tools, steps);
  },

  cell(drum, label, value, i) {
    const cell = el("button", { className: "step", dataset: { drum, step: i } });
    const at = `${label}, bar ${Math.floor(i / this.info.steps) + 1} step ${i % this.info.steps + 1}`;
    cell.setAttribute("aria-label", at);
    cell.title = at;
    if (i % 4 === 0) cell.classList.add("beat");
    if (i && i % this.info.steps === 0) cell.classList.add("bar");
    this.paintCell(cell, value);
    cell.addEventListener("pointerdown", (e) => {
      if (e.button) return;
      e.preventDefault();
      cell.focus();
      // drag on from a hit to erase, from silence to draw
      const now = this.row(drum)[i];
      this.painting = { drum, value: now === "." || +now !== this.strength ? String(this.strength) : "." };
      this.paint(cell);
    });
    cell.addEventListener("keydown", (e) => {
      if (e.key !== "Enter") return; // space plays, here as everywhere
      e.preventDefault();
      this.painting = { drum, value: this.row(drum)[i] === "." ? String(this.strength) : "." };
      this.paint(cell);
      this.finish();
    });
    return cell;
  },

  paintCell(cell, value) {
    cell.classList.toggle("hit", value !== ".");
    cell.style.setProperty("--level", value === "." ? 0 : value / 9);
    cell.setAttribute("aria-pressed", value !== ".");
  },

  /* Paint this cell, and those since the last one: a quick drag skips some. */
  paint(cell) {
    const { drum, value } = this.painting;
    const step = +cell.dataset.step;
    const last = this.painting.last ?? step;
    this.painting.last = step;
    const steps = [...this.row(drum)];
    for (let i = Math.min(last, step); i <= Math.max(last, step); i++) {
      steps[i] = value;
      this.paintCell(this.cells.querySelector(`[data-drum="${drum}"][data-step="${i}"]`), value);
    }
    this.rows[drum] = steps.join("");
  },

  /* The row keeps to itself, however crooked the hand. */
  drag(e) {
    if (!this.painting) return;
    const under = document.elementFromPoint(e.clientX, e.clientY)?.closest(".step");
    if (!under) return;
    this.paint(this.cells.querySelector(
      `[data-drum="${this.painting.drum}"][data-step="${under.dataset.step}"]`));
  },

  finish() {
    if (!this.painting) return;
    this.painting = null;
    this.commit();
  },

  resize(bars) {
    const n = bars * this.info.steps;
    for (const drum of Object.keys(this.rows)) {
      const row = this.row(drum);
      this.rows[drum] = row.repeat(Math.ceil(n / row.length)).slice(0, n);
    }
    this.commit();
  },

  commit() {
    const n = this.length;
    // the kick row stays even when empty: an empty drawing is still a drawing
    const rows = Object.entries(this.rows)
      .filter(([drum, r]) => drum === "kick" || /[1-9]/.test(r))
      .map(([drum, r]) => [drum, r.padEnd(n, ".")]);
    if (!rows.some(([drum]) => drum === "kick")) rows.unshift(["kick", ".".repeat(n)]);
    this.info = { ...this.info, drawn: true };
    this.rows = Object.fromEntries(rows);
    this.draw();
    store.set(this.info.path, { ...this.rows });
  },

  /* Light the column under the playhead. */
  follow(position) {
    if (!this.cells?.isConnected) return;
    const step = position == null ? null : Math.floor(desk.beatAt(position) * 4 + 1e-6) % this.length;
    if (step === this.lit) return;
    this.cells.querySelectorAll(".now").forEach((c) => c.classList.remove("now"));
    if (step != null) {
      this.cells.querySelectorAll(`[data-step="${step}"]`).forEach((c) => c.classList.add("now"));
    }
    this.lit = step;
  },
};
window.addEventListener("pointermove", (e) => pattern.drag(e));
window.addEventListener("pointerup", () => pattern.finish());
window.addEventListener("pointercancel", () => pattern.finish());
