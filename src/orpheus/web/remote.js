/* The song as others work on it too: agents (tools.py), and other tabs.
 *
 * The server keeps the unsaved changes (drafts.py). Each finished change here
 * goes there, as only the settings it is about; what others change comes back
 * the same way and is a step to undo like any other. An agent may also ask
 * this page to do something, such as playing a stretch. */
"use strict";

const remote = {
  id: Array.from(crypto.getRandomValues(new Uint32Array(3)), (n) => n.toString(36)).join(""),
  synced: {},   // the unsaved changes as the server last had them
  rev: 0,
  sending: false,

  connect() {
    const events = new EventSource(`/api/session?page=${this.id}`);
    // also after it was gone for a while
    events.onopen = () => { this.focus(); this.catchUp(); };
    events.onmessage = (e) => this.hear(JSON.parse(e.data));
    window.addEventListener("focus", () => this.focus());
    window.addEventListener("pagehide", () => navigator.sendBeacon("/api/page", JSON.stringify({ page: this.id, leave: true })));
    window.addEventListener("pageshow", (e) => { if (e.persisted) this.catchUp(); });
  },

  focus() { if (document.hasFocus()) this.reply({ focus: true }); },
  reply(message) { return api("/api/page", { page: this.id, ...message }).catch(() => {}); },

  /* What changed between two sets of changes. */
  between(before, after) {
    return {
      set: Object.fromEntries(Object.entries(after).filter(([k, v]) => !(k in before) || !same(before[k], v))),
      unset: Object.keys(before).filter((k) => !(k in after)),
    };
  },
  merge(theirs, { set, unset }) {
    return { ...Object.fromEntries(Object.entries(theirs).filter(([k]) => !unset.includes(k))), ...set };
  },
  /* Not there yet. */
  mine() { return this.between(this.synced, edits.now); },

  /* Send what is new here; one at a time, and whatever came since after that. */
  async push() {
    if (this.sending || !edits.song) return;
    const { set, unset } = this.mine();
    if (!Object.keys(set).length && !unset.length) return;
    this.sending = true;
    const [song, { video, cue }] = [edits.song, state];
    let draft = null;
    try {
      draft = await api("/api/draft", { video, cue, set, unset, page: this.id });
    } catch { /* it goes along when the server is back: `catchUp` */ }
    this.sending = false;
    if (draft) {
      // it has these now, also if they were changed back here since
      if (song === edits.song) this.synced = this.merge(this.synced, { set, unset });
      this.take(draft);
    }
    if (draft || song !== edits.song) this.push();
  },

  async catchUp() {
    if (!edits.song) return;
    const { video, cue } = state;
    try {
      this.take(await api(`/api/draft?video=${encodeURIComponent(video)}&cue=${encodeURIComponent(cue)}`));
      this.push();
    } catch { /* not back yet */ }
  },

  hear(event) {
    if (event.do) return this.obey(event);
    if (event.saved) { // to the doc, which is more than a change; `save` sees to its own
      if (event.by !== this.id && event.draft.song === edits.song) this.whenFree(() => this.reread());
      return;
    }
    // what it did itself comes with the answer to `push`, which knows what that was
    if (event.by !== this.id) this.take(event.draft, event.note);
  },

  /* A drag is not to be changed under the hand. */
  whenFree(run) {
    if (dragging) setTimeout(() => this.whenFree(run), 100);
    else run();
  },

  /* The song's changes as the server has them now. */
  take(draft, note = "") {
    if (draft.song !== edits.song || draft.rev <= this.rev) return;
    if (dragging) return this.whenFree(() => this.take(draft, note));
    // gone, server and all: what is here is all there is
    const merged = this.merge(draft.overrides, draft.rev ? this.mine() : this.between({}, edits.now));
    this.synced = draft.overrides;
    this.rev = draft.rev;
    if (edits.equal(merged, edits.now)) return edits.keep();
    edits.last = null;
    automation.point = null;
    store.restore(merged);
    if (note) setStatus(`an agent ${note}`);
  },

  /* Someone else saved the song: the doc is now what this was. */
  async reread() {
    const { solo } = desk;
    await selectCue(state.video, state.cue, { autorender: false, saved: { ...store.base } });
    desk.solo = solo;
    desk.refresh();
    setStatus("saved to the doc, not from this page");
    if ($("#auto-render").checked) render();
  },

  /* ------------------------------------------------ what an agent asks for */
  async obey({ do: what, n, ...how }) {
    try {
      if (!Object.hasOwn(this.can, what)) throw new Error(`the page cannot ${what}`);
      await this.can[what](how);
      await this.reply({ n, result: this.state() });
    } catch (e) {
      await this.reply({ n, error: e.message });
    }
  },

  state() {
    const { loop } = desk;
    return {
      song: edits.song, panel: desk.selected, position: +player.position.toFixed(2), duration: +desk.duration.toFixed(2),
      playing: player.wantsPlay, audible: player.sounding,
      loop: loop && { start: +loop.start.toFixed(2), end: +loop.end.toFixed(2) }, solo: [...desk.solo],
      unsaved: Object.keys(store.overrides).length,
    };
  },

  can: {
    state() {},
    async open({ video, cue, panel }) {
      if (video && songOf(video, cue) !== edits.song) {
        if (!Object.hasOwn(catalog.videos, video) || !cuesOf(video).includes(cue)) catalog = await api("/api/catalog");
        $("#video-select").value = video;
        fillSelect($("#cue-select"), cuesOf(video), cue);
        await selectCue(video, cue);
        // its bars are known once it is on its way
        const until = performance.now() + 5000;
        while (state.song !== edits.song && $("#auto-render").checked && performance.now() < until) await new Promise((r) => setTimeout(r, 30));
        await new Promise((r) => setTimeout(r, 100));
      }
      if (panel == null) return;
      if (panel !== "" && desk.panelFor(panel) !== panel) throw new Error(`there is no panel “${panel}”`);
      desk.select(panel || null);
    },
    async play({ at }) {
      if (at != null) desk.onseek(clamp(at, 0, desk.duration));
      if (!player.wantsPlay) player.toggle();
      // allowed or not, it takes a moment to wake; then the playhead may have to render
      const wait = async (ms, ready) => {
        for (const until = performance.now() + ms; !ready() && performance.now() < until;) await new Promise((r) => setTimeout(r, 30));
        return ready();
      };
      if (await wait(1500, () => player.ctx?.state === "running")) return void await wait(5000, () => player.sounding);
      if (player.wantsPlay) player.toggle();
      throw new Error("the browser makes no sound until the person has clicked somewhere in the page");
    },
    pause() { if (player.wantsPlay) player.toggle(); },
    loop({ start, end }) {
      if (!(end > start)) throw new Error("a loop needs a `start` and a later `end`, in seconds");
      setLoop(desk.stretch(Math.max(0, start), Math.min(end, desk.duration), true));
    },
    unloop() { setLoop(null); },
    async solo({ parts = [] }) {
      const unknown = parts.filter((p) => !desk.lanes.has(p));
      if (unknown.length) throw new Error(`no part called ${unknown.join(", ")}`);
      desk.solo = new Set(parts);
      for (const t of desk.tracks) desk.refreshLane(t);
      desk.onsolo();
    },
    undo() { edits.undo(); },
    redo() { edits.redo(); },
  },
};
