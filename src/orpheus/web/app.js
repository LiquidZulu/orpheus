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
  busy: false,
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
  state.pendingTimer = setTimeout(render, 500);
}

async function render() {
  if (!state.video || !state.cue) return;
  const seq = ++state.renderSeq;
  state.busy = true;
  $("#render-btn").disabled = true;
  setStatus("rendering…", "busy");
  const t0 = performance.now();
  try {
    const manifest = await api("/api/render", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        video: state.video, cue: state.cue, overrides: nestedOverrides(),
      }),
    });
    if (seq !== state.renderSeq) return; // superseded by a newer render
    const secs = ((performance.now() - t0) / 1000).toFixed(1);
    setStatus(`done in ${secs}s (${manifest.stem_cache_hits} cached stems)`);
    showManifest(manifest);
    pushHistory(manifest);
    playUrl(manifest.audio_url);
    showWarnings(manifest.warnings);
  } catch (e) {
    if (seq === state.renderSeq) setStatus("error: " + e.message, "err");
  } finally {
    if (seq === state.renderSeq) {
      state.busy = false;
      $("#render-btn").disabled = false;
    }
  }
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

function playUrl(url) {
  const player = $("#player");
  player.src = url;
  player.play().catch(() => {});
}

function pushHistory(m) {
  const diff = Object.entries(state.overrides)
    .map(([k, v]) => `${k.split(".").pop()}=${fmt(v)}`).join(" ") || "doc values";
  state.history.unshift({
    url: m.audio_url, label: `${m.bpm}bpm ${m.key} — ${diff}`, key: m.mix_key,
  });
  state.history = state.history.slice(0, 10);
  const ol = $("#history");
  ol.innerHTML = "";
  state.history.forEach((h, i) => {
    const li = document.createElement("li");
    li.textContent = h.label;
    li.classList.toggle("active", i === 0);
    li.addEventListener("click", () => {
      playUrl(h.url);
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
    if (e.code === "Space" && e.target.tagName !== "INPUT" && e.target.tagName !== "SELECT") {
      e.preventDefault();
      const p = $("#player");
      if (p.src) p.paused ? p.play() : p.pause();
    }
  });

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
