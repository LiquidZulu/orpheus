/* What the song is made of. Its sections share out its length: an edge on the
 * timeline moves between the two it parts, and the song stays as long as it is.
 * Each may have a mood of its own.
 *
 * The doc has them as one list, `sections`, or none: then they are its form's
 * (schema.FORMS). The settings of one are also at `sections.<i>.<name>`, which
 * `store` takes and gives like any other. */
"use strict";

const MOODS = ["energy", "tension", "brightness"];
const EDGE_STEP_S = 0.25; // by arrow key, without snapping
/* What a dragged edge goes to while sections may end anywhere, in beats. */
const SNAPS = { "no snap": 0, "beat": 1, "half bar": 2, "bar": 4, "2 bars": 8, "4 bars": 16, "8 bars": 32 };

const form = {
  own: [],        // those of the doc's form, from the server
  preview: null,  // sections as they would be, while an edge is dragged

  entries() {
    const given = store.rest("sections");
    return given?.length ? given : this.own;
  },

  /* { i, name } if a path is a setting of a section. */
  at(path) {
    const [, i, name] = path.match(/^sections\.(\d+)\.(\w+)$/) || [];
    return name && { i: +i, name };
  },

  /* What a section's setting comes to: its own, or what follows from the song's. */
  value({ i, name }) {
    const entry = this.entries()[i];
    if (!entry || name in entry || !MOODS.includes(name)) return entry?.[name];
    const song = store.rest(name);
    return name === "energy" ? +Math.min(1, song * (entry.level ?? catalog.section_types[entry.type])).toFixed(3) : song;
  },
  has: ({ i, name }) => MOODS.includes(name) && name in (form.entries()[i] || {}),

  /* Settings about to be stored, those of sections put into the list. */
  fold(values) {
    const rest = {};
    let list = null;
    for (const [path, value] of Object.entries(values)) {
      const at = this.at(path);
      if (!at) { rest[path] = value; continue; }
      list ||= (rest.sections || this.entries()).map((s) => ({ ...s }));
      if (!list[at.i]) continue;
      if (value === undefined) delete list[at.i][at.name];
      else list[at.i][at.name] = value;
    }
    if (list) rest.sections = list.map(tidy);
    // another form is about its sections, not about those there were
    else if ("energy_curve" in rest && !("sections" in rest)) rest.sections = [];
    // where they are now is where they were put
    else if (rest["toggles.exact_sections"] === true && desk.sections.length) rest.sections = this.shared(desk.sections, true);
    return rest;
  },

  /* ------------------------------------------------------------- edges */
  get exact() { return !!store.rest("toggles.exact_sections"); },
  get sections() { return this.preview || desk.sections; },
  snap: "no snap", // remembered by the browser: it is about dragging, not the song

  /* The nearest moment to put an edge, no less than `from` and no more than `to`;
   * null if there is none. Counted from where the section before it begins, so that
   * with "4 bars" that one gets whole phrases. */
  snapped(seconds, start, from, to, free) {
    const by = free ? 0 : SNAPS[this.snap];
    if (from > to) return null;
    if (!by) return clamp(seconds, from, to);
    const first = desk.beatAt(start);
    const steps = (s) => (desk.beatAt(s) - first) / by;
    const [least, most] = [Math.ceil(steps(from) - 1e-3), Math.floor(steps(to) + 1e-3)];
    return least > most ? null : desk.secondsAt(first + by * clamp(Math.round(steps(seconds)), least, most));
  },

  /* The sections with the edge before number `k` as near to `seconds` as it can be;
   * `free` of snapping, if that is a choice. */
  moved(k, seconds, free = false) {
    const list = desk.sections.map((s) => ({ ...s }));
    const [a, b] = [list[k - 1], list[k]];
    const last = b.start + b.length;
    if (this.exact) {
      const least = 240 / desk.bpm; // a bar
      const at = this.snapped(seconds, a.start, a.start + least, last - least, free);
      if (at === null) return null;
      b.start = at;
    } else {
      const [from, to] = [a.bar + PHRASE, b.bar + b.bars - PHRASE];
      if (from > to) return null;
      const bar = clamp(Math.round(desk.beatAt(seconds) / 4 / PHRASE) * PHRASE, from, to);
      b.bars += b.bar - bar;
      a.bars = bar - a.bar;
      b.bar = bar;
      b.start = desk.secondsAt(4 * bar);
    }
    a.length = b.start - a.start;
    b.length = last - b.start;
    return list;
  },

  /* Sections as on the timeline, for the doc: by their seconds, or their bars. */
  shared(list, exact) {
    const entries = this.entries();
    const by = exact ? "length" : "bars";
    return list.map((s) => tidy({ ...entries[s.index], share: +(s[by] / sum(list, by)).toFixed(6) }));
  },

  /* Have the song made of these. Automation that is drawn goes with the music. */
  apply(list) {
    const sections = this.shared(list, this.exact);
    const borders = (of) => [...of.map((s) => s.start), of.at(-1).start + of.at(-1).length];
    const [was, is] = [borders(desk.sections), borders(list)];
    const values = { sections };
    if (was.length === is.length && automation.lanes.some((l) => l.points.length)) {
      const along = (t) => {
        const i = was.findIndex((s, k) => t >= s && t < was[k + 1]);
        return i < 0 ? t : +(is[i] + (t - was[i]) / (was[i + 1] - was[i]) * (is[i + 1] - is[i])).toFixed(3);
      };
      values.automation = automation.lanes.map((l) => (l.knob.startsWith("tempo.") ? l
        : { ...l, points: l.points.map((p) => ({ ...p, at: along(p.at) })) }));
    }
    // what is on screen, until the server has made it
    desk.sections = list.map((s, index) => ({ ...s, index, entry: sections[index] }));
    store.setAll(values);
    this.show();
  },

  /* --------------------------------------------------------- one section */
  /* The one before gets its time, or for the first the one after. */
  remove(i) {
    const list = this.entries().map((s) => ({ ...s }));
    if (list.length < 2) return;
    list[i ? i - 1 : 1].share += list[i].share;
    store.set("sections", list.toSpliced(i, 1));
  },

  /* In two, at a moment, or in the middle. */
  split(i, seconds) {
    const k = desk.sections.findIndex((s) => s.index === i);
    const s = desk.sections[k];
    if (!s) return;
    const least = 240 / desk.bpm;
    const free = this.exact ? this.snapped(seconds, s.start, s.start + least, s.start + s.length - least) : 0;
    if (free === null || (!this.exact && s.bars < 2 * PHRASE)) return setStatus("too short to split" + (this.exact && SNAPS[this.snap] ? " at this snap" : ""));
    const list = desk.sections.flatMap((o, n) => (n === k ? [{ ...o, length: 0, bars: 0 }, { ...o }] : [o]));
    // the edge goes between two that share what the one had
    const [at, bar] = this.exact
      ? [free]
      : (() => { const b = clamp(Math.round(desk.beatAt(seconds) / 4 / PHRASE) * PHRASE, s.bar + PHRASE, s.bar + s.bars - PHRASE); return [desk.secondsAt(4 * b), b]; })();
    Object.assign(list[k], { length: at - s.start, bars: this.exact ? s.bars : bar - s.bar });
    Object.assign(list[k + 1], { start: at, length: s.start + s.length - at, bar, bars: this.exact ? s.bars : s.bar + s.bars - bar });
    this.apply(list);
  },

  menu(i, seconds) {
    return [
      { label: "open: its mood and type", run: () => desk.select(`section:${i}`) },
      { label: "split here", run: () => this.split(i, seconds) },
      ...(this.entries().length > 1 ? [{ label: "remove", run: () => this.remove(i) }] : []),
      ...(store.rest("sections")?.length ? [{ label: `all back to the form “${store.rest("energy_curve").replaceAll("_", " ")}”`, run: () => store.set("sections", []) }] : [])];
  },

  /* ------------------------------------------------------ on the timeline */
  setUp() {
    this.box = el("div", { id: "sections" });
    $("#timeline").append(this.box);
    const kept = localStorage.getItem("snap");
    if (Object.hasOwn(SNAPS, kept)) this.snap = kept;
    this.snaps = el("select", { id: "snap", "aria-label": "Snap edges to", hidden: true,
      title: "what a section's edge goes to when you drag it (Shift: anywhere)" },
      ...Object.keys(SNAPS).map((value) => el("option", { value, textContent: SNAPS[value] ? `snap: ${value}` : value })));
    this.snaps.value = this.snap;
    this.snaps.addEventListener("change", () => {
      this.snap = this.snaps.value;
      localStorage.setItem("snap", this.snap);
    });
    $("#timeline-head").append(this.snaps);
    $("#timeline").addEventListener("contextmenu", (e) => {
      const { left, width } = $("#timeline").getBoundingClientRect();
      const at = (e.clientX - left) / width * desk.duration;
      const s = desk.sections.findLast((o) => o.start <= at);
      if (!s) return;
      e.preventDefault();
      openMenu(e.clientX, e.clientY, s.name, this.menu(s.index, at));
    });
  },

  /* Names and edges in their places. Made again only for other sections, so that
   * one keeps its focus. */
  show() {
    const { sections } = this;
    if (this.box.childElementCount !== Math.max(0, 2 * sections.length - 1)) {
      this.names = sections.map((_, k) => {
        const name = el("button", { className: "section-name" });
        name.addEventListener("pointerdown", (e) => e.stopPropagation()); // no seeking
        name.addEventListener("click", () => {
          const panel = `section:${desk.sections[k].index}`;
          desk.select(desk.selected === panel ? null : panel);
        });
        return name;
      });
      this.edges = sections.slice(1).map((_, k) => this.edge(k + 1));
      this.box.replaceChildren(...this.names, ...this.edges);
    }
    this.snaps.hidden = !this.exact; // else it is always whole phrases
    const x = (s) => `${100 * s / desk.duration}%`;
    sections.forEach((s, k) => {
      const name = this.names[k];
      const own = MOODS.some((m) => this.has({ i: s.index, name: m }));
      name.textContent = s.name + (own ? " •" : "");
      name.title = own ? "has a mood of its own" : "open: its mood and type";
      name.style.left = x(s.start);
      name.style.maxWidth = `calc(${x(s.length)} - 6px)`;
      name.setAttribute("aria-expanded", desk.selected === `section:${s.index}`);
      if (!k) return;
      const edge = this.edges[k - 1];
      edge.style.left = x(s.start);
      edge.setAttribute("aria-label", `Between ${sections[k - 1].name} and ${s.name}`);
      edge.setAttribute("aria-valuenow", Math.round(s.start));
      edge.setAttribute("aria-valuetext", clock(s.start, 1));
    });
  },

  edge(k) {
    const edge = el("div", { className: "edge", role: "slider", tabIndex: 0, "aria-valuemin": 0,
      title: "drag to give one of these sections more of the song, and the other less" });
    let held = null;
    const show = (list) => {
      this.preview = list;
      this.show();
      desk.drawLanes();
      drawTimeline();
    };
    const drop = (keep) => {
      if (!held) return;
      const { preview } = this;
      held = null;
      dragging = false;
      bubbleAt(0, 0, "");
      $("#bubble").hidden = true;
      window.removeEventListener("keydown", onkey, true);
      this.preview = null;
      if (keep && preview && Math.abs(preview[k].start - desk.sections[k].start) > 1e-3) this.apply(preview);
      show(null);
    };
    const onkey = (e) => { if (e.key === "Escape") { e.stopPropagation(); drop(false); } };
    edge.addEventListener("pointerdown", (e) => {
      e.stopPropagation();
      if (e.button || dragging || !desk.duration) return;
      edge.setPointerCapture(e.pointerId);
      held = { off: e.clientX - this.box.getBoundingClientRect().left - desk.sections[k].start / desk.duration * this.box.clientWidth };
      dragging = true;
      window.addEventListener("keydown", onkey, true);
    });
    edge.addEventListener("pointermove", (e) => {
      if (!held) return;
      const { left, top, width, bottom } = this.box.getBoundingClientRect();
      const list = this.moved(k, (e.clientX - held.off - left) / width * desk.duration, e.shiftKey);
      if (!list) return bubbleAt(e.clientX, top - 6, this.exact && SNAPS[this.snap] ? `no room at this snap (${this.snap})` : "no room: both are as short as they get", bottom + 6);
      show(list);
      const long = (s) => `${s.name} ${clock(s.length, this.exact ? 1 : 0)}`;
      bubbleAt(left + list[k].start / desk.duration * width, top - 6,
        `${long(list[k - 1])}  |  ${long(list[k])}`, bottom + 6);
    });
    edge.addEventListener("pointerup", () => drop(true));
    edge.addEventListener("pointercancel", () => drop(false));
    edge.addEventListener("keydown", (e) => {
      const way = { ArrowLeft: -1, ArrowRight: 1 }[e.key];
      if (!way) return;
      e.preventDefault();
      e.stopPropagation(); // the timeline would seek
      const { start, bar } = desk.sections[k];
      const by = SNAPS[this.snap];
      const list = this.moved(k, !this.exact ? desk.secondsAt(4 * (bar + way * PHRASE))
        : by ? desk.secondsAt(desk.beatAt(start) + way * by) : start + way * EDGE_STEP_S);
      if (list && list[k].start !== start) this.apply(list);
    });
    return edge;
  },

  /* ------------------------------------------------------------- its panel */
  editor(i) {
    const still = "it is for the whole section: automate the song's";
    const item = (name) => ({ path: `sections.${i}.${name}`, label: name[0].toUpperCase() + name.slice(1),
      type: "slider", min: 0, max: 1, step: 0.01, still });
    const title = el("span");
    const kind = el("select", { "aria-label": "Type" }, ...Object.keys(catalog.section_types).map((value) =>
      el("option", { value, textContent: value })));
    kind.addEventListener("change", () => store.setAll({ [`sections.${i}.type`]: kind.value, [`sections.${i}.level`]: undefined }));
    const button = (text, run) => {
      const b = el("button", { textContent: text });
      b.addEventListener("click", run);
      return b;
    };
    const like = button("same mood as the song", () => store.reset(MOODS.map((m) => `sections.${i}.${m}`)));
    const gone = button("remove", () => this.remove(i));
    const nodes = [
      el("h1", {}, title, el("span", { className: "hint", textContent: "drag its edges on the timeline to make it longer or shorter" })),
      el("div", { className: "tools" }, el("label", {}, "type ", kind), like,
        button("split in two", () => { const s = desk.sections.find((o) => o.index === i); if (s) this.split(i, s.start + s.length / 2); }), gone),
      el("div", { className: "group" }, el("div", { className: "rows" }, buildControl({
        type: "mood", label: "Mood of this section", path: `sections.${i}.energy`,
        energy: item("energy"), tension: item("tension"), brightness: item("brightness") })))];
    nodes.show = () => {
      const s = this.sections.find((o) => o.index === i);
      const entry = this.entries()[i];
      title.textContent = s ? `${s.name}, ${clock(s.start)} to ${clock(s.start + s.length)}` : `${entry.type}, left out: the song is too short`;
      kind.value = entry.type;
      like.disabled = !MOODS.some((name) => this.has({ i, name }));
      gone.disabled = this.entries().length < 2;
    };
    return nodes;
  },
};

const PHRASE = 4; // bars (composer/clock.py)
const sum = (list, name) => list.reduce((a, s) => a + s[name], 0);

/* An entry with its settings in the order the server has them. */
const tidy = (entry) => Object.fromEntries(["type", "share", "level", ...MOODS]
  .filter((k) => entry[k] !== undefined).map((k) => [k, entry[k]]));
