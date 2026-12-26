/* orpheus studio: picking a cue, rendering it, history and saving. Plain JS,
 * no dependencies; loads after the other scripts. */
"use strict";

let catalog = null;
const state = {
  video: null,
  cue: null,
  docSpec: null,   // the cue as the docs have it
  song: null,      // what the player last loaded: "video/cue"
  chunk: 2,
  history: [],
  renderSeq: 0,
  asking: false,   // a render request is out ...
  askAgain: false, // ... and there should be another after it
  pendingTimer: null,
  changedAt: -Infinity, // when a setting last changed, other than in a drag
  dryStems: false, // download stems without the master effects
};

const SETTLE_MS = 60; // changes closer together than this are one
const MACROS = new Set(["energy", "tension", "brightness", "duration", "seed"]);

function getPath(obj, dotted) {
  let node = obj;
  for (const part of dotted.split(".")) {
    if (node == null || typeof node !== "object") return undefined;
    node = node[part];
  }
  return node;
}

function nestedOverrides() {
  const out = {};
  for (const [path, value] of Object.entries(store.overrides)) {
    if (MACROS.has(path)) { out[path] = value; continue; }
    const parts = path.split(".");
    let node = out;
    for (const part of parts.slice(0, -1)) node = node[part] ??= {};
    // looks are merged into the doc's, so what is to go must be said
    const gone = path.endsWith(".look") ? Object.keys(store.base[path] || {}).map((k) => [k, ""]) : [];
    node[parts.at(-1)] = gone.length ? { ...Object.fromEntries(gone), ...value } : value;
  }
  return out;
}

function setStatus(text, cls = "") {
  $("#status").textContent = text;
  $("#status").className = cls;
}

async function api(path, body) {
  const res = await fetch(path, body && {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const data = await res.json();
  if (!res.ok || data.error) throw new Error(data.error || res.statusText);
  return data;
}

/* ------------------------------------------------------------- address
 * /video/cue#panel, so that a refresh, a bookmark or the back button returns
 * to what was being worked on. */
const songOf = (video, cue) => `${video}/${cue}`;

function showAddress() {
  const path = `/${encodeURIComponent(state.video)}/${encodeURIComponent(state.cue)}`;
  const url = path + (desk.selected ? `#${encodeURIComponent(desk.selected)}` : "");
  if (path === location.pathname) history.replaceState(null, "", url);
  else history[location.pathname === "/" ? "replaceState" : "pushState"](null, "", url);
}

/* What the address asks for: { video, cue, panel }; the first song if it is not there. */
function readAddress() {
  const read = (text) => { try { return decodeURIComponent(text); } catch { return ""; } };
  const [, video, cue] = location.pathname.split("/").map(read);
  const known = Object.hasOwn(catalog.videos, video) ? video : Object.keys(catalog.videos)[0];
  const cues = cuesOf(known);
  return { video: known, cue: known === video && cues.includes(cue) ? cue : cues[0],
           panel: read(location.hash.slice(1)) || null };
}

/* Go where the address says. */
async function visit(options) {
  const { video, cue, panel } = readAddress();
  $("#video-select").value = video;
  fillSelect($("#cue-select"), cuesOf(video), cue);
  if (!cue) return;
  if (video !== state.video || cue !== state.cue) await selectCue(video, cue, options);
  desk.select(desk.panelFor(panel));
}

/* --------------------------------------------------------- cue handling */
/* `saved`: what `store.base` was, when this is to look at the doc again. */
async function selectCue(video, cue, { autorender = true, saved = null } = {}) {
  const again = state.video === video && state.cue === cue;
  Object.assign(state, { video, cue });
  showAddress();
  desk.solo = new Set();
  const data = await api(`/api/resolve?video=${encodeURIComponent(video)}&cue=${encodeURIComponent(cue)}`);
  if (state.video !== video || state.cue !== cue) return; // picked another meanwhile
  state.docSpec = data.spec;
  store.base = { automation: data.spec.automation, sections: data.spec.sections, "tempo.bpm": data.spec.tempo.bpm };
  form.own = data.made_of;
  automation.point = null;
  if (!again) {
    automation.written = {};
    automation.errors = {};
  }
  store.overrides = saved ? {} : edits.open(songOf(video, cue), data.draft);
  for (const { path } of [...catalog.controls.flatMap((g) => g.items), ...catalog.toggles].flatMap(settingsIn)) {
    store.base[path] = MACROS.has(path) ? data.cue[path] : getPath(data.spec, path);
  }
  const c = data.cue;
  $("#track-info").textContent =
    `${video} / ${cue} — ${c.genre}, ${c.duration}s` + (c.notes ? ` — ${c.notes}` : "");
  showWarnings(data.warnings);
  desk.show(data.tracks, state.docSpec);
  if (saved) {
    Object.assign(remote, { synced: data.draft.overrides, rev: data.draft.rev });
    edits.rebase(saved, store.base);
  }
  // the doc may have come to agree with a change since
  for (const [path, value] of Object.entries(store.overrides)) {
    if (same(value, store.base[path])) delete store.overrides[path];
  }
  showUnsaved();
  if (autorender && $("#auto-render").checked) render();
}

function showWarnings(warnings) {
  $("#warnings").textContent = warnings?.length
    ? "doc warnings:\n" + warnings.map((w) => "• " + w).join("\n") : "";
}

function showUnsaved() {
  const n = Object.keys(store.overrides).length;
  $("#save-btn").disabled = $("#reset-btn").disabled = !n;
  $("#save-btn").textContent = n ? `Save to doc (${n})` : "Save to doc";
}

store.onchange = (paths = [], live = false, quiet = false) => {
  for (const path of paths) {
    // another synth has other knobs: drop what was set on the old one
    const [, part] = path.match(/^(parts\.\w+)\.aux_patch$/) || [];
    const sound = (store.get(path) || "");
    if (!part || sound === desk.soundOf(part.split(".")[1])) continue;
    for (const p of Object.keys(store.overrides)) {
      if (p.startsWith(`${part}.synth.`)) delete store.overrides[p];
    }
  }
  if (!live) edits.commit(paths, quiet);
  desk.refresh();
  showUnsaved();
  if (quiet) return desk.drawLanes(); // it looks different and sounds the same
  if (!$("#auto-render").checked) return;
  if (live) return renderWhileDragging();
  clearTimeout(state.dragTimer);
  state.dragTimer = null;
  clearTimeout(state.pendingTimer);
  // one change is rendered at once; of many in a row, such as from a key held
  // down, only what they end at is waited for
  const quietFor = performance.now() - state.changedAt;
  state.changedAt = performance.now();
  if (quietFor > SETTLE_MS) return render();
  state.renderSeq++; // what is being planned is out of date already
  state.pendingTimer = setTimeout(render, SETTLE_MS);
};

/* Let a drag be heard as it goes: one render after another, each given the
 * time to take over, rather than one per step that all replace each other. */
function renderWhileDragging() {
  if (state.dragTimer) return; // one is on its way, and takes what is set then
  state.dragTimer = setTimeout(() => {
    state.dragTimer = null;
    if (state.asking || (player.next && player.wantsPlay)) renderWhileDragging();
    else render({ live: true });
  }, 40);
}

/* -------------------------------------------------------------- render */
async function render({ live = false } = {}) {
  if (!state.video || !state.cue) return;
  clearTimeout(state.pendingTimer);
  const seq = ++state.renderSeq;
  // one request at a time, or a quick hand buries the server in them; the next
  // goes out with whatever is set by then
  if (state.asking) { state.askAgain = true; return; }
  state.asking = true;
  setStatus("rendering…", "busy");
  state.renderStart = performance.now();
  // a new cue starts from the top; a tweaked one goes on where it is
  const song = `${state.video}/${state.cue}`;
  const fresh = song !== state.song;
  if (fresh) setLoop(null);
  try {
    const take = await api("/api/render", {
      video: state.video, cue: state.cue, overrides: nestedOverrides(),
      solo: [...desk.solo], chunk: state.chunk,
      playhead: fresh ? 0 : player.position, ...player.aims,
    });
    if (seq !== state.renderSeq) return; // superseded by a newer render
    if (player.finished) { player.finished = false; player.wantsPlay = true; }
    // letting go of a knob asks for what is playing already
    if (take.take !== player.shown?.info.take) player.load(take, fresh ? 0 : null);
    else showPlayer();
    showTake(take, song);
    if (!live) pushHistory(take);
  } catch (e) {
    if (seq === state.renderSeq) setStatus("error: " + e.message, "err");
  } finally {
    state.asking = false;
    if (state.askAgain) { state.askAgain = false; render(); }
  }
}

/* Everything on screen that belongs to a take. */
async function showTake(take, song) {
  state.song = song;
  state.take = take.take;
  showWarnings(take.warnings);
  automation.written = take.curves;
  automation.errors = take.curve_errors;
  automation.span = take.duration + 3; // automation.TAIL_S
  desk.show(take.tracks, state.docSpec);
  const barAt = (bar) => take.bar_times[Math.min(bar, take.bar_times.length - 1)];
  $("#meta").textContent =
    `${take.bpm} bpm · ${take.key} · ${take.bars} bars\n`
    + (take.form ? Object.entries(take.form).map(([l, p]) => `${l}: ${p.join(" → ")}`).join("\n")
                 : `progression: ${take.progression.join(" → ")}`)
    + "\nnotes: " + Object.entries(take.stems).map(([n, s]) => `${n} ${s.notes}`).join(", ");
  form.own = take.made_of;
  const sections = take.sections.map((s) => ({
    index: s.index, entry: s.entry, bar: s.start_bar, bars: s.bars,
    start: barAt(s.start_bar), length: barAt(s.start_bar + s.bars) - barAt(s.start_bar), mult: s.mult,
    name: s.name + (s.letter ? ` ${s.letter}` : ""),
  }));
  try {
    const notes = await api(`/api/notes?take=${take.take}`);
    if (state.take !== take.take) return;
    const { barTimes } = desk;
    const beat = 60 / (desk.bpm || take.bpm);
    desk.setSong({ notes, sections, duration: take.frames / take.sample_rate, bpm: take.bpm, steady: take.steady_bpm, barTimes: take.bar_times });
    const { loop } = desk; // other bars at another tempo
    if (loop?.bars && !same(barTimes, take.bar_times)) setLoop(desk.stretch(...middle(loop, beat), true));
    else desk.showLoop(loop);
    drawTimeline();
  } catch (e) {
    setStatus("error: " + e.message, "err");
  }
}

/* ------------------------------------------------------------- history */
function pushHistory(take) {
  const diff = Object.entries(store.overrides).map(describeChange).filter(Boolean);
  if (desk.solo.size) diff.unshift(`solo ${[...desk.solo].join(" + ")}`);
  state.history = state.history.filter((h) => h.take.take !== take.take);
  state.history.unshift({
    take, song: state.song, video: state.video, cue: state.cue,
    base: { ...store.base }, overrides: { ...store.overrides }, solo: [...desk.solo],
    label: `${state.cue}: ${diff.join(", ") || "as in the doc"}`,
  });
  state.history = state.history.slice(0, 15);
  showHistory(state.history[0]);
}

function describeChange([path, value]) {
  const [, part, rest] = path.match(/^parts\.(\w+)\.(?:synth\.|strip\.)?(\w+)$/)
    || [null, "", path.split(".").pop()];
  if (path === "automation") return value.length ? value.map((l) =>
    `${laneName(l)} ${l.muted ? "muted" : l.kind === "code" ? "by code" : `curve of ${l.points.length}`}`).join(", ") : "no automation";
  if (path.endsWith(".look")) return "";
  if (rest === "role") return value ? `+ ${part}` : `without ${part}`;
  if (part && `parts.${part}.role` in store.overrides && ["instrument", "aux_patch", "fl_sound", "enabled"].includes(rest)) return "";
  if (path === "tempo.bpm") return "";
  if (path === "sections") return value.length
    ? `sections ${value.map((s) => Math.round(100 * s.share / sum(value, "share"))).join("/")}%` : "the form's sections";
  if (path.startsWith("toggles.")) return `${rest.replaceAll("_", " ")} ${value ? "on" : "off"}`;
  if (rest === "grid") return value ? "drums drawn" : "drum style";
  if (rest === "chain") return value.length ? `${part}: ${value.map((e) => effectOf(e).label.toLowerCase() + (e.off ? " off" : "")).join(" → ")}` : `${part} without effects`;
  if (rest === "eq") return `${part || "master"} eq`;
  if (rest === "enabled") return `${part} ${value ? "on" : "off"}`;
  if (rest === "aux_patch" || rest === "fl_sound") return value ? `${part} ${value.replaceAll("_", " ")}` : "";
  if (rest === "instrument") return `${part} ${value.replaceAll("_", " ")}`;
  return `${part} ${rest.replaceAll("_", " ")} ${fmt(value)}`.trim();
}

function showHistory(active) {
  $("#history").replaceChildren(...state.history.map((h) => {
    const button = el("button", { textContent: h.label });
    if (h === active) button.setAttribute("aria-current", "true");
    button.addEventListener("click", () => recall(h));
    return el("li", {}, button);
  }));
}

/* Back to an earlier take: its sound, and the dials that made it. */
async function recall(h) {
  clearTimeout(state.pendingTimer);
  state.renderSeq++; // a render still being planned must not take over
  if (h.video !== state.video || h.cue !== state.cue) {
    $("#video-select").value = h.video;
    fillSelect($("#cue-select"), cuesOf(h.video), h.cue);
    await selectCue(h.video, h.cue, { autorender: false });
  }
  const samePlace = h.song === state.song;
  if (!samePlace) setLoop(null);
  // relative to the doc as it is now: it may have been saved since
  const values = { ...h.base, ...h.overrides };
  store.overrides = Object.fromEntries(Object.entries(values).filter(([path, v]) =>
    (path in h.overrides || path in store.base) && !same(v, store.base[path])));
  desk.solo = new Set(h.solo);
  edits.commit();
  showUnsaved();
  showTake(h.take, h.song);
  showHistory(h);
  player.recall(h.take, samePlace ? null : 0);
}

/* -------------------------------------------------------------- player */
const player = new Player({
  onchange: showPlayer,
  onerror: (message) => setStatus("error: " + message, "err"),
});

function clock(s, digits = 0) {
  const f = 10 ** digits;
  const whole = Math.floor(s * f + 1e-6) / f;
  return `${Math.floor(whole / 60)}:${(whole % 60).toFixed(digits).padStart(digits ? 3 + digits : 2, "0")}`;
}

/* Everything that changes when a take progresses or the transport does. */
function showPlayer() {
  const deck = player.shown;
  $("#play-btn").textContent = player.wantsPlay ? "⏸" : "▶";
  $("#play-btn").setAttribute("aria-label", player.wantsPlay ? "Pause" : "Play");
  if (!deck) return;
  const ready = deck.progress.filter((p) => p === 1).length;
  $("#rendered").textContent = deck.done ? "rendered"
    : `${Math.floor(100 * ready / deck.count)}% rendered`
      + (player.waiting ? " — waiting for the playhead" : "");
  const link = $("#download");
  link.hidden = !deck.done;
  link.textContent = deck.info.solo.length ? "download this part" : "download WAV";
  link.href = `/api/wav?take=${deck.info.take}`;
  $("#stems-btn").hidden = !deck.done || !deck.info.parts.length;
  if (deck.done && state.renderStart) {
    setStatus(`done in ${((performance.now() - state.renderStart) / 1000).toFixed(1)}s`);
    state.renderStart = null;
  }
  drawTimeline();
}

/* The parts of the song in files of their own (exports.py). They always come from
 * the whole song, also while one part is soloed. */
function stemsMenu() {
  const { take, parts } = player.shown.info;
  const { left, bottom } = $("#stems-btn").getBoundingClientRect();
  const kind = (label, dry) => ({
    label, checked: state.dryStems === dry,
    run: () => { state.dryStems = dry; stemsMenu(); },
  });
  openMenu(left, bottom + 4, "stems, as 32-bit WAV", [
    kind("as in the song", false),
    kind("without the master effects", true),
    { label: "download all (zip)", run: () => downloadStems(take, null) },
    ...parts.map((name) => ({ label: `download ${name}`, run: () => downloadStems(take, [name]) })),
  ]);
}

async function downloadStems(take, parts) {
  const button = $("#stems-btn");
  button.disabled = true;
  button.textContent = "making stems…";
  try {
    const { file } = await api("/api/stems", { take, parts, dry: state.dryStems });
    el("a", { href: `/api/stems?file=${file}`, download: "" }).click();
  } catch (e) {
    setStatus("error: " + e.message, "err");
  } finally {
    button.disabled = false;
    button.textContent = "stems…";
  }
}

const TIMELINE = { empty: "#1c2330", partial: "#3b4a5c", ready: "#3f7f73" };

function drawTimeline() {
  const { g, w, h } = sized($("#timeline canvas"));
  g.fillStyle = TIMELINE.empty;
  g.fillRect(0, 0, w, h);
  const deck = player.shown;
  if (!deck) return;
  const x = (seconds) => seconds / deck.duration * w;
  const gap = w / deck.count > 4 ? 1 : 0;
  deck.progress.forEach((p, i) => {
    const left = x(i * deck.blockS);
    const right = x(Math.min((i + 1) * deck.blockS, deck.duration));
    g.fillStyle = p === 1 ? TIMELINE.ready : TIMELINE.partial;
    const tall = p * h; // a chunk fills up as its stems finish
    g.fillRect(left, h - tall, right - left - gap, tall);
  });
}

/* The moving parts, every frame. */
function followPlayhead() {
  const deck = player.shown;
  const line = $("#playhead");
  line.hidden = !deck;
  if (deck) {
    const at = Math.min(player.position, deck.duration);
    const lane = $("#timeline");
    line.style.left = `${lane.offsetLeft + at / deck.duration * lane.clientWidth}px`;
    $("#time").textContent = `${clock(at)} / ${clock(deck.duration)}`;
    lane.setAttribute("aria-valuemax", Math.round(deck.duration));
    lane.setAttribute("aria-valuenow", Math.round(at));
    lane.setAttribute("aria-valuetext", clock(at));
    automation.follow(at);
    drawPictures();
    pattern.follow(player.sounding ? at : null);
  }
  requestAnimationFrame(followPlayhead);
}

/* Loop a stretch ({ start, end, bars }), or nothing. */
function setLoop(loop) {
  if (!loop && !desk.loop) return;
  desk.loop = loop;
  player.setLoop(loop && { start: loop.start, end: loop.end });
  desk.showLoop(loop);
  const button = $("#unloop");
  button.hidden = !loop;
  if (!loop) return;
  const [first, last] = [Math.round(desk.beatAt(loop.start) / 4) + 1, Math.round(desk.beatAt(loop.end) / 4)];
  button.textContent = "looping " + (!loop.bars ? `${clock(loop.start)}–${clock(loop.end)}`
    : first >= last ? `bar ${first}` : `bars ${first}–${last}`) + "  ✕";
}

/* A stretch drawn in by a little on both sides, so it touches no more bars
 * than it means to. */
const middle = ({ start, end }, by) => [start + by, end - by];

/* A number the browser remembers. */
function remembered(selector, key, fallback, apply) {
  const input = $(selector);
  const set = () => {
    const v = Math.min(+input.max || Infinity, Math.max(+input.min, +input.value || 0));
    input.value = v;
    localStorage.setItem(key, v);
    apply(v);
  };
  input.value = localStorage.getItem(key) ?? fallback;
  set();
  input.addEventListener(input.type === "range" ? "input" : "change", set);
}

function setUpPlayer() {
  $("#play-btn").addEventListener("click", () => player.toggle());
  desk.onseek = (seconds) => {
    const { loop } = desk;
    if (loop && (seconds < loop.start || seconds >= loop.end)) setLoop(null);
    player.seek(seconds);
  };
  desk.onloop = setLoop;
  $("#unloop").addEventListener("click", () => setLoop(null));
  desk.onsolo = () => render();
  $("#stems-btn").addEventListener("click", stemsMenu);
  const timeline = $("#timeline");
  desk.makeScrubber(timeline);
  timeline.addEventListener("keydown", (e) => {
    const step = { ArrowLeft: -5, ArrowRight: 5 }[e.key];
    if (step) { e.preventDefault(); player.seek(player.position + step); }
  });
  remembered("#volume", "volume", 1, (v) => { player.volume = v ** 2; }); // even steps to the ear
  remembered("#ratio-back", "ratio-back", 1, (v) => { player.ratio.back = v; });
  remembered("#ratio-forward", "ratio-forward", 2, (v) => { player.ratio.forward = v; });
  const { min, max } = catalog.chunk;
  Object.assign($("#chunk"), { min, max });
  remembered("#chunk", "chunk", catalog.chunk.default, (v) => {
    if (v === state.chunk) return;
    state.chunk = v;
    if (state.song) render();
  });
  new ResizeObserver(() => { desk.drawLanes(); drawTimeline(); desk.showLoop(desk.loop); }).observe($("#arrangement"));
  requestAnimationFrame(followPlayhead);
}

/* ---------------------------------------------------------------- save */
async function save() {
  try {
    const res = await api("/api/save", {
      video: state.video, cue: state.cue, overrides: nestedOverrides(), page: remote.id,
    });
    const { solo } = desk;
    await selectCue(state.video, state.cue, { autorender: false, saved: { ...store.base } });
    desk.solo = solo;
    desk.refresh();
    setStatus("saved to " + res.path.split("/").pop());
  } catch (e) {
    setStatus("save failed: " + e.message, "err");
  }
}

/* ---------------------------------------------------------------- boot */
function fillSelect(select, items, selected) {
  select.replaceChildren(...items.map((it) => el("option", { value: it, textContent: it })));
  if (selected && items.includes(selected)) select.value = selected;
}

const cuesOf = (video) => (catalog.videos[video].cues || []).map((c) => c.id);

async function boot() {
  try {
    catalog = await api("/api/catalog");
  } catch (e) {
    setStatus("failed to load catalog: " + e.message, "err");
    return;
  }
  const fail = (e) => setStatus("error: " + e.message, "err");
  const videos = Object.keys(catalog.videos);
  const vSel = $("#video-select");
  const cSel = $("#cue-select");
  fillSelect(vSel, videos);
  vSel.addEventListener("change", () => {
    fillSelect(cSel, cuesOf(vSel.value));
    selectCue(vSel.value, cSel.value).catch(fail);
  });
  cSel.addEventListener("change", () => selectCue(vSel.value, cSel.value).catch(fail));
  window.addEventListener("popstate", () => visit().catch(fail));
  desk.onselect = showAddress;
  $("#undo-btn").addEventListener("click", () => edits.undo());
  $("#redo-btn").addEventListener("click", () => edits.redo());
  $("#render-btn").addEventListener("click", () => render());
  $("#save-btn").addEventListener("click", save);
  $("#reset-btn").addEventListener("click", () => {
    store.overrides = {};
    desk.show(desk.tracks, state.docSpec);
    store.onchange();
  });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !dragging) setLoop(null); });
  // Space plays and pauses wherever the focus is, before a menu or button can
  // take it for itself. (They still have Enter.) Only text may contain one.
  const isSpace = (e) => e.code === "Space" && !e.ctrlKey && !e.altKey && !e.metaKey
    && !e.target.closest?.(".seedbox input, input.name, textarea");
  for (const type of ["keydown", "keyup"]) { // buttons act on the way up
    document.addEventListener(type, (e) => {
      if (!isSpace(e)) return;
      e.preventDefault();
      e.stopPropagation();
      if (type === "keydown" && !e.repeat) player.toggle();
    }, true);
  }

  automation.learn(catalog.controls.flatMap((g) => g.items));
  $("#controls").append(...catalog.controls.map((g) => controlGroup(g.group, g.items)));
  $("#toggles").append(...catalog.toggles.map((item) => explained(buildControl(item), item)));
  form.setUp();
  const { items } = catalog.controls[0];
  const long = items.find((item) => item.path === "duration");
  const box = numberBox(long, setting("duration"));
  $("#snap").before(register(el("span", {}, box, " s"), "duration", ["duration"], box.show));
  setUpPlayer();
  if (!videos.length) {
    setStatus("no video docs found — create one with: orpheus new video my-video", "err");
    return;
  }
  // ready to go on, but quiet: browsers want a click or key before any sound
  player.wantsPlay = false;
  await visit().catch(fail);
  remote.connect();
}

boot();
