/* What the song is made of. Its sections share out its length: an edge on the
 * timeline moves between the two it parts, and the song stays as long as it is.
 * Each may have a mood of its own, and parts that play something else, or not at all.
 *
 * The doc has them as one list, `sections`, or none: then they are its form's
 * (schema.FORMS). The settings of one are also at `sections.<i>.<name>`, and
 * `sections.<i>.parts.<part>.<name>`, which `store` takes and gives like any other. */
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
    const [, i, part, name] = path.match(/^sections\.(\d+)\.(?:parts\.(\w+)\.)?(\w+)$/) || [];
    return name && { i: +i, part, name };
  },
  ownOf({ i, part, name }) {
    const entry = this.entries()[i];
    return (part ? entry?.parts?.[part] : entry)?.[name];
  },

  /* What a section's setting comes to: its own, or what follows from the song's. */
  value({ i, part, name }) {
    const entry = this.entries()[i];
    const own = this.ownOf({ i, part, name });
    if (own !== undefined) return own;
    if (part) return name === "enabled" ? undefined : store.rest(`parts.${part}.${name}`);
    if (!entry || !MOODS.includes(name)) return undefined;
    const song = store.rest(name);
    return name === "energy" ? +Math.min(1, song * (entry.level ?? catalog.section_types[entry.type])).toFixed(3) : song;
  },
  has: (at) => (!!at.part || MOODS.includes(at.name)) && form.ownOf(at) !== undefined,

  /* Settings about to be stored, those of sections put into the list. */
  fold(values) {
    const rest = {};
    let list = null;
    for (const [path, value] of Object.entries(values)) {
      const at = this.at(path);
      if (!at) { rest[path] = value; continue; }
      list ||= (rest.sections || this.entries()).map((s) => ({ ...s }));
      if (!list[at.i]) continue;
      let into = list[at.i];
      if (at.part) {
        into.parts = { ...into.parts, [at.part]: { ...into.parts?.[at.part] } };
        into = into.parts[at.part];
      }
      if (value === undefined) delete into[at.name];
      else into[at.name] = value;
    }
    if (list) rest.sections = list.map(tidy);
    // a tempo asked for is one to have
    if (store.rest("tempo.bpm") && !("tempo.bpm" in rest)
      && ["tempo.min", "tempo.max", "energy_curve"].some((k) => k in rest)) rest["tempo.bpm"] = null;
    if (list) return rest;
    // another form is about its sections, not about those there were
    if ("energy_curve" in rest && !("sections" in rest)) rest.sections = [];
    // where they are now is where they were put
    else if (rest["toggles.exact_sections"] === true && desk.sections.length) rest.sections = this.shared(desk.sections, true);
    return rest;
  },

  /* Whether the song has been rippled, and has not been given another length since: then
   * its tempo and the bars of every section stay (composer/clock.py). */
  get held() {
    const [bpm, list] = [store.rest("tempo.bpm"), this.entries()];
    return !!bpm && !this.exact && list.every((s) => s.bars)
      && Math.abs(sum(list, "bars") * 240 / bpm - store.rest("duration")) < 0.05;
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

  /* Sections as on the timeline, for the doc: by their seconds, or their bars. One
   * that is new has its entry in `made`. */
  shared(list, exact, entries = this.entries(), held = this.held) {
    const by = exact ? "length" : "bars";
    return list.map((s) => tidy({ ...(s.made || entries[s.index]), share: +(s[by] / sum(list, by)).toFixed(9),
                                  bars: held && !exact ? s.bars : undefined }));
  },

  /* Have the song made of these. Automation that is drawn goes with the music. */
  apply(list, entries, ripple = null) {
    const sections = this.shared(list, this.exact, entries, this.held || !!ripple);
    const values = { sections, ...ripple };
    const there = new Map(list.filter((s) => !s.made).map((s) => [s.index, s]));
    if (there.size === desk.sections.length && automation.lanes.some((l) => l.points.length)) {
      const along = (t) => {
        const was = desk.sections.findLast((s) => t > s.start - 0.005); // one at an edge is the later one's
        const is = was && there.get(was.index);
        const [end, over] = [borderAfter(desk.sections), t - borderAfter(desk.sections)];
        // what is trimmed goes, and the rest is as it was
        if (ripple) return !is ? t : +(t > end + 0.005 ? borderAfter(list) + over : is.start + Math.min(Math.max(0, t - was.start), is.length)).toFixed(3);
        return is && t <= was.start + was.length ? +(is.start + Math.max(0, t - was.start) / was.length * is.length).toFixed(3) : t;
      };
      values.automation = automation.lanes.map((l) => (l.knob.startsWith("tempo.") ? l
        : { ...l, points: l.points.map((p) => ({ ...p, at: along(p.at) })) }));
    }
    // what is on screen, until the server has made it
    desk.sections = list.map((s, index) => ({ ...s, index, entry: sections[index] }));
    store.setAll(values);
    this.show();
  },

  /* ------------------------------------------------------------- ripples
   * One section gets longer or shorter by whole bars, and all after it move along as
   * they are: the song's length follows, and its tempo stays. */
  rippled(k, seconds) {
    const list = desk.sections.map((s) => ({ ...s }));
    const s = list[k];
    const bar = 240 / desk.steady;
    const by = this.exact ? Math.max(1, SNAPS[this.snap] / 4) : 1;
    const total = borderAfter(list);
    const wanted = Math.round((seconds - s.start - s.length) / bar / by) * by;
    // as short as a bar, and a song of 10 s to 10 minutes
    const least = Math.max(1 - s.bars, Math.ceil((0.5 * bar - s.length) / bar), Math.ceil((10 - total) / bar));
    const most = Math.floor((600 - total) / bar);
    const n = least > most ? 0 : clamp(wanted, least, most);
    s.bars += n;
    s.length += n * bar;
    for (const o of list.slice(k + 1)) {
      o.start += n * bar;
      o.bar += n;
    }
    return list;
  },

  /* `list` from there: with what it was written for, should trims be plain ones. */
  ripple(list, entries = this.entries(), more = {}) {
    if (automation.lanes.some((l) => !l.muted && l.knob.startsWith("tempo."))) {
      return setStatus("the tempo is automated, so the rest cannot stay as it is: mute that to ripple", "err");
    }
    const now = new Map(desk.sections.map((s) => [s.index, s.bars]));
    const written = entries.map((e, i) => {
      const s = list.find((o) => o.index === i);
      const most = Math.max(e.written || 0, now.get(i) || 0);
      return tidy({ ...e, written: s && most > s.bars ? most : undefined });
    });
    this.apply(list, written, { duration: +borderAfter(list).toFixed(3), "tempo.bpm": desk.steady, ...more });
  },

  /* Without a section, and without a gap. */
  rippleRemove(i) {
    const gone = desk.sections.find((s) => s.index === i);
    if (!gone || desk.sections.length < 2) return;
    const list = desk.sections.filter((s) => s !== gone).map((s) => (s.start < gone.start ? { ...s }
      : { ...s, start: s.start - gone.length, bar: s.bar - gone.bars }));
    if (borderAfter(list) < 10) return setStatus("the song would be too short");
    // its automation goes with it
    const [from, to] = [gone.start - 0.005, gone.start + gone.length - 0.005];
    const lanes = automation.lanes.map((l) => {
      const points = l.points.filter((p) => p.at < from || p.at >= to)
        .map((p) => (p.at < from ? p : { ...p, at: +(p.at - gone.length).toFixed(3) }));
      return points.length ? { ...l, points } : l;
    });
    this.ripple(list, identified(this.entries()), lanes.length ? { automation: lanes } : {});
  },

  /* --------------------------------------------------------- one section */
  /* The one before gets its time, or for the first the one after. */
  remove(i) {
    const list = this.entries().map((s) => ({ ...s }));
    if (list.length < 2) return;
    const to = list[i ? i - 1 : 1];
    to.share += list[i].share;
    if (to.bars) to.bars += list[i].bars || 0;
    store.set("sections", identified(list).toSpliced(i, 1).map(tidy));
  },

  /* A new one before number `k` on the timeline. It takes a phrase from each of its
   * neighbours, or two from one of them. */
  insert(k, type) {
    const list = desk.sections.map((s) => ({ ...s }));
    const [a, b] = [list[k - 1], list[k]];
    const [by, phrase] = this.exact ? ["length", PHRASE * 240 / desk.bpm] : ["bars", PHRASE];
    const spare = (s) => (s ? Math.floor(s[by] / phrase + 0.01) - 1 : 0); // each keeps one
    let [fromA, fromB] = [Math.min(1, spare(a)), Math.min(1, spare(b))];
    if (!fromA) fromB = Math.min(2, spare(b));
    if (!fromB) fromA = Math.min(2, spare(a));
    if (!(fromA + fromB > 0)) return setStatus("no room there: make a section beside it longer first");
    if (a) a[by] -= fromA * phrase;
    if (b) b[by] -= fromB * phrase;
    const entries = identified(this.entries());
    const made = { type, id: freshId(entries, type) };
    list.splice(k, 0, { index: -1, made, entry: made, name: type, mult: catalog.section_types[type],
      start: 0, length: 0, bar: 0, bars: 0, [by]: (fromA + fromB) * phrase });
    let [start, bar] = [0, 0];
    for (const s of list) {
      Object.assign(s, { start, bar });
      if (!this.exact) s.length = desk.secondsAt(4 * (bar + s.bars)) - start;
      start += s.length;
      bar += s.bars;
    }
    this.apply(list, entries);
    desk.select(`section:${k}`);
  },

  /* What a new section between two could be. */
  insertMenu(x, y, k) {
    const [a, b] = [desk.sections[k - 1], desk.sections[k]];
    openMenu(x, y, a && b ? `insert between ${a.name} and ${b.name}` : a ? "insert at the end" : "insert at the start",
      Object.keys(catalog.section_types).map((type) => ({ label: type, run: () => this.insert(k, type) })));
  },

  /* In two, at a moment, or in the middle. */
  split(i, seconds) {
    const k = desk.sections.findIndex((s) => s.index === i);
    const s = desk.sections[k];
    if (!s) return;
    const least = 240 / desk.bpm;
    const free = this.exact ? this.snapped(seconds, s.start, s.start + least, s.start + s.length - least) : 0;
    if (free === null || (!this.exact && s.bars < 2 * PHRASE)) return setStatus("too short to split" + (this.exact && SNAPS[this.snap] ? " at this snap" : ""));
    const entries = identified(this.entries());
    const made = { ...entries[i], id: freshId(entries, entries[i].type) };
    const list = desk.sections.flatMap((o, n) => (n === k ? [{ ...o, length: 0, bars: 0 }, { ...o, made }] : [o]));
    // the edge goes between two that share what the one had
    const [at, bar] = this.exact
      ? [free]
      : (() => { const b = clamp(Math.round(desk.beatAt(seconds) / 4 / PHRASE) * PHRASE, s.bar + PHRASE, s.bar + s.bars - PHRASE); return [desk.secondsAt(4 * b), b]; })();
    Object.assign(list[k], { length: at - s.start, bars: this.exact ? s.bars : bar - s.bar });
    Object.assign(list[k + 1], { start: at, length: s.start + s.length - at, bar, bars: this.exact ? s.bars : s.bar + s.bars - bar });
    const lanes = automation.lanes; // nothing moves, so neither do they
    this.apply(list, entries);
    if (lanes.length) store.set("automation", lanes);
  },

  menu(i, seconds, x, y) {
    const k = desk.sections.findIndex((s) => s.index === i);
    return [
      { label: "open: its mood and parts", run: () => desk.select(`section:${i}`) },
      { label: "insert one before it…", run: () => this.insertMenu(x, y, k) },
      { label: "insert one after it…", run: () => this.insertMenu(x, y, k + 1) },
      { label: "split here", run: () => this.split(i, seconds) },
      ...(this.entries().length > 1 ? [{ label: "remove", run: () => this.remove(i) },
        { label: "remove, and close the gap", run: () => this.rippleRemove(i) }] : []),
      ...(store.rest("sections")?.length ? [{ label: `all back to the form “${store.rest("energy_curve").replaceAll("_", " ")}”`, run: () => store.set("sections", []) }] : [])];
  },

  /* ------------------------------------------------------ on the timeline */
  setUp() {
    this.box = el("div", { id: "sections" });
    $("#timeline").append(this.box);
    const kept = localStorage.getItem("snap");
    if (Object.hasOwn(SNAPS, kept)) this.snap = kept;
    this.snaps = el("select", { id: "snap", "aria-label": "Snap edges to", hidden: true,
      title: "what a section's edge goes to when you drag it (Ctrl: anywhere)" },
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
      openMenu(e.clientX, e.clientY, s.name, this.menu(s.index, at, e.clientX, e.clientY));
    });
  },

  /* Names and edges in their places. Made again only for other sections, so that
   * one keeps its focus. */
  show() {
    const { sections } = this;
    if (this.box.childElementCount !== 2 * sections.length) {
      this.names = sections.map((_, k) => {
        const name = el("button", { className: "section-name" });
        name.addEventListener("pointerdown", (e) => e.stopPropagation()); // no seeking
        name.addEventListener("click", () => {
          const panel = `section:${desk.sections[k].index}`;
          desk.select(desk.selected === panel ? null : panel);
        });
        return name;
      });
      // the last one is the song's end
      this.edges = sections.map((_, k) => this.edge(k + 1));
      this.box.replaceChildren(...this.names, ...this.edges);
    }
    this.snaps.hidden = !this.exact; // else it is always whole phrases
    const x = (s) => `${100 * s / desk.duration}%`;
    sections.forEach((s, k) => {
      const name = this.names[k];
      const own = MOODS.some((m) => this.has({ i: s.index, name: m }));
      const parts = Object.keys(this.entries()[s.index]?.parts || {});
      name.textContent = s.name + (own || parts.length ? " •" : "");
      name.title = [own && "has a mood of its own", parts.length && `differs in ${parts.map(partName).join(", ")}`]
        .filter(Boolean).join("; ") || "open: its mood and parts";
      name.style.left = x(s.start);
      name.style.maxWidth = `calc(${x(s.length)} - 6px)`;
      name.setAttribute("aria-expanded", desk.selected === `section:${s.index}`);
      const [edge, end, next] = [this.edges[k], s.start + s.length, sections[k + 1]];
      edge.style.left = x(end);
      edge.setAttribute("aria-label", next ? `Between ${s.name} and ${next.name}` : "End of the song");
      edge.setAttribute("aria-valuenow", Math.round(end));
      edge.setAttribute("aria-valuetext", clock(end, 1));
    });
  },

  edge(k) {
    const edge = el("div", { className: "edge", role: "slider", tabIndex: 0, "aria-valuemin": 0,
      title: k === desk.sections.length ? "drag to make the last section, and the song, longer or shorter"
        : "drag to give one of these sections more of the song, and the other less; with Shift, to ripple: only the one before "
          + "changes, and all after it move along. Right-click to insert one" });
    const atEnd = () => k === desk.sections.length;
    const place = (list) => (list[k] ? list[k].start : borderAfter(list));
    edge.addEventListener("contextmenu", (e) => {
      e.preventDefault();
      e.stopPropagation();
      const { left, bottom } = edge.getBoundingClientRect();
      this.insertMenu(e.clientX || left, e.clientY || bottom, k);
    });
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
      const { ripple } = held;
      held = null;
      dragging = false;
      bubbleAt(0, 0, "");
      $("#bubble").hidden = true;
      window.removeEventListener("keydown", onkey, true);
      this.preview = null;
      if (keep && preview && Math.abs(place(preview) - place(desk.sections)) > 1e-3) {
        if (ripple) this.ripple(preview);
        else this.apply(preview);
      }
      show(null);
    };
    const onkey = (e) => { if (e.key === "Escape") { e.stopPropagation(); drop(false); } };
    edge.addEventListener("pointerdown", (e) => {
      e.stopPropagation();
      if (e.button || dragging || !desk.duration) return;
      edge.setPointerCapture(e.pointerId);
      held = { off: e.clientX - this.box.getBoundingClientRect().left - place(desk.sections) / desk.duration * this.box.clientWidth };
      dragging = true;
      window.addEventListener("keydown", onkey, true);
    });
    edge.addEventListener("pointermove", (e) => {
      if (!held) return;
      const { left, top, width, bottom } = this.box.getBoundingClientRect();
      const at = (e.clientX - held.off - left) / width * desk.duration;
      held.ripple = e.shiftKey || atEnd();
      if (held.ripple) {
        const list = this.rippled(k - 1, at);
        show(list);
        const [now, was] = [list[k - 1], desk.sections[k - 1]];
        return bubbleAt(left + place(list) / desk.duration * width, top - 6, `${now.name} ${was.bars} → ${now.bars} bars  |  song ${
          clock(borderAfter(desk.sections))} → ${clock(borderAfter(list))}`, bottom + 6);
      }
      const list = this.moved(k, at, e.ctrlKey || e.metaKey);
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
      if (e.shiftKey || atEnd()) {
        const step = (this.exact ? Math.max(1, SNAPS[this.snap] / 4) : 1) * 240 / desk.steady;
        const list = this.rippled(k - 1, place(desk.sections) + way * step);
        if (Math.abs(place(list) - place(desk.sections)) > 1e-3) this.ripple(list);
        return;
      }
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
    kind.addEventListener("change", () => store.set("sections", identified(this.entries())
      .map((s, k) => tidy(k === i ? { ...s, type: kind.value, level: undefined, name: undefined } : s))));
    const called = el("input", { type: "text", className: "name", placeholder: "custom", maxLength: 40, size: 14,
      title: "sections with the same name share their chords and motif" });
    called.setAttribute("aria-label", "Name");
    called.addEventListener("change", () => store.set(`sections.${i}.name`, called.value.trim() || undefined));
    called.addEventListener("keydown", (e) => { if (e.key === "Enter") called.blur(); });
    const naming = el("label", {}, "name ", called);
    const button = (text, run) => {
      const b = el("button", { textContent: text });
      b.addEventListener("click", run);
      return b;
    };
    const like = button("same mood as the song", () => store.reset(MOODS.map((m) => `sections.${i}.${m}`)));
    const gone = button("remove", () => this.remove(i));
    const nodes = [
      el("h1", {}, title, el("span", { className: "hint", textContent: "drag its edges on the timeline to make it longer or shorter; with Shift, all after it move along" })),
      el("div", { className: "tools" }, el("label", {}, "type ", kind), naming, like,
        button("split in two", () => { const s = desk.sections.find((o) => o.index === i); if (s) this.split(i, s.start + s.length / 2); }), gone),
      el("div", { className: "group" }, el("div", { className: "rows" }, buildControl({
        type: "mood", label: "Mood of this section", path: `sections.${i}.energy`,
        energy: item("energy"), tension: item("tension"), brightness: item("brightness") }))),
      el("div", { className: "group" }, el("h2", {}, "Parts", el("span", { className: "hint",
        textContent: "what plays here, and with what sound; double-click a knob: as in the song" })),
      el("div", { className: "section-parts" }, ...desk.tracks.map((track) => this.partRow(i, track, still))),
      this.adder(i))];
    const rows = [...nodes.at(-1).querySelectorAll(".part-row")];
    nodes.show = () => {
      const s = this.sections.find((o) => o.index === i);
      const entry = this.entries()[i];
      title.textContent = s ? `${s.name}, ${clock(s.start)} to ${clock(s.start + s.length)}` : `${entry.type}, left out: the song is too short`;
      kind.value = entry.type;
      naming.hidden = entry.type !== "custom";
      if (document.activeElement !== called) called.value = entry.name || "";
      like.disabled = !MOODS.some((name) => this.has({ i, name }));
      gone.disabled = this.entries().length < 2;
      rows.forEach((row) => row.show());
    };
    return nodes;
  },

  /* ------------------------------------------------------------- added parts
   * A part of the song like the others, but off: it plays in the sections that want it. */
  adder(i) {
    const option = (value, text) => el("option", { value, textContent: text.replaceAll("_", " ") });
    const add = el("select", { className: "add", "aria-label": "Add a part" }, option("", "+ add a part…"),
      ...(catalog.patches.length ? [el("optgroup", { label: "Synths" }, ...catalog.patches.map((p) => option(`${p.kit ? "kit" : "synth"}:${p.name}`, p.name)))] : []),
      ...instrumentOptions(true, (name, text) => option(`drums:${name}`, text)),
      ...Object.entries(catalog.instruments).map(([label, names]) =>
        el("optgroup", { label }, ...names.map((n) => option(`${label}:${n}`, n)))),
      ...flOptions(catalog, (n, text) => option(`fl:${n}`, text)));
    add.addEventListener("change", () => {
      const [kind, sound] = add.value.split(":");
      add.value = "";
      const patch = kind === "kit" || kind === "synth";
      const bought = kind === "fl" && Object.entries(catalog.fl.families).find(([, names]) => names.includes(sound))[0];
      this.addPart(i, sound || "drum_kit", {
        role: kind === "kit" || kind === "drums" || bought && bought.endsWith("kits") ? "drums"
          : ROLE_OF[bought || kind] || "melody",
        ...(patch ? { aux_patch: sound } : bought ? { fl_sound: sound } : { instrument: sound }) });
    });
    return add;
  },

  addPart(i, sound, settings) {
    const base = sound.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^[^a-z]+/, "").slice(0, 34) || "part";
    const taken = new Set(["texture", ...desk.tracks.map((t) => t.name), ...Object.keys(state.docSpec.parts)]);
    let name = base;
    for (let n = 2; taken.has(name); n++) name = `${base}_${n}`;
    store.setAll({ ...Object.fromEntries(Object.entries(settings).map(([k, v]) => [`parts.${name}.${k}`, v])),
                   [`sections.${i}.parts.${name}.enabled`]: true });
  },

  /* Without a part, or with only some of its settings, in every section. */
  stripped(name, keep = []) {
    if (!this.entries().some((s) => s.parts?.[name])) return {};
    return { sections: this.entries().map((s) => (!s.parts?.[name] ? s : tidy({ ...s, parts: { ...s.parts,
      [name]: Object.fromEntries(Object.entries(s.parts[name]).filter(([k]) => keep.includes(k))) } }))) };
  },

  changeRole(name, role) {
    // the usual register and level of what it plays now
    const usual = ["gain", "octave", "velocity", "reverb", "activation", "humanize"]
      .filter((k) => catalog.roles[role][k] !== undefined).map((k) => [`parts.${name}.${k}`, catalog.roles[role][k]]);
    store.setAll({ [`parts.${name}.role`]: role, ...Object.fromEntries(usual),
                   ...this.stripped(name, ["enabled", "gain", "aux_patch", "fl_sound"]) });
  },

  removePart(name) {
    for (const p of Object.keys(store.overrides)) if (p.startsWith(`parts.${name}.`)) delete store.overrides[p];
    const mine = (l) => l.knob.startsWith(`parts.${name}.`);
    store.setAll({ [`parts.${name}.role`]: state.docSpec.parts[name] ? "" : undefined, ...this.stripped(name),
                   ...(automation.lanes.some(mine) && { automation: automation.lanes.filter((l) => !mine(l)) }) });
  },

  /* One part in one section: whether it plays, its sound, volume, octave and pattern. */
  partRow(i, track, still) {
    const { name, source } = track;
    const path = (key) => `sections.${i}.parts.${name}.${key}`;
    const own = (key) => this.ownOf({ i, part: name, name: key });
    const playing = track.groups.Playing.flatMap(settingsIn);
    const shows = [];
    const menu = (label, options, get, set) => {
      const select = el("select", { "aria-label": `${name}: ${label}` }, ...options);
      select.addEventListener("change", () => set(select.value));
      shows.push(() => { select.value = get(); select.classList.toggle("own", select.value !== ""); });
      return select;
    };
    const option = (value, text = value) => el("option", { value, textContent: text.replaceAll("_", " ") });

    const plays = menu("plays", [option("", "as in the song"), option("true", "plays"), option("false", "silent")],
      () => String(own("enabled") ?? ""), (v) => store.set(path("enabled"), v ? v === "true" : undefined));
    const sound = menu("sound", [option("", "usual sound"),
      ...(source.patches.length ? [el("optgroup", { label: "Synths" }, ...source.patches.map((p) => option(`synth:${p}`, p)))] : []),
      ...instrumentOptions(source.kits, (n, text) => option(`instrument:${n}`, text)),
      ...flOptions(source, (n, text) => option(`fl:${n}`, text))],
      () => (own("aux_patch") ? `synth:${own("aux_patch")}` : own("fl_sound") ? `fl:${own("fl_sound")}` : own("instrument") !== undefined ? `instrument:${own("instrument")}`
        : own("aux_patch") === "" ? "instrument:" : ""),
      (v) => {
        const [kind, what] = v.split(":");
        store.setAll({ [path("aux_patch")]: kind === "synth" ? what : undefined,
                       [path("fl_sound")]: kind === "fl" ? what : undefined,
                       [path("instrument")]: kind === "instrument" ? what : undefined });
      });
    const turns = [["gain", track.mix[0]], ["octave", playing.find((s) => s.type === "slider" && s.path === `parts.${name}.octave`)]]
      .filter(([, item]) => item).map(([key, item]) => {
        const box = knobBox({ ...item, path: path(key), still }, setting(path(key)), setting(path(key)).reset);
        shows.push(() => { box.classList.toggle("changed", store.changed(path(key))); box.show(store.rest(item.path)); });
        return box;
      });
    const how = playing.filter((s) => s.path === `parts.${name}.pattern` || s.path === `parts.${name}.style`).map((item) => {
      const key = item.path.split(".").at(-1);
      return menu(key, [option("", `usual ${key}`), ...item.options.map((o) => option(o))],
        () => own(key) ?? "", (v) => store.set(path(key), v || undefined));
    });
    const label = el("b");
    const row = el("div", { className: "part-row" }, label, plays, sound, ...turns, ...how);
    if (track.added) {
      const role = el("select", { "aria-label": `${name}: role`, title: "what this part plays, in all sections" },
        ...Object.keys(catalog.roles).map((r) => option(r, ROLES[r])));
      role.value = track.role;
      role.addEventListener("change", () => this.changeRole(name, role.value));
      const gone = el("button", { textContent: "✕", title: `remove ${partName(name)} from the song` });
      gone.setAttribute("aria-label", gone.title);
      gone.addEventListener("click", () => this.removePart(name));
      row.append(role, gone);
    }
    // off in the song, it plays only where a section says so
    shows.push(() => { plays.options[0].textContent = `as in the song${store.rest(`parts.${name}.enabled`) ? "" : " (off)"}`; });
    row.show = () => {
      label.textContent = partName(name);
      row.style.setProperty("--part", color(name));
      row.classList.toggle("silent", own("enabled") === false);
      shows.forEach((show) => show());
    };
    return row;
  },
};

/* What an added part can play, and what an instrument of a family most likely does. */
const ROLES = { pad: "long chords", chords: "chords", bass: "bass line", arp: "arpeggio", melody: "melody", drums: "drums" };
const ROLE_OF = { "Crate bass": "bass", "Crate keys": "chords", "Crate chops & stabs": "chords", "Crate pads & leads": "pad", Bass: "bass", "Synth pad": "pad", Strings: "pad", "Choir & voice": "pad",
  "Piano & keys": "chords", Guitar: "chords", "Organ & accordion": "chords",
  "FL bass": "bass", "FL keys": "chords", "FL guitar": "chords", "FL pads": "pad", "FL choirs": "pad", "FL strings": "pad", "FL hits": "chords" };
const PHRASE = 4; // bars (composer/clock.py)
/* Where the last of some sections ends. */
const borderAfter = (list) => list.at(-1).start + list.at(-1).length;
const sum = (list, name) => list.reduce((a, s) => a + s[name], 0);

/* An entry with its settings in the order the server has them. */
function tidy(entry) {
  const parts = Object.fromEntries(Object.entries(entry.parts || {}).filter(([, part]) => Object.keys(part).length));
  return Object.fromEntries(Object.entries({ ...entry, parts: Object.keys(parts).length ? parts : undefined })
    .filter(([, v]) => v !== undefined)
    .sort(([a], [b]) => ENTRY_KEYS.indexOf(a) - ENTRY_KEYS.indexOf(b)));
}
const ENTRY_KEYS = ["type", "name", "share", "bars", "written", "level", ...MOODS, "id", "parts"];

/* Entries with what their music goes by written down, so that they keep it when others
 * come or go (schema.section_ids). */
function identified(entries) {
  const seen = {};
  return entries.map((s) => {
    if (s.id) return s;
    seen[s.type] = (seen[s.type] || 0) + 1;
    return { ...s, id: `${s.type}/${seen[s.type]}` };
  });
}
function freshId(entries, type) {
  for (let n = 1; ; n++) if (!entries.some((s) => s.id === `${type}/${n}`)) return `${type}/${n}`;
}
