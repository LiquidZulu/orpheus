/* The tracks: a lane of notes for each part, and an editor for the one
 * selected, with its synth, channel strip, playing and drum pattern. */
"use strict";

const HUES = { pad: 205, chords: 265, bass: 25, arp: 165, melody: 45, drums: 345 };
const color = (part, light = 65, alpha = 1) => `hsl(${HUES[part]} 60% ${light}% / ${alpha})`;

const desk = {
  tracks: [],        // from the server (desk.py), for the take on screen
  notes: {},
  sections: [],
  duration: 0,
  selected: null,
  solo: new Set(),
  loop: null,        // { start, end, bars } in seconds
  lanes: new Map(),  // part -> its elements
  onsolo: () => {},
  onseek: () => {},          // (seconds)
  onloop: () => {},          // ({ start, end } in seconds)

  /* Show these tracks. The doc's own values are in `docSpec`. */
  show(tracks, docSpec) {
    this.tracks = tracks;
    for (const track of tracks) this.adoptDefaults(track, docSpec);
    if (!this.lanes.size) for (const track of tracks) this.addLane(track);
    for (const track of tracks) this.refreshLane(track);
    this.showEditor();
    refreshControls();
  },

  /* A knob nobody set stands at its own default. */
  adoptDefaults(track, docSpec) {
    const part = docSpec.parts[track.name];
    for (const path of Object.keys(store.base)) {
      if (path.startsWith(`parts.${track.name}.synth.`)) delete store.base[path];
    }
    // the doc's settings are for the doc's synth
    const { path } = track.source;
    const docSound = (part.aux_patch || "") === ((path in store.overrides
      ? store.overrides[path] : part.aux_patch) || "");
    for (const s of Object.values(track.groups).flat().flatMap(settingsIn)) {
      if (!s.path.startsWith("parts.")) continue; // the song's own, such as its energy
      const own = getPath(docSpec, s.path);
      if (!("default" in s)) store.base[s.path] = own ?? "";
      else store.base[s.path] = docSound && typeof own === "number" ? own : s.default;
    }
    store.base[path] = part.aux_patch || "";
    if (track.source.instrument) store.base[track.source.instrument] = part.instrument;
    store.base[`parts.${track.name}.enabled`] = !!part.enabled;
    if (track.pattern) store.base[track.pattern.path] = part.grid ?? null;
  },

  /* The synth a part played with when it was last rendered, "" for none. */
  soundOf(name) {
    const track = this.tracks.find((t) => t.name === name);
    return track?.source.patches.includes(track.sound) ? track.sound : "";
  },

  addLane(track) {
    const { name } = track;
    const title = el("button", { className: "lane-name", textContent: name });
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
    const canvas = el("canvas");
    const lane = el("div", { className: "lane" }, canvas);
    this.makeScrubber(lane);
    head.style.setProperty("--part", color(name));
    $("#arrangement").insertBefore(head, $("#playhead"));
    $("#arrangement").insertBefore(lane, $("#playhead"));
    this.lanes.set(name, { head, title, sound, mute, solo, lane, canvas });
  },

  refreshLane(track) {
    const lane = this.lanes.get(track.name);
    const on = !!store.get(`parts.${track.name}.enabled`);
    const solo = this.solo.has(track.name);
    const heard = on && (!this.solo.size || solo);
    lane.sound.textContent = track.sound.replaceAll("_", " ");
    lane.mute.classList.toggle("on", !on);
    lane.mute.setAttribute("aria-pressed", !on);
    lane.solo.classList.toggle("on", solo);
    lane.solo.setAttribute("aria-pressed", solo);
    lane.head.classList.toggle("selected", this.selected === track.name);
    lane.title.setAttribute("aria-expanded", this.selected === track.name);
    lane.lane.classList.toggle("silent", !heard);
    lane.head.classList.toggle("silent", !heard);
  },

  /* ------------------------------------------------------------- notes */
  setSong({ notes, sections, duration, bpm }) {
    Object.assign(this, { notes, sections, duration, bpm });
    this.drawLanes();
  },

  drawLanes() {
    for (const [name, { canvas }] of this.lanes) this.drawLane(name, canvas);
  },

  drawLane(name, canvas) {
    const { g, w, h } = sized(canvas);
    g.clearRect(0, 0, w, h);
    if (!this.duration) return;
    const x = (s) => s / this.duration * w;
    this.sections.forEach((s, i) => {
      g.fillStyle = i % 2 ? "#ffffff05" : "#ffffff0b";
      g.fillRect(x(s.start), 0, x(s.length), h);
    });
    const notes = this.notes[name];
    if (!notes?.length) return;
    // drums get a row per drum; the rest is by pitch
    const pitches = [...new Set(notes.map((n) => n[2]))].sort((a, b) => a - b);
    const row = name === "drums" ? new Map(pitches.map((p, i) => [p, i])) : null;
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
      const bar = 4 * 60 / this.bpm;
      start = Math.floor(start / bar + 0.01) * bar;
      end = Math.min(Math.ceil(end / bar - 0.01) * bar, this.duration);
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
    this.selected = name;
    for (const t of this.tracks) this.refreshLane(t);
    this.showEditor();
  },

  showEditor() {
    const editor = $("#editor");
    const track = this.tracks.find((t) => t.name === this.selected);
    editor.hidden = !track;
    if (!track) { this.shape = null; return; }
    // rebuilt only when it has different controls, so a dial keeps its focus
    const shape = JSON.stringify([track.name, track.sound, track.groups.Sound.length]);
    if (shape !== this.shape) {
      this.shape = shape;
      editor.style.setProperty("--part", color(track.name));
      editor.replaceChildren(
        el("h1", { textContent: track.name },
          el("span", { className: "hint", textContent: "drag a knob or picture any way (Shift: finely); double-click to undo" })),
        ...(track.pattern ? [pattern.element] : []),
        ...Object.entries(track.groups).map(([title, items]) => controlGroup(title, items)));
    }
    if (track.pattern) pattern.show(track.pattern);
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
  follow(position, bpm) {
    if (!this.cells?.isConnected || !bpm) return;
    const step = position == null ? null : Math.floor(position * bpm / 60 * 4) % this.length;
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
