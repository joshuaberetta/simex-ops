// SimexOS Mail's compose windows (PRODUCT-485): several at once, docked side by side at the bottom
// right as in webmail (each open, minimised or full screen; those that don't fit behind a "+n"
// button; on a phone one open at a time over the page, the minimised ones stacked at the bottom),
// and kept from page to page: going to another page of the same mailbox, the windows open (and a
// reply being written under a conversation) come back on the next page as they were. What they
// hold is kept in this tab (sessionStorage, per login and mailbox: simex-compose:<uid>:<base>),
// their attachments and the pictures in their text not uploaded yet on this device (IndexedDB
// simex-compose-keep, by the compose session's key), and each is saved as a draft before the page
// goes (a keepalive request). A send from a window made again is still once per key
// (views_inbox._already_sent). Signing out clears it all. Loaded after mail.js (window.SimexMail).
(function () {
  "use strict";
  const M = window.SimexMail;
  const tpl = document.getElementById("compose");
  if (!M || !tpl) return;
  const { Composer, CFG, BASE, OFF, snack, csrf } = M;
  const $ = (s, el = document) => el.querySelector(s);
  const UID = String(CFG.uid || 0), PREFIX = "simex-compose:", KEY = `${PREFIX}${UID}:${BASE}`;
  const MAX = 8, MORE = 96, GAP = 12, EDGE = 16, WIDE = 540, NARROW = 280, BAR = 44, PHONE_BARS = 3;
  const phone = () => window.matchMedia("(max-width: 760px)").matches;
  const IN = window.simexInline || null;  // the reply under a conversation (thread page)
  const wins = [];  // oldest first: the first opened sits on the right
  let wiping = false, seq = 0;

  // --- files kept on this device (IndexedDB) -----------------------------------------------------
  const KDB = "simex-compose-keep";
  let kdbp = null;
  function kdb() {
    if (!("indexedDB" in window)) return Promise.reject(new Error("no IndexedDB"));
    if (!kdbp) kdbp = new Promise((resolve, reject) => {
      const r = indexedDB.open(KDB, 1);
      r.onupgradeneeded = () => r.result.createObjectStore("files", { keyPath: "key" });
      r.onsuccess = () => resolve(r.result);
      r.onerror = () => reject(r.error);
    });
    return kdbp;
  }
  async function kx(mode, fn) {
    const d = await kdb();
    return new Promise((resolve, reject) => {
      const t = d.transaction("files", mode), r = fn(t.objectStore("files"));
      t.oncomplete = () => resolve(r && r.result);
      t.onerror = t.onabort = () => reject(t.error);
    });
  }
  const keep = {
    put: (rec) => kx("readwrite", (s) => s.put(rec)).catch(() => null),
    get: (key) => (key ? kx("readonly", (s) => s.get(key)).catch(() => null) : Promise.resolve(null)),
    drop: (key) => (key ? kx("readwrite", (s) => s.delete(key)).catch(() => null) : Promise.resolve(null)),
    // Another login's, and anything left for days (a tab closed with a window open), goes.
    prune: (live) => kx("readwrite", (s) => {
      const r = s.openCursor();
      r.onsuccess = () => {
        const c = r.result;
        if (!c) return;
        const v = c.value;
        if (!live.has(v.key) && (v.uid !== UID || Date.now() - v.at > 3 * 86400000)) c.delete();
        c.continue();
      };
    }).catch(() => null),
  };
  // A composer's files and pictures, written when they change (not at the last moment only).
  function keepFiles(c) {
    const { files, inline } = c.kept();
    const sig = `${c.key}|${files.map((f) => `${f.name}:${f.size}`).join(",")}|${inline.map((i) => i.cid).join(",")}`;
    if (c.keptSig === sig) return;
    c.keptSig = sig;
    if (c.keptKey && c.keptKey !== c.key) keep.drop(c.keptKey);
    c.keptKey = c.key;
    if (!files.length && !inline.length) keep.drop(c.key);
    else keep.put({ key: c.key, uid: UID, files, inline, at: Date.now() });
  }
  const forgetFiles = (c) => { keep.drop(c.keptKey || c.key); c.keptSig = c.keptKey = null; };

  // --- what this tab keeps (sessionStorage) -------------------------------------------------------
  function replyKept() {  // a reply under the conversation: kept once something is written in it
    if (!IN || IN.box.hidden || IN.sent) return null;
    const c = IN.composer;
    if (!c.rte.text() && !c.rte.hasImages() && !c.files.length) return null;
    return { ...c.snapshot(), ...IN.state(), inline: true, thread: IN.thread };
  }
  function store() {
    if (wiping || CFG.readonly) return;
    const list = wins.map((w) => ({ ...w.c.snapshot(), state: w.state, from_reply: w.fromReply || null }));
    const r = replyKept();
    if (r) list.push(r);
    try {
      if (list.length) sessionStorage.setItem(KEY, JSON.stringify({ at: Date.now(), wins: list }));
      else sessionStorage.removeItem(KEY);
    } catch (e) { /* storage full: the server's draft has it */ }
  }
  const later = (c) => {
    clearTimeout(c.keepT);
    c.keepT = setTimeout(() => { store(); keepFiles(c); }, 500);
  };

  // Saved as a draft before the page goes: a request that outlives the page (keepalive allows
  // 64 KB: pictures not uploaded yet wait for the next page, which has them from this device).
  function beacon(c) {
    if (CFG.readonly || c.sending || c.empty() || !(c.dirty || c.saving)) return;
    if (c.rte.pending().length) return;
    try {
      fetch(`${BASE}/draft/`, { method: "POST", body: c.data(false), keepalive: true, credentials: "same-origin",
                                headers: { "X-CSRFToken": csrf(), "X-Requested-With": "fetch" } }).catch(() => null);
    } catch (e) { /* too big for keepalive: kept on this device */ }
  }
  const composers = () => wins.map((w) => w.c).concat(IN && IN.open() ? [IN.composer] : []);
  window.addEventListener("pagehide", () => {
    if (wiping) return;
    store();
    for (const c of composers()) { keepFiles(c); beacon(c); }
  });
  document.addEventListener("visibilitychange", () => { if (document.visibilityState === "hidden") store(); });

  // --- the windows --------------------------------------------------------------------------------
  const title = (w) => { $(".gm-compose-title", w.el).textContent = w.c.form.elements.subject.value || "New Message"; };
  function make() {
    const el = tpl.cloneNode(true);
    el.removeAttribute("id");
    el.hidden = false;
    el.classList.add("gm-docked");
    tpl.parentNode.insertBefore(el, tpl);
    const w = { el, state: "open", at: ++seq };
    w.c = new Composer($("form", el), {
      onClose: () => remove(w),
      onFiles: (c) => later(c),
      onSent: () => remove(w),
      onGone: () => { remove(w); snack("That draft was sent or discarded meanwhile."); },
    });
    $("[data-compose-minimize]", el).onclick = (e) => { e.stopPropagation(); set(w, w.state === "min" ? "open" : "min"); };
    $("[data-compose-expand]", el).onclick = (e) => { e.stopPropagation(); set(w, w.state === "full" ? "open" : "full"); };
    $("[data-compose-close]", el).onclick = (e) => { e.stopPropagation(); close(w); };
    $(".gm-compose-head", el).onclick = () => { if (w.state === "min") set(w, "open"); };
    $("[name=subject]", el).addEventListener("input", () => title(w));
    el.addEventListener("input", () => later(w.c));
    el.addEventListener("focusin", () => { w.at = ++seq; });
    wins.push(w);
    return w;
  }
  function remove(w) {
    const i = wins.indexOf(w);
    if (i < 0) return;
    wins.splice(i, 1);
    w.c.destroy();
    if (w.el.parentNode) w.el.parentNode.removeChild(w.el);
    forgetFiles(w.c);
    store();
    layout();
  }
  async function close(w) {  // Save & close: into Drafts
    w.c.local = false;
    await w.c.save();
    const local = w.c.local, saved = !!w.c.form.elements.draft_id.value;
    remove(w);
    if (local) snack("You're offline: the draft is kept on this device, in your Outbox");
    else if (saved) snack("Draft saved");
  }
  function set(w, state, quiet) {
    w.state = state;
    w.el.classList.toggle("min", state === "min");
    w.el.classList.toggle("full", state === "full");
    if (state !== "min") {
      w.at = ++seq;
      for (const o of wins) {
        if (o === w) continue;
        if ((phone() && o.state !== "min") || (state === "full" && o.state === "full")) { o.state = "min"; o.el.classList.add("min"); o.el.classList.remove("full"); }
      }
      if (state === "open" && !phone()) fit(w);
    }
    layout();
    if (!quiet) store();
  }
  // The row at the bottom right: the reply popped out first, then the windows in the order opened.
  function arrange(reserve = 0) {  // reserve: room for the "n more" button
    const vw = (document.documentElement.clientWidth || window.innerWidth) - reserve;
    const shown = [], over = [];
    let right = EDGE, bars = 0;
    const box = IN && IN.box;
    const popped = box && !box.hidden && box.classList.contains("popped");
    if (popped && !phone()) right += (box.classList.contains("min") ? NARROW : WIDE) + GAP;
    for (const w of wins) {
      if (w.state === "full") { shown.push([w, null]); continue; }
      if (phone()) {
        if (w.state !== "min") shown.push([w, null]);
        else if (bars < PHONE_BARS) shown.push([w, { bottom: bars++ * BAR }]);
        else over.push(w);
        continue;
      }
      const width = w.state === "min" ? NARROW : WIDE;
      if (right + width > vw - 8 && right > EDGE) { over.push(w); continue; }
      shown.push([w, { right }]);
      right += width + GAP;
    }
    return over.length && !reserve && !phone() ? arrange(MORE) : { shown, over, right, bars, popped };
  }
  function fit(w) {  // an open window that doesn't fit: the other open ones are minimised, else it moves to the front
    for (let guard = 0; guard < MAX && arrange().over.includes(w); guard++) {
      const other = wins.filter((o) => o !== w && o.state === "open").sort((a, b) => a.at - b.at)[0];
      if (!other) { wins.splice(wins.indexOf(w), 1); wins.unshift(w); break; }
      other.state = "min"; other.el.classList.add("min");
    }
  }
  let more = null;
  function layout() {
    const { shown, over, right, bars, popped } = arrange();
    for (const [w, at] of shown) {
      w.el.hidden = false;
      w.el.style.right = at && at.right !== undefined ? `${at.right}px` : "";
      w.el.style.bottom = at && at.bottom !== undefined ? `${at.bottom}px` : "";
    }
    for (const w of over) w.el.hidden = true;
    document.body.style.setProperty("--dock-bars", `${bars * BAR}px`);  // a phone: the Compose button above the bars
    if (IN && IN.box) IN.box.style.right = popped && !phone() ? `${EDGE}px` : "";
    if (!over.length) { if (more) more.hidden = true; return; }
    if (!more) {
      more = document.createElement("div");
      more.className = "gm-dock-more";
      more.innerHTML = '<button type="button" class="gm-dock-more-btn" aria-haspopup="true"></button><div class="gm-dock-list" role="menu" hidden></div>';
      $(".gm-dock-more-btn", more).onclick = (e) => { e.stopPropagation(); const l = $(".gm-dock-list", more); l.hidden = !l.hidden; };
      $(".gm-dock-list", more).onclick = (e) => {
        const b = e.target.closest("[data-i]");
        const w = b && wins[+b.dataset.i];
        if (!w) return;
        $(".gm-dock-list", more).hidden = true;
        wins.splice(wins.indexOf(w), 1); wins.unshift(w);
        set(w, "open");
      };
      document.addEventListener("click", (e) => { if (more && !more.contains(e.target)) $(".gm-dock-list", more).hidden = true; });
      document.body.appendChild(more);
    }
    more.hidden = false;
    more.style.right = phone() ? `${EDGE}px` : `${right}px`;
    more.style.bottom = phone() ? `${bars * BAR}px` : "";
    $(".gm-dock-more-btn", more).textContent = `${over.length} more`;
    $(".gm-dock-more-btn", more).title = `${over.length} more message${over.length === 1 ? "" : "s"} being written`;
    $(".gm-dock-list", more).innerHTML = over.map((w) => `<button type="button" role="menuitem" data-i="${wins.indexOf(w)}"></button>`).join("");
    over.forEach((w, i) => { $(".gm-dock-list", more).children[i].textContent = w.c.form.elements.subject.value || "New Message"; });
  }
  window.addEventListener("resize", () => layout());

  // Compose (the button, "c", a draft from Drafts, the Outbox's Open).
  function open(d) {
    d = d || {};
    const same = (d.id || d.key) && wins.find((w) => (d.id && String(w.c.form.elements.draft_id.value) === String(d.id)) || (d.key && w.c.key === d.key));
    if (same) { set(same, "open"); same.c.rte.focus(); return; }
    if (IN && IN.open() && d.key && IN.composer.key === d.key) { IN.box.scrollIntoView({ block: "nearest" }); return; }
    if (wins.length >= MAX) {  // the oldest goes to Drafts
      const old = wins.filter((w) => w.state === "min")[0] || wins[0];
      close(old);
    }
    const w = make();
    w.c.load(d);
    if (d.files) { w.c.files = d.files; w.c.renderFiles(); w.c.dirty = true; }
    if (d.inline && d.inline.length) { w.c.rte.adopt(d.inline); w.c.dirty = true; }  // its pictures, which only the Outbox had
    title(w);
    set(w, "open");
    // The cursor goes where the writing goes on: To when nobody is in it yet (a new message), else
    // the Subject if it is empty, else the text (the address list never opens over a filled To).
    setTimeout(() => {
      const subject = w.c.form.elements.subject;
      if (!(w.c.keys.to || []).length) $('[data-chip-input="to"]', w.el).focus();
      else if (subject && !subject.value.trim() && !subject.readOnly) subject.focus();
      else w.c.rte.focus();
    }, 30);
  }

  window.simexDock = {
    layout,
    // A window being written in (open, not minimised): the list doesn't reload under it.
    busy: () => wins.some((w) => w.state !== "min" && !w.el.hidden),
    escape() {  // Escape: the open window last written in, saved and closed
      const w = wins.filter((o) => o.state !== "min" && !o.el.hidden).sort((a, b) => b.at - a.at)[0];
      if (!w) return false;
      close(w);
      return true;
    },
    forget(ids) {  // drafts discarded from the list: their windows go (nothing saved)
      const set_ = new Set(ids.map(String));
      for (const w of wins.slice()) if (set_.has(String(w.c.form.elements.draft_id.value))) remove(w);
    },
  };
  if (CFG.readonly) return;
  window.simexCompose = open;
  // A link to write to someone (?to=<address-book key>, the leader's Team members): a new message to them.
  (function () {
    const u = new URL(location.href), to = u.searchParams.get("to");
    if (!to) return;
    u.searchParams.delete("to");
    history.replaceState(null, "", u.pathname + u.search + u.hash);
    if ((CFG.book || []).some((e) => e.key === to)) open({ to: [to] });
  })();
  // The Drive's "Send by mail": a new message with that file attached.
  document.querySelectorAll("[data-dr-mail]").forEach((b) => {
    b.onclick = async () => {
      b.disabled = true;
      try { open({ files: [await M.driveFile(b.dataset.drMail, b.dataset.name)] }); }
      catch (err) { M.snack("That file couldn't be fetched from the Drive. Try again."); }
      b.disabled = false;
    };
  });
  document.querySelectorAll("[data-compose]").forEach((b) => { b.onclick = () => open(); });
  if (OFF.on) {  // the Outbox's Open: a draft kept offline, or a message that couldn't be sent
    OFF.open = (item, one, many) => open({
      key: item.key, id: one(item, "draft_id"), subject: one(item, "subject"), body: one(item, "body"), html: one(item, "html"),
      from: one(item, "from"), in_reply_to: one(item, "in_reply_to"), forward_of: one(item, "forward_of"),
      to: one(item, "to").split(",").filter(Boolean), cc: one(item, "cc").split(",").filter(Boolean),
      bcc: one(item, "bcc").split(",").filter(Boolean), files: many("files").map((b) => (b instanceof File ? b : new File([b], "file"))),
      // the pictures in its text not uploaded yet: without them the message would go out with holes
      inline: many("inline").map((b, i) => ({ cid: many("inline_cid")[i], file: b instanceof File ? b : new File([b], "image", { type: b.type || "" }) })).filter((x) => x.cid),
    });
  }
  if (IN) {
    IN.composer.opts.onFiles = (c) => later(c);
    IN.composer.opts.onSent = () => { IN.sent = true; forgetFiles(IN.composer); };
    IN.box.addEventListener("input", () => later(IN.composer));
  }
  // Drafts discarded with the list's tick boxes.
  document.addEventListener("submit", (e) => {
    const f = e.target;
    if (!f.matches || !f.matches("[data-bulk]") || !e.submitter || e.submitter.value !== "discard") return;
    window.simexDock.forget(Array.from(f.querySelectorAll('input[name="threads"]:checked'))
      .map((x) => (x.closest(".gm-row") || {}).dataset).filter((ds) => ds && ds.draft).map((ds) => ds.draft));
  }, true);
  // Signing out: what was being written is saved as drafts, and nothing stays on this device.
  document.addEventListener("submit", (e) => {
    const out = e.target;
    // Held back by another handler (mail_offline.js asking about the Outbox): not yet. mail.js's own
    // (alerts off first, then out.submit(), which fires no event) marks the form done: that is the one.
    if (!out.matches || !out.matches('form[action="/logout/"]') || (e.defaultPrevented && !out.dataset.done) || wiping) return;
    for (const c of composers()) beacon(c);
    wiping = true;
    Object.keys(sessionStorage).filter((k) => k.startsWith(PREFIX)).forEach((k) => sessionStorage.removeItem(k));
    (kdbp || Promise.resolve(null)).then((d) => { if (d) d.close(); indexedDB.deleteDatabase(KDB); }).catch(() => null);
  });

  // --- back on the next page ------------------------------------------------------------------------
  async function restore() {
    let saved = null;
    try { saved = JSON.parse(sessionStorage.getItem(KEY) || "null"); } catch (e) { saved = null; }
    const list = saved && Array.isArray(saved.wins) ? saved.wins : [];
    const kept = await Promise.all(list.map((s) => keep.get(s.key)));
    let front = null;
    list.forEach((s, i) => {
      const k = kept[i] && kept[i].uid === UID ? kept[i] : null;
      const here = s.inline ? s.thread : s.from_reply;
      if (IN && here && here === IN.thread && !IN.open()) {  // a reply, back in its conversation
        IN.restore(s, k);
        if (k) { IN.composer.keptKey = s.key; }
        return;
      }
      if (wins.some((w) => w.c.key === s.key)) return;
      const w = make();
      w.c.restore(s, k);
      if (k) w.c.keptKey = s.key;
      if (s.inline) w.fromReply = s.thread;  // a reply taken along: back under its conversation there
      else w.fromReply = s.from_reply || null;
      title(w);
      const state = s.inline ? "min" : (s.state === "full" || s.state === "open" ? s.state : "min");
      if (state !== "min") front = [w, state];
      set(w, phone() ? "min" : state, true);  // a phone: one open at a time, the last
    });
    if (front && phone()) set(front[0], front[1], true);
    layout();
    store();
    keep.prune(new Set(list.map((s) => s.key)));
  }
  restore();
})();
