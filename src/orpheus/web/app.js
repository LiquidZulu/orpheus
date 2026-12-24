/* orpheus studio frontend — plain JS, no dependencies */
"use strict";

const $ = (s) => document.querySelector(s);
const state = {
  catalog: null,
  video: null,
  cue: null,
  base: {},        // dot-path -> value from the resolved doc (dial defaults)
  overrides: {},   // dot-path -> value the user changed
  history: [],
  renderSeq: 0,
  pendingTimer: null,
};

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
  for (const [path, value] of Object.entries(state.overrides)) {
    if (MACROS.has(path)) { out[path] = value; continue; }
    const parts = path.split(".");
    let node = out;
    for (let i = 0; i < parts.length - 1; i++) {
      node = node[parts[i]] = node[parts[i]] || {};
    }
    node[parts[parts.length - 1]] = value;
  }
  return out;
}

function setStatus(text, cls = "") {
  const el = $("#status");
  el.textContent = text;
  el.className = cls;
}

async function api(path, opts) {
  const res = await fetch(path, opts);
  const data = await res.json();
  if (!res.ok || data.error) throw new Error(data.error || res.statusText);
  return data;
}

/* ---------------------------------------------------------- controls UI */
function buildControls() {
  const root = $("#controls");
  root.innerHTML = "";
  for (const group of state.catalog.controls) {
    const g = document.createElement("div");
    g.className = "group";
    g.innerHTML = `<h2>${group.group}</h2><div class="rows"></div>`;
    const rows = g.querySelector(".rows");
    for (const item of group.items) rows.appendChild(buildControl(item));
    root.appendChild(g);
  }
  refreshControls();
}

function buildControl(item) {
  const wrap = document.createElement("div");
  wrap.className = "ctl";
  wrap.dataset.path = item.path;
  const label = document.createElement("label");
  label.textContent = item.label;
  label.title = item.path;
  wrap.appendChild(label);

  const commit = (value) => {
    const base = state.base[item.path];
    if (value === base || (typeof value === "number" && Math.abs(value - base) < 1e-9)) {
      delete state.overrides[item.path];
    } else {
      state.overrides[item.path] = value;
    }
    refreshControls();
    scheduleRender();
  };

  if (item.type === "slider") {
    const input = document.createElement("input");
    input.type = "range";
    input.min = item.min; input.max = item.max; input.step = item.step;
    const val = document.createElement("span");
    val.className = "val";
    input.addEventListener("input", () => { val.textContent = fmt(+input.value); });
    input.addEventListener("change", () => commit(+input.value));
    // marker above the track showing the doc's (initial) value
    const track = document.createElement("div");
    track.className = "slider-wrap";
    const mark = document.createElement("div");
    mark.className = "base-mark";
    track.appendChild(mark);
    track.appendChild(input);
    wrap.appendChild(track);
    wrap.appendChild(val);
  } else if (item.type === "toggle") {
    const input = document.createElement("input");
    input.type = "checkbox";
    input.addEventListener("change", () => commit(input.checked));
    wrap.appendChild(input);
    wrap.appendChild(document.createElement("span"));
  } else if (item.type === "seed") {
    const box = document.createElement("div");
    box.className = "seedbox";
    const input = document.createElement("input");
    input.type = "text";
    input.placeholder = "(default)";
    input.addEventListener("change", () => commit(input.value));
    const dice = document.createElement("button");
    dice.textContent = "🎲";
    dice.title = "reroll this cue";
    dice.addEventListener("click", () => {
      input.value = Math.random().toString(36).slice(2, 8);
      commit(input.value);
    });
    box.appendChild(input); box.appendChild(dice);
    wrap.appendChild(box);
    wrap.appendChild(document.createElement("span"));
  } else { // select / instrument / soundfont
    const select = document.createElement("select");
    const options =
      item.type === "instrument" ? state.catalog.instruments :
      item.type === "soundfont" ? state.catalog.soundfonts :
      item.options;
    for (const opt of options) {
      const o = document.createElement("option");
      o.value = o.textContent = opt;
      select.appendChild(o);
    }
    select.addEventListener("change", () => commit(select.value));
    wrap.appendChild(select);
    wrap.appendChild(document.createElement("span"));
  }
  return wrap;
}

function fmt(v) {
  if (typeof v !== "number") return String(v);
  return Math.abs(v) >= 100 ? v.toFixed(0) : (Math.round(v * 100) / 100).toString();
}

function refreshControls() {
  for (const wrap of document.querySelectorAll(".ctl")) {
    const path = wrap.dataset.path;
    const value = path in state.overrides ? state.overrides[path] : state.base[path];
    wrap.classList.toggle("changed", path in state.overrides);
    const input = wrap.querySelector("input[type=range]");
    const check = wrap.querySelector("input[type=checkbox]");
    const text = wrap.querySelector("input[type=text]");
    const select = wrap.querySelector("select");
    const val = wrap.querySelector(".val");
    if (input && value !== undefined) { input.value = value; if (val) val.textContent = fmt(value); }
    const mark = wrap.querySelector(".base-mark");
    if (mark) {
      const base = state.base[path];
      const lo = +input.min, hi = +input.max;
      if (typeof base === "number" && hi > lo) {
        const frac = Math.min(1, Math.max(0, (base - lo) / (hi - lo)));
        // thumb is 14px wide, so its centre travels from 7px to (width - 7px)
        mark.style.left = `calc(7px + (100% - 14px) * ${frac})`;
        mark.title = `doc value: ${fmt(base)}`;
        mark.hidden = false;
      } else {
        mark.hidden = true;
      }
    }
    if (check) check.checked = !!value;
    if (text) text.value = value || "";
    if (select && value !== undefined) select.value = String(value);
  }
  $("#save-btn").disabled = Object.keys(state.overrides).length === 0;
}

/* --------------------------------------------------------- cue handling */
function fillSelect(el, items, selected) {
  el.innerHTML = "";
  for (const it of items) {
    const o = document.createElement("option");
    o.value = o.textContent = it;
    el.appendChild(o);
  }
  if (selected && items.includes(selected)) el.value = selected;
}

async function selectCue(video, cue, { autorender = true } = {}) {
  state.video = video;
  state.cue = cue;
  state.overrides = {};
  const data = await api(`/api/resolve?video=${encodeURIComponent(video)}&cue=${encodeURIComponent(cue)}`);
  state.base = {};
  for (const group of state.catalog.controls) {
    for (const item of group.items) {
      state.base[item.path] = MACROS.has(item.path)
        ? data.cue[item.path]
        : getPath(data.spec, item.path);
    }
  }
  const c = data.cue;
  $("#track-info").textContent =
    `${video} / ${cue} — ${c.genre}, ${c.duration}s` + (c.notes ? ` — ${c.notes}` : "");
  showWarnings(data.warnings);
  refreshControls();
  if (autorender && $("#auto-render").checked) render();
}

function showWarnings(warnings) {
  $("#warnings").textContent = (warnings && warnings.length)
    ? "doc warnings:\n" + warnings.map((w) => "• " + w).join("\n") : "";
}

/* -------------------------------------------------------------- render */
function scheduleRender() {
  if (!$("#auto-render").checked) return;
  clearTimeout(state.pendingTimer);
  state.pendingTimer = setTimeout(render, 100);
}

async function render() {
  if (!state.video || !state.cue) return;
  const seq = ++state.renderSeq;
  setStatus("rendering…", "busy");
  state.renderStart = performance.now();
  // a new cue starts from the top; a tweaked one goes on where it is
  const song = `${state.video}/${state.cue}`;
  const fresh = song !== state.song;
  try {
    const take = await api("/api/render", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        video: state.video, cue: state.cue, overrides: nestedOverrides(),
        playhead: fresh ? 0 : player.position, ...player.ratio,
      }),
    });
    if (seq !== state.renderSeq) return; // superseded by a newer render
    state.song = song;
    if (player.finished) { player.finished = false; player.wantsPlay = true; }
    player.load(take, fresh ? 0 : null);
    showManifest(take);
    pushHistory(take);
    showWarnings(take.warnings);
  } catch (e) {
    if (seq === state.renderSeq) setStatus("error: " + e.message, "err");
  }
}

/* -------------------------------------------------------------- player */
const player = new Player({
  onchange: showPlayer,
  onerror: (message) => setStatus("error: " + message, "err"),
});

function clock(s) {
  return `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`;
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
  link.href = `/api/wav?take=${deck.info.take}`;
  if (deck.done && state.renderStart) {
    const secs = ((performance.now() - state.renderStart) / 1000).toFixed(1);
    state.renderStart = null;
    setStatus(`done in ${secs}s`);
  }
  drawTimeline();
}

function drawTimeline() {
  const deck = player.shown;
  const canvas = $("#timeline canvas");
  const [w, h] = [canvas.clientWidth, canvas.clientHeight];
  const scale = window.devicePixelRatio || 1;
  if (canvas.width !== Math.round(w * scale)) canvas.width = Math.round(w * scale);
  if (canvas.height !== Math.round(h * scale)) canvas.height = Math.round(h * scale);
  const g = canvas.getContext("2d");
  g.setTransform(scale, 0, 0, scale, 0, 0);
  g.fillStyle = COLORS.empty;
  g.fillRect(0, 0, w, h);
  if (!deck) return;
  const x = (seconds) => seconds / deck.duration * w;
  deck.progress.forEach((p, i) => {
    const left = x(i * deck.blockS);
    const width = x(Math.min((i + 1) * deck.blockS, deck.duration)) - left;
    g.fillStyle = p === 1 ? COLORS.ready : COLORS.partial;
    const tall = p * h; // a block fills up as its stems finish
    g.fillRect(left, h - tall, Math.max(1, width - 1), tall);
  });
  const at = x(Math.min(player.position, deck.duration));
  g.fillStyle = COLORS.playhead;
  g.fillRect(Math.min(at, w - 2), 0, 2, h);
  $("#time").textContent = `${clock(player.position)} / ${clock(deck.duration)}`;
  const slider = $("#timeline");
  slider.setAttribute("aria-valuemin", 0);
  slider.setAttribute("aria-valuemax", Math.round(deck.duration));
  slider.setAttribute("aria-valuenow", Math.round(player.position));
  slider.setAttribute("aria-valuetext", clock(player.position));
}

const COLORS = { empty: "#1c2330", partial: "#3b4a5c", ready: "#5fb3a1", playhead: "#e8a33d" };

function setUpPlayer() {
  $("#play-btn").addEventListener("click", () => player.toggle());

  const timeline = $("#timeline");
  const seekTo = (e) => {
    const deck = player.shown;
    if (!deck) return;
    const box = timeline.getBoundingClientRect();
    player.seek((e.clientX - box.left) / box.width * deck.duration);
  };
  timeline.addEventListener("pointerdown", seekTo);
  timeline.addEventListener("keydown", (e) => {
    const step = { ArrowLeft: -5, ArrowRight: 5 }[e.key];
    if (step) { e.preventDefault(); player.seek(player.position + step); }
  });

  const volume = $("#volume");
  volume.value = localStorage.getItem("volume") ?? 1;
  const setVolume = () => {
    player.volume = volume.value ** 2; // even steps to the ear
    localStorage.setItem("volume", volume.value);
  };
  volume.addEventListener("input", setVolume);
  setVolume();

  for (const side of ["back", "forward"]) {
    const input = $(`#ratio-${side}`);
    input.value = localStorage.getItem(`ratio-${side}`) ?? player.ratio[side];
    const set = () => {
      player.ratio[side] = Math.max(0, +input.value || 0);
      localStorage.setItem(`ratio-${side}`, player.ratio[side]);
    };
    input.addEventListener("change", set);
    set();
  }

  const frame = () => { drawTimeline(); requestAnimationFrame(frame); };
  requestAnimationFrame(frame);
}

function showManifest(m) {
  const stems = Object.entries(m.stems)
    .map(([n, s]) => `${n}(${s.notes})`).join(" ");
  $("#meta").textContent =
    `${m.bpm} bpm · ${m.key} · ${m.bars} bars\n` +
    (m.form ? Object.entries(m.form).map(([l, p]) => `${l}: ${p.join(" → ")}`).join("\n") + "\n"
            : `progression: ${m.progression.join(" → ")}\n`) +
    `stems: ${stems}\n` +
    `sections: ${m.sections.map((s) => `${s.name}${s.letter ? "(" + s.letter + ")" : ""}×${s.bars / 4}`).join(" ")}`;
}

function pushHistory(m) {
  const diff = Object.entries(state.overrides)
    .map(([k, v]) => `${k.split(".").pop()}=${fmt(v)}`).join(" ") || "doc values";
  state.history = state.history.filter((h) => h.take.take !== m.take);
  state.history.unshift({
    take: m, song: state.song, label: `${m.bpm}bpm ${m.key} — ${diff}`,
  });
  state.history = state.history.slice(0, 10);
  const ol = $("#history");
  ol.innerHTML = "";
  state.history.forEach((h, i) => {
    const li = document.createElement("li");
    li.textContent = h.label;
    li.classList.toggle("active", i === 0);
    li.addEventListener("click", () => {
      state.renderSeq++; // a render still being planned must not take over
      const same = h.song === state.song;
      state.song = h.song;
      showManifest(h.take);
      player.recall(h.take, same ? null : 0);
      ol.querySelectorAll("li").forEach((x) => x.classList.remove("active"));
      li.classList.add("active");
    });
    ol.appendChild(li);
  });
}

/* ---------------------------------------------------------------- save */
async function save() {
  try {
    const res = await api("/api/save", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        video: state.video, cue: state.cue, overrides: nestedOverrides(),
      }),
    });
    setStatus("saved to " + res.path.split("/").pop());
    await selectCue(state.video, state.cue, { autorender: false });
  } catch (e) {
    setStatus("save failed: " + e.message, "err");
  }
}

/* ---------------------------------------------------------------- boot */
async function boot() {
  try {
    state.catalog = await api("/api/catalog");
  } catch (e) {
    setStatus("failed to load catalog: " + e.message, "err");
    return;
  }
  const videos = Object.keys(state.catalog.videos);
  const vSel = $("#video-select");
  const cSel = $("#cue-select");
  fillSelect(vSel, videos);

  const cuesOf = (v) =>
    (state.catalog.videos[v].cues || []).map((c) => c.id);

  vSel.addEventListener("change", () => {
    fillSelect(cSel, cuesOf(vSel.value));
    selectCue(vSel.value, cSel.value);
  });
  cSel.addEventListener("change", () => selectCue(vSel.value, cSel.value));
  $("#render-btn").addEventListener("click", render);
  $("#save-btn").addEventListener("click", save);
  $("#reset-btn").addEventListener("click", () => {
    state.overrides = {};
    refreshControls();
    scheduleRender();
  });
  document.addEventListener("keydown", (e) => {
    if (e.code === "Space" && e.target.tagName !== "INPUT" && e.target.tagName !== "SELECT" && e.target.tagName !== "BUTTON") {
      e.preventDefault();
      player.toggle();
    }
  });

  setUpPlayer();
  buildControls();
  if (videos.length) {
    fillSelect(cSel, cuesOf(videos[0]));
    if (cSel.value) await selectCue(videos[0], cSel.value, { autorender: false });
    setStatus("ready — hit Render");
  } else {
    setStatus("no video docs found — create one with: orpheus new video my-video", "err");
  }
}

boot();
