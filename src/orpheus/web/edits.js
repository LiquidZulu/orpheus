/* Undo, and unsaved changes that outlive the page. Both are kept per song in the
 * browser, so a refresh, or a look at another song, loses nothing. The changes are
 * also on the server, where others may add to them (remote.js).
 *
 * A step is the whole of `store.overrides` before or after a change, with the
 * panel that was open, so that undoing shows what it undoes. */
"use strict";

const UNDO_STEPS = 100;
const EDITS_KEY = "edits/"; // then "video/cue"
const ONE_CHANGE_MS = 700;  // arrow keys and colour pickers come in bursts

const edits = {
  song: null,
  past: [],     // { overrides, at }, the last one is what undo goes back to
  future: [],
  now: {},

  /* Another song: its unsaved changes, for `store.overrides`. `draft` is what
   * the server has of them. */
  open(song, draft) {
    this.write();
    let kept = {};
    try { kept = JSON.parse(localStorage.getItem(EDITS_KEY + song)) || {}; } catch { /* start over */ }
    Object.assign(this, { song, past: kept.past || [], future: kept.future || [], now: kept.now || {}, last: null });
    Object.assign(remote, { synced: draft.rev ? kept.synced || {} : {}, rev: draft.rev });
    const merged = remote.merge(draft.overrides, remote.mine()); // both may have changed since
    remote.synced = draft.overrides;
    if (!this.equal(merged, this.now)) {
      this.past.push({ overrides: this.now, at: null });
      this.future = [];
      this.now = merged;
    }
    this.keep();
    return { ...this.now };
  },

  /* A change is done (a drag: let go of). */
  commit(paths = [], quiet = false) {
    if (!this.song || this.equal(this.now, store.overrides)) return;
    const what = paths.join();
    const goesOn = this.last?.what === what && performance.now() - this.last.when < ONE_CHANGE_MS
      && (quiet || (paths.length === 1 && typeof store.rest(what) === "number"));
    if (!goesOn) this.past.push({ overrides: this.now, at: desk.selected });
    this.past.splice(0, this.past.length - UNDO_STEPS);
    this.future = [];
    this.now = store.snapshot();
    this.last = { what, when: performance.now() };
    this.keep();
  },

  undo() { this.step(this.past, this.future, "undo"); },
  redo() { this.step(this.future, this.past, "redo"); },

  step(from, to, name) {
    if (dragging) return;
    const step = from.pop();
    if (!step) return setStatus(`nothing to ${name}`);
    to.push({ overrides: this.now, at: step.at });
    this.now = step.overrides;
    this.last = null;
    automation.point = null;
    store.restore({ ...step.overrides });
    desk.select(desk.panelFor(step.at));
    this.keep();
  },

  /* The doc was saved: what was in its place `was`, is now `is`. Every step
   * still means the same sound, so it says so relative to the new doc. */
  rebase(was, is) {
    const again = (overrides) => {
      const values = { ...overrides };
      for (const path of new Set([...Object.keys(was), ...Object.keys(is)])) {
        const value = path in overrides ? overrides[path] : was[path];
        if (value === undefined || !(path in is)) continue;
        // a synth's knobs mean nothing to a step that had another synth
        const [, part] = path.match(/^(parts\.\w+)\.synth\./) || [];
        const sound = part && `${part}.aux_patch`;
        if (part && !(path in overrides) && !same(overrides[sound] ?? was[sound], is[sound])) continue;
        if (same(value, is[path])) delete values[path];
        else values[path] = value;
      }
      return values;
    };
    for (const step of [...this.past, ...this.future]) step.overrides = again(step.overrides);
    this.now = store.snapshot();
    this.last = null;
    this.write();
  },

  equal(a, b) {
    const keys = Object.keys(a);
    return keys.length === Object.keys(b).length && keys.every((k) => k in b && same(a[k], b[k]));
  },

  /* Soon, for a burst of changes; `write` is right now. */
  keep() {
    this.showButtons();
    remote.push();
    clearTimeout(this.timer);
    this.timer = setTimeout(() => this.write(), 300);
  },

  write() {
    clearTimeout(this.timer);
    this.timer = null;
    if (!this.song) return;
    const key = EDITS_KEY + this.song;
    if (!this.past.length && !this.future.length && !Object.keys(this.now).length) return localStorage.removeItem(key);
    for (let steps = UNDO_STEPS; ; steps = Math.floor(steps / 2)) {
      const { now, past, future } = this;
      try {
        return localStorage.setItem(key, JSON.stringify({
          now, synced: remote.synced, past: past.slice(past.length - Math.min(steps, past.length)),
          future: future.slice(future.length - Math.min(steps, future.length)) }));
      } catch { // the browser gives a site about 5 MB: fewer steps, then
        if (!steps) return setStatus("no room in the browser to keep your unsaved changes: save them to the doc", "err");
      }
    }
  },

  showButtons() {
    $("#undo-btn").disabled = !this.past.length;
    $("#redo-btn").disabled = !this.future.length;
  },
};

window.addEventListener("pagehide", () => edits.write());

document.addEventListener("keydown", (e) => {
  if (!(e.ctrlKey || e.metaKey) || e.altKey) return;
  const key = e.key.toLowerCase();
  if (key !== "z" && key !== "y") return;
  // where text is being typed, it is the text that is undone
  if (e.target.matches?.("textarea, input[type=text], input[type=number]")) return;
  e.preventDefault();
  if (key === "y" || e.shiftKey) edits.redo();
  else edits.undo();
});
