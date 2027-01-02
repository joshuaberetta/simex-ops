// SimexOS Mail: compose window, recipient chips, drafts, list/thread actions, shortcuts, polling.
(function () {
  "use strict";
  const CFG = JSON.parse(document.getElementById("simex-config").textContent);
  const BASE = CFG.base;
  const $ = (s, el = document) => el.querySelector(s);
  const $$ = (s, el = document) => Array.from(el.querySelectorAll(s));
  // The cookie first: signing in again (in another tab) rotates the token and the page's copy goes stale.
  const csrf = () => (document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/) || [])[1] || ($('[name="csrfmiddlewaretoken"]') || {}).value || "";
  // A fetch that ended on the sign-in page (the session ended with the page open).
  const signedOut = (r) => r && (r.redirected && /\/login\/|\/demo\/roles\//.test(r.url) || r.status === 401);
  const signInAgain = () => snack("You are signed out. Sign in again (in a new tab), then come back: what you wrote is still here.",
    { label: "Sign in", run: () => window.open("/login/", "_blank") }, true);
  const BOOK = CFG.book || [];
  const byKey = Object.fromEntries(BOOK.map((b) => [b.key, b]));
  const COLOURS = ["#1a73e8", "#d93025", "#188038", "#e37400", "#9334e6", "#007b83", "#c5221f", "#5f6368", "#b06000", "#1967d2", "#a142f4", "#12b5cb"];
  const colour = (s) => { let h = 0; for (const c of s || "?") h = (h * 31 + c.charCodeAt(0)) >>> 0; return COLOURS[h % COLOURS.length]; };
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  const OFF = window.SimexOffline || { on: false };
  function post(url, data, signal) {
    const body = data instanceof FormData ? data : new URLSearchParams(data);
    const sent = fetch(url, { method: "POST", body, signal, headers: { "X-CSRFToken": csrf(), "X-Requested-With": "fetch" }, credentials: "same-origin" });
    if (!OFF.on || !OFF.queueable(url)) return sent;
    // Offline: a change to the mailbox (star, archive, read, labels...) waits in the Outbox
    // (mail_offline.js) and is made when the connection is back; the page goes on as if done.
    return sent.catch(async () => {
      await OFF.queuePost(url, data instanceof FormData ? data : new URLSearchParams(data));
      sessionStorage.setItem("simex-snack", "You're offline: done on this device, and in your mailbox once you're back online.");
      return new Response(JSON.stringify({ ok: true, queued: true }), { status: 200, headers: { "Content-Type": "application/json" } });
    });
  }

  // A send with files (PRODUCT-486): XHR, for its upload progress, as a fetch-like answer; tried
  // again twice when the connection drops (the server sends each draft key once: views_inbox._already_sent).
  function postProgress(url, data, onProgress) {
    const once = () => new Promise((resolve, reject) => {
      const x = new XMLHttpRequest();
      x.open("POST", url);
      x.withCredentials = true;
      x.setRequestHeader("X-CSRFToken", csrf());
      x.setRequestHeader("X-Requested-With", "fetch");
      x.upload.onprogress = (e) => { if (e.lengthComputable && onProgress) onProgress(e.loaded / e.total); };
      x.onload = () => {
        const text = x.responseText;
        const abs = new URL(url, location.href).href;
        resolve({ ok: x.status >= 200 && x.status < 300, status: x.status, url: x.responseURL,
                  redirected: !!x.responseURL && x.responseURL !== abs, json: async () => JSON.parse(text) });
      };
      x.onerror = () => reject(new TypeError("network"));
      x.ontimeout = () => reject(new TypeError("timeout"));
      x.send(data);
    });
    return (async () => {
      for (let i = 0; ; i++) {
        try { return await once(); } catch (e) {
          if (i >= 2 || !navigator.onLine) throw e;
          await new Promise((r) => setTimeout(r, i ? 6000 : 2000));
        }
      }
    })();
  }

  // A compose session's key (see Composer.save).
  function newKey() {
    if (window.crypto && crypto.randomUUID) return crypto.randomUUID();
    return Array.from({ length: 4 }, () => Math.random().toString(36).slice(2, 10)).join("-");
  }

  function snack(text, action, loud) {
    const el = $("#snackbar");
    el.innerHTML = esc(text) + (action ? ` <button type="button">${esc(action.label)}</button>` : "") +
      (loud ? ' <button type="button" data-close aria-label="Dismiss">✕</button>' : "");
    el.classList.toggle("loud", !!loud);
    el.hidden = false;
    if (action) $("button", el).onclick = action.run;
    if (loud) $("[data-close]", el).onclick = () => { el.hidden = true; };
    clearTimeout(snack.t);
    snack.t = setTimeout(() => { el.hidden = true; }, loud ? 30000 : 6000);
  }
  OFF.snack = snack;


  // --- sidebar, account card, menus --------------------------------------------------------------
  const side = $("[data-toggle-side]");
  if (side) side.onclick = () => {
    if (window.matchMedia("(max-width: 760px)").matches) document.body.classList.toggle("side-open");
    else document.body.classList.toggle("side-collapsed");
  };
  document.addEventListener("click", (e) => {
    const acc = e.target.closest("[data-account]");
    const card = $(".gm-account-card");
    if (card) { if (acc) card.hidden = !card.hidden; else if (!e.target.closest(".gm-account-card")) card.hidden = true; }
    const menuBtn = e.target.closest("[data-menu]");
    $$(".gm-menu").forEach((m) => {
      if (m.contains(e.target) && e.target.closest("input, label, .gm-lmenu-title")) return;  // typing / ticking in a label menu
      if (!menuBtn || m.previousElementSibling !== menuBtn) m.hidden = true;
    });
    if (menuBtn) menuBtn.nextElementSibling.hidden = !menuBtn.nextElementSibling.hidden;
    $$("[data-fmore][open]").forEach((d) => { if (!d.contains(e.target)) d.open = false; });  // a list's More filters panel
    const det = e.target.closest("[data-details]");
    if (!e.target.closest(".gm-details")) $$(".gm-details").forEach((d) => { if (!det || d.previousElementSibling !== det) d.hidden = true; });
    if (det) { e.stopPropagation(); det.nextElementSibling.hidden = !det.nextElementSibling.hidden; }
    if (document.body.classList.contains("side-open") && !e.target.closest(".gm-side, [data-toggle-side]")) document.body.classList.remove("side-open");
  });

  // --- composer (floating window and inline reply share it) ---------------------------------------
  class Composer {
    constructor(form, opts = {}) {
      this.form = form;
      this.opts = opts;
      this.keys = { to: [], cc: [], bcc: [] };
      this.files = [];
      this.dirty = false;
      this.saving = null;
      for (const field of ["to", "cc", "bcc"]) this.bindChips(field);
      $$("[data-show]", form).forEach((b) => b.onclick = () => { $(`[data-field="${b.dataset.show}"]`, form).hidden = false; b.hidden = true; $(`[data-chip-input="${b.dataset.show}"]`, form).focus(); });
      $("[data-files]", form).onchange = (e) => { this.files.push(...e.target.files); e.target.value = ""; this.renderFiles(); };
      const dp = $("[data-drive-pick]", form);
      if (dp) { dp.hidden = !CFG.drive; dp.onclick = () => drivePick(this, dp); }
      // The message itself: formatting and pictures in the text (rte.js).
      const bar = $("[data-rte-bar]", form);
      this.rte = new window.SimexEditor($("[data-rte]", form), bar, { files: (fs) => { this.files.push(...fs); this.renderFiles(); this.touch(); } });
      $("[data-rte-image-pick]", form).onchange = (e) => { this.rte.pick(Array.from(e.target.files)); e.target.value = ""; };
      const fmt = $("[data-rte-toggle]", form);
      const showBar = (on) => { bar.hidden = !on; fmt.setAttribute("aria-pressed", on ? "true" : "false"); fmt.classList.toggle("on", on); };
      showBar(localStorage.getItem("simex-rte-bar") !== "0");
      fmt.onclick = () => { const on = bar.hidden; showBar(on); localStorage.setItem("simex-rte-bar", on ? "1" : "0"); };
      form.addEventListener("input", (e) => { if (!e.target.matches("[data-chip-input]")) this.touch(); });
      form.addEventListener("submit", (e) => { e.preventDefault(); this.send(); });
      // Enter in a one-line field (subject, an address being typed) doesn't send the message.
      form.addEventListener("keydown", (e) => {
        if (e.key === "Enter" && !(e.metaKey || e.ctrlKey) && e.target.matches("input:not([type=submit]):not([type=button])")) e.preventDefault();
      });
      $("[data-discard]", form).onclick = () => this.discard();
      if (form.elements.from) { form.elements.from.addEventListener("change", () => { this.paintFrom(); this.putSig(); }); this.paintFrom(); }
      this.key = newKey();
      this.timer = setInterval(() => this.autosave(), 4000);
    }
    // The autosave: every 4 s while something changed; after saves that didn't get through (a
    // slow or lost connection), less and less often, up to a minute, instead of sending it all again at once.
    autosave() {
      if (!this.dirty || this.saving) return;
      if (this.fails && Date.now() - (this.failedAt || 0) < Math.min(60000, 4000 * 2 ** this.fails)) return;
      this.save();
    }
    touch() { this.dirty = true; $("[data-draft-state]", this.form).textContent = ""; }
    bindChips(field) {
      const input = $(`[data-chip-input="${field}"]`, this.form);
      const box = $(`[data-field="${field}"] .gm-suggest`, this.form);
      let idx = 0, items = [];
      const show = () => {
        const q = input.value.trim().toLowerCase();
        items = BOOK.filter((b) => !this.keys[field].includes(b.key) && (!q || b.name.toLowerCase().includes(q) || b.addr.toLowerCase().includes(q))).slice(0, 60);  // the list scrolls
        if (!items.length || document.activeElement !== input) { box.hidden = true; return; }
        idx = Math.min(idx, items.length - 1);
        box.innerHTML = items.map((b, i) => `<div data-i="${i}" class="${i === idx ? "on" : ""}"><span class="gm-avatar" style="background:${colour(b.name)}">${esc((b.name || "?")[0].toUpperCase())}</span><span>${esc(b.name)}<small>${b.org ? esc(b.org) + " · " : ""}${esc(b.addr)}${b.kind === "team" ? " · team" : b.kind === "group" ? "" : b.kind === "member" ? " · team member" : b.kind === "tl" ? " · team leader" : ""}</small></span></div>`).join("");
        box.hidden = false;
      };
      input.addEventListener("input", () => { idx = 0; input.classList.remove("bad"); input.title = ""; show(); });
      input.addEventListener("focus", show);
      input.addEventListener("blur", () => setTimeout(() => { box.hidden = true; this.commitTyped(field, input); }, 150));
      input.addEventListener("keydown", (e) => {
        if (e.key === "ArrowDown") { idx = Math.min(idx + 1, items.length - 1); show(); e.preventDefault(); }
        else if (e.key === "ArrowUp") { idx = Math.max(idx - 1, 0); show(); e.preventDefault(); }
        else if ((e.key === "Enter" || e.key === "Tab" || e.key === ",") && !box.hidden && items[idx]) { e.preventDefault(); this.add(field, items[idx].key); input.value = ""; show(); }
        else if ((e.key === "Enter" || e.key === "," || e.key === ";" || (e.key === "Tab" && input.value.trim())) && input.value.trim()) { e.preventDefault(); this.commitTyped(field, input); }
        else if (e.key === "Backspace" && !input.value && this.keys[field].length) { this.remove(field, this.keys[field].at(-1)); }
      });
      box.addEventListener("mousedown", (e) => { const d = e.target.closest("[data-i]"); if (d) { e.preventDefault(); this.add(field, items[+d.dataset.i].key); input.value = ""; show(); } });
      $(`[data-chips="${field}"]`, this.form).addEventListener("click", () => input.focus());
    }
    // An address typed in full: from the address book, else anyone the mailbox may write to who
    // has exactly that address (the server says; then they're in the book from now on).
    async commitTyped(field, input) {
      const v = input.value.trim().replace(/[,;]+$/, "").replace(/^.*<([^>]+)>$/, "$1").trim().toLowerCase();
      if (!v) return;
      const hit = BOOK.find((b) => b.addr.toLowerCase() === v || b.name.toLowerCase() === v);
      if (hit) { this.add(field, hit.key); input.value = ""; return; }
      try {
        const r = await fetch(`${BASE}/lookup/?q=${encodeURIComponent(v)}`, { credentials: "same-origin", headers: { "X-Requested-With": "fetch" } });
        if (r.ok) {
          const b = await r.json();
          if (!byKey[b.key]) { BOOK.unshift(b); byKey[b.key] = b; }
          if (input.value.trim().toLowerCase().replace(/[,;]+$/, "").endsWith(v)) input.value = "";
          this.add(field, b.key);
          return;
        }
      } catch (e) { /* offline: left as typed */ }
      input.classList.add("bad");
      input.title = "No one in SimexOS Mail has this address: check it.";
    }
    async commitAll() {
      for (const f of ["to", "cc", "bcc"]) {
        const input = $(`[data-chip-input="${f}"]`, this.form);
        if (input && input.value.trim()) await this.commitTyped(f, input);
      }
    }
    async lookupName(key) {  // a recipient outside the book (a draft's, a reply's): its name and address
      try {
        const r = await fetch(`${BASE}/lookup/?key=${encodeURIComponent(key)}`, { credentials: "same-origin", headers: { "X-Requested-With": "fetch" } });
        if (r.ok) { byKey[key] = await r.json(); ["to", "cc", "bcc"].forEach((f) => this.keys[f].includes(key) && this.renderChips(f)); }
      } catch (e) { /* the key stays shown */ }
    }
    add(field, key) {
      const group = byKey[key] && byKey[key].kind === "group" ? byKey[key] : null;
      if (group) {  // the desk's "All teams": a chip for each team, each team its own message
        const taken = ["to", "cc", "bcc"].flatMap((f) => this.keys[f]);
        group.members.filter((k) => !taken.includes(k)).forEach((k) => this.keys[field].push(k));
        this.renderChips(field); this.touch();
        return;
      }
      if (!key || this.keys[field].includes(key)) return;
      this.keys[field].push(key);
      if (!byKey[key]) {
        if (key.startsWith("p:")) byKey[key] = { key, name: key.slice(2), addr: key.slice(2) + "@…", kind: "persona" };
        this.lookupName(key);
      }
      this.renderChips(field); this.touch();
    }
    remove(field, key) { this.keys[field] = this.keys[field].filter((k) => k !== key); this.renderChips(field); this.touch(); }
    renderChips(field) {
      const wrap = $(`[data-chips="${field}"]`, this.form);
      const input = $(`[data-chip-input="${field}"]`, wrap);
      $$(".gm-chip", wrap).forEach((c) => c.remove());
      for (const k of this.keys[field]) {
        const b = byKey[k] || { name: k, addr: "" };
        const chip = document.createElement("span");
        chip.className = "gm-chip";
        chip.title = b.addr;
        chip.innerHTML = `<span class="gm-avatar" style="background:${colour(b.name)}">${esc((b.name || "?")[0].toUpperCase())}</span>${esc(b.name)}<button type="button" aria-label="Remove">×</button>`;
        $("button", chip).onclick = (e) => { e.stopPropagation(); this.remove(field, k); };
        wrap.insertBefore(chip, input);
      }
      this.form.elements[field].value = this.keys[field].join(",");
      if (this.keys[field].length && field !== "to") $(`[data-field="${field}"]`, this.form).hidden = false;
    }
    renderFiles() {
      const box = $("[data-att-chips]", this.form);
      box.innerHTML = "";
      this.files.forEach((f, i) => {
        const c = document.createElement("span");
        c.className = "gm-att-chip";
        c.innerHTML = `${esc(f.name)} <small>(${Math.max(1, Math.round(f.size / 1024))}K)</small><button type="button" aria-label="Remove">×</button>`;
        $("button", c).onclick = () => { this.files.splice(i, 1); this.renderFiles(); };
        box.appendChild(c);
      });
      if (this.opts.onFiles) this.opts.onFiles(this);
    }
    load(d) {
      this.tried = false; this.fails = 0;
      this.key = d.key || newKey();  // a new compose session: a save still on its way for the last one is ignored
      this.form.elements.draft_id.value = d.id || "";
      this.form.elements.in_reply_to.value = d.in_reply_to || "";
      this.form.elements.forward_of.value = d.forward_of || "";
      for (const f of ["to", "cc", "bcc"]) { this.keys[f] = []; (d[f] || []).forEach((k) => this.add(f, k)); this.renderChips(f); }
      this.form.elements.subject.value = d.subject || "";
      this.rte.set(d.html || "", d.body || "");
      if (this.form.elements.from) {
        const sel = this.form.elements.from;
        // The persona desk has no default: "" until a persona is chosen (a reply: the one written to).
        const fallback = CFG.fromDefault === "" ? "" : (CFG.fromDefault || "team");
        sel.value = d.from || fallback;
        if (!sel.value) sel.value = fallback;  // a persona no longer on the list
        // The desk's reply: the persona the team wrote to, asked about before sending as another.
        // (A reopened draft says so itself, wrote_to: its own From may already be another persona.)
        this.wroteTo = CFG.fromDefault !== "" ? "" : d.wrote_to !== undefined ? d.wrote_to
          : d.in_reply_to && d.from && sel.value === d.from ? d.from : "";
        this.paintFrom();
      }
      if (!d.id && !d.key) this.putSig(true);  // a new message, reply or forward: the signature under it
      this.files = []; this.renderFiles();
      this.dirty = false;
    }
    // The signature (ops/signatures.py, CFG.sigs: the From's key -> HTML) in a block of its own
    // (data-sig), put under a new message and swapped when the From changes; once there it is
    // only text, written over or deleted as the writer likes.
    sigFor() {
      const sigs = CFG.sigs || {}, from = this.form.elements.from;
      const key = from ? from.value : "";
      return (key in sigs ? sigs[key] : sigs[""]) || "";
    }
    putSig(fresh) {
      const el = this.rte.el, html = this.sigFor();
      const old = el.querySelector("[data-sig]");
      if (old) {
        if (html) old.innerHTML = html;
        else { const gap = old.previousElementSibling; old.remove(); if (gap && gap.innerHTML === "<br>" && !gap.previousElementSibling) gap.remove(); }
        return;
      }
      if (!html || (!fresh && !this.bodyEmpty())) return;
      const block = document.createElement("div");
      block.dataset.sig = "1";
      block.innerHTML = html;
      const gap = () => { const g = document.createElement("div"); g.innerHTML = "<br>"; return g; };
      if (this.bodyEmpty()) { el.innerHTML = ""; el.append(gap(), gap(), block); }
      else el.insertBefore(block, el.children[1] || null);  // a forward: above the forwarded message, after the first line
    }
    bodyEmpty() {  // nothing written but the signature
      const box = this.rte.el.cloneNode(true);
      box.querySelectorAll("[data-sig]").forEach((x) => x.remove());
      return !(box.innerText || box.textContent || "").trim() && !box.querySelector("img");
    }
    paintFrom() {  // which address it goes from, plain to see: the team's or the member's own (the desk: the persona's colour)
      const sel = this.form.elements.from;
      if (!sel) return;
      const field = sel.closest(".gm-from-field"), opt = sel.selectedOptions && sel.selectedOptions[0];
      field.classList.toggle("own", sel.value === "me");
      field.classList.toggle("unset", !sel.value);
      field.style.setProperty("--from-colour", (opt && opt.dataset.colour) || "transparent");
    }
    data(withFiles) {
      const fd = new FormData();
      for (const n of ["draft_id", "in_reply_to", "forward_of", "subject"]) fd.append(n, this.form.elements[n].value);
      fd.append("draft_key", this.key);
      fd.append("body", this.rte.text());
      fd.append("html", this.rte.html());
      this.posted = this.rte.cids();  // what the draft will have once this is saved
      for (const { cid, file } of this.rte.pending()) { fd.append("inline", file, file.name || "image"); fd.append("inline_cid", cid); }
      if (this.form.elements.from) fd.append("from", this.form.elements.from.value);
      for (const f of ["to", "cc", "bcc"]) fd.append(f, this.keys[f].join(","));
      if (withFiles) this.files.forEach((f) => fd.append("files", f));
      return fd;
    }
    meta() {  // how the Outbox (mail_offline.js) lists it
      const names = (f) => this.keys[f].map((k) => (byKey[k] || {}).name || k);
      return { subject: this.form.elements.subject.value.trim(), to: [...names("to"), ...names("cc"), ...names("bcc")].join(", ") };
    }
    async queue() {  // offline: into the Outbox, sent by itself once the connection is back
      clearInterval(this.timer);
      await OFF.queueSend(`${BASE}/send/`, this.data(true), this.meta());
      this.sending = false;
      this.load({});
      this.timer = setInterval(() => this.autosave(), 4000);
      if (this.opts.onClose) this.opts.onClose(true);
      snack("You're offline: the message is in your Outbox and will be sent as soon as you're back online.", null, true);
    }
    empty() { return !this.keys.to.length && !this.keys.cc.length && !this.form.elements.subject.value.trim() && this.bodyEmpty(); }
    // One save at a time: on a slow connection a save still on its way when the next one was
    // due used to go without the draft's id and start another draft (Drafts filled with
    // fragments of one message). The session key (this.key) makes a retry after a lost answer
    // update the same draft; a save asked for meanwhile follows the one on its way.
    save() {
      if (CFG.readonly || this.sending || this.empty()) return this.saving || Promise.resolve();
      if (this.saving) return this.saving.then(() => (this.dirty ? this.save() : undefined));
      this.dirty = false;
      this.tried = true;
      const key = this.key;
      this.saving = (async () => {
        // A stalled request is given up and tried again; pictures not uploaded yet get the time a
        // slow connection needs for them (20 s more per 100 KB), or the save would never get through.
        const fd = this.data(false);
        const bytes = this.rte.pending().reduce((n, x) => n + (x.file.size || 0), 0);
        const ctl = new AbortController(), t = setTimeout(() => ctl.abort(), 20000 + Math.min(280000, bytes / 5));
        try {
          const r = await post(`${BASE}/draft/`, fd, ctl.signal);
          if (this.key !== key) return;  // the window was cleared or opened on another message meanwhile
          if (r.status === 410) { if (this.opts.onGone) this.opts.onGone(this); return; }  // sent or discarded meanwhile: no new draft
          if (!r.ok) { this.dirty = true; this.fails = (this.fails || 0) + 1; this.failedAt = Date.now(); return; }  // signed out or offline: saved on a later try
          const j = await r.json();
          this.fails = 0;
          if (OFF.on) OFF.dropDraft(key);  // a copy kept on this device while offline: the server has it now
          if (this.form.elements.draft_id.value !== String(j.id)) this.rte.saved([]);
          this.form.elements.draft_id.value = j.id;
          this.rte.saved(this.posted || []);
          $("[data-draft-state]", this.form).textContent = "Draft saved";
        } catch (e) {
          if (this.key !== key) return;
          this.dirty = true;
          this.fails = (this.fails || 0) + 1; this.failedAt = Date.now();
          if (OFF.on) {  // offline (or stalled): kept on this device meanwhile (the Outbox's drafts)
            await OFF.queueDraft(`${BASE}/draft/`, this.data(false), this.meta());
            $("[data-draft-state]", this.form).textContent = "Saved on this device";
            this.local = true;
          }
        } finally { clearTimeout(t); this.saving = null; }
      })();
      return this.saving;
    }
    async send() {
      if (this.sending) return;  // a second press (or Ctrl+Enter) while the first is on its way
      const btn = $(".gm-send", this.form);
      const mb = (this.files.reduce((s, f) => s + f.size, 0) + this.rte.size()) / 1048576;
      if (mb > CFG.maxMb) { snack(`Attachments and pictures are over ${CFG.maxMb} MB.`); return; }
      await this.commitAll();  // an address still being typed
      if ($$(".gm-chip-input.bad", this.form).length) { snack("Check the addresses: one of them isn't in SimexOS Mail."); return; }
      if (!this.keys.to.length && !this.keys.cc.length && !this.keys.bcc.length) { snack("Please specify at least one recipient."); return; }
      const from = this.form.elements.from;
      if (from && !from.value) { snack("Choose the persona it is from."); from.focus(); return; }
      if (from && this.wroteTo && from.value !== this.wroteTo) {
        const name = (v) => { const o = [...from.options].find((x) => x.value === v); return o ? o.textContent.trim() : v; };
        if (!confirm(`This mail was written to ${name(this.wroteTo)}. Send as ${name(from.value)}?`)) { from.focus(); return; }
      }
      // The desk writing to teams without a subject: asked once, as a mail client would.
      if (CFG.fromDefault === "" && !this.form.elements.subject.value.trim()
          && !confirm("This message has no subject. Send it anyway?")) { this.form.elements.subject.focus(); return; }
      btn.disabled = true;
      // No autosave while sending: a save landing after the send would leave a copy in Drafts.
      this.sending = true;
      let r;
      try {
        await this.saving;
        if (OFF.on && !navigator.onLine) throw new TypeError("offline");
        const body = this.data(true);
        const heavy = this.files.length || (this.rte.hasImages && this.rte.hasImages());
        const label = btn.textContent;
        r = heavy ? await postProgress(`${BASE}/send/`, body, (p) => { btn.textContent = `Sending ${Math.round(p * 100)}%`; })
          .finally(() => { btn.textContent = label; }) : await post(`${BASE}/send/`, body);
      } catch (e) {
        r = null;
      } finally {
        btn.disabled = false;
      }
      // The server says it is still sending this very message (an earlier try that never answered):
      // asked again in a moment, never sent twice, never dropped.
      for (let i = 0; r && (r.status === 409 || r.status === 503) && i < 5; i++) {
        btn.disabled = true;
        await new Promise((done) => setTimeout(done, 3000));
        r = await post(`${BASE}/send/`, this.data(true)).catch(() => null);
        btn.disabled = false;
      }
      if (!r && OFF.on) {
        try { await this.queue(); } catch (e) {  // this device can't keep it (storage full or switched off)
          this.sending = false;
          snack("It couldn't be sent, and this device couldn't keep it in the Outbox. Stay on this page and send again once you're online.", null, true);
        }
        return;
      }
      if (signedOut(r)) { this.sending = false; signInAgain(); return; }
      const j = r ? await r.json().catch(() => ({})) : {};
      if (!r || !r.ok || !j.ok) { this.sending = false; snack(j.error || "Sending failed. Check your connection and try again."); return; }
      clearInterval(this.timer);
      sessionStorage.setItem("simex-snack", j.said ? `${j.said} ${j.warning || ""}`.trim() : j.warning ? `Message sent. ${j.warning}` : "Message sent");
      if (this.opts.onSent) this.opts.onSent(j);
      location.reload();
    }
    // What compose_dock.js keeps of it while going from page to page (its files and the pictures
    // in its text: kept(), in IndexedDB), and the composer made again from that on the next page.
    snapshot() {
      const el = this.form.elements;
      return { key: this.key, id: el.draft_id.value, in_reply_to: el.in_reply_to.value, forward_of: el.forward_of.value,
               from: el.from ? el.from.value : "", wrote_to: this.wroteTo || "", to: this.keys.to.slice(), cc: this.keys.cc.slice(), bcc: this.keys.bcc.slice(),
               subject: el.subject.value, html: this.rte.el.innerHTML, body: this.rte.text(),
               dirty: !!(this.dirty || this.saving || this.rte.pending().length), tried: !!this.tried };
    }
    kept() { return { files: this.files.slice(), inline: this.rte.kept() }; }
    restore(s, kept) {
      this.load(s);
      this.rte.adopt((kept && kept.inline) || []);
      if (kept && kept.files && kept.files.length) { this.files = kept.files.slice(); this.renderFiles(); }
      this.tried = !!(s.tried || s.id);
      this.dirty = !!s.dirty && !this.empty();
    }
    destroy() { clearInterval(this.timer); if (this.rte.sizer) this.rte.sizer.parentNode.removeChild(this.rte.sizer); }
    async discard() {
      await this.saving;
      const id = this.form.elements.draft_id.value, params = [["action", "discard"], ["draft_key", this.key]];
      if (id) params.push(["draft_ids", id]);
      if (id || this.tried) await post(`${BASE}/action/`, new URLSearchParams(params)).catch(() => {});
      this.load({});
      if (this.opts.onClose) this.opts.onClose(true);
      snack("Draft discarded");
    }
  }

  // The compose windows (several, docked at the bottom right, kept from page to page): compose_dock.js.
  // A file of the team's Drive, fetched to be attached like one picked from the device.
  async function driveFile(vid, name) {
    const r = await fetch(`${CFG.drive}/v/${vid}/?attach=1`, { credentials: "same-origin" });
    if (!r.ok) throw new Error("drive");
    const b = await r.blob();
    return new File([b], name, { type: b.type || "application/octet-stream" });
  }
  // The composer's "From the Drive": a list of the team's files under the button; a click attaches one.
  async function drivePick(c, btn) {
    const old = $(".gm-drive-pick", c.form);
    if (old) { old.remove(); return; }
    const box = document.createElement("div");
    box.className = "gm-drive-pick";
    box.setAttribute("role", "dialog");
    box.setAttribute("aria-label", "Attach from the Drive");
    box.innerHTML = '<input type="search" placeholder="Find a file in the Drive" aria-label="Find a file in the Drive"><div class="gm-drive-list" role="listbox"><p class="gm-drive-note">Loading…</p></div>';
    btn.parentNode.insertBefore(box, btn.nextSibling);
    const list = $(".gm-drive-list", box), find = $("input", box);
    const shut = (e) => { if (!e || (!box.contains(e.target) && e.target !== btn)) { box.remove(); document.removeEventListener("click", shut, true); } };
    document.addEventListener("click", shut, true);
    box.addEventListener("keydown", (e) => { if (e.key === "Escape") { e.stopPropagation(); shut(); btn.focus(); } });
    let files = [];
    const draw = () => {
      const q = find.value.trim().toLowerCase();
      const shown = files.filter((f) => !q || (f.name + " " + f.where).toLowerCase().includes(q)).slice(0, 60);
      list.innerHTML = shown.length ? "" : `<p class="gm-drive-note">${files.length ? "No file by that name." : "The Drive has no files yet."}</p>`;
      shown.forEach((f) => {
        const b = document.createElement("button");
        b.type = "button";
        b.setAttribute("role", "option");
        b.innerHTML = `<b>${esc(f.name)}</b><small>${esc(f.where || "Drive")} · ${Math.max(1, Math.round(f.size / 1024))}K${f.product ? " · product" : ""}</small>`;
        b.onclick = async () => {
          b.disabled = true;
          try {
            c.files.push(await driveFile(f.v, f.name));
            c.renderFiles();
            if (c.touch) c.touch();
            shut();
          } catch (err) { b.disabled = false; snack("That file couldn't be fetched from the Drive. Try again."); }
        };
        list.appendChild(b);
      });
    };
    find.oninput = draw;
    try {
      const r = await fetch(`${CFG.drive}/pick/`, { credentials: "same-origin", headers: { "X-Requested-With": "fetch" } });
      files = r.ok ? (await r.json()).files : [];
      if (!r.ok) throw new Error("drive");
      draw();
      find.focus();
    } catch (err) { list.innerHTML = '<p class="gm-drive-note">The Drive can\'t be reached just now.</p>'; }
  }
  window.SimexMail = { Composer, CFG, BASE, OFF, snack, csrf, driveFile };
  const dock = () => window.simexDock;

  // The toolbars' buttons (archive, delete, read, star... of the selected conversations or the open
  // one) are plain forms: with no connection, or on a copy from the device, they go through post()
  // instead, which keeps them in the Outbox, rather than ending on the browser's error page.
  function offlineAct(form, name, value, url) {
    if (!OFF.on || (navigator.onLine && !OFF.isCopy) || !OFF.queueable(url)) return false;
    const fd = new FormData(form);
    fd.set(name, value);
    post(url, new URLSearchParams(fd)).then(() => {
      const back = form.matches("[data-thread-actions]") && $("[data-back]");
      if (back) location.href = back.href; else location.reload();
    }).catch(() => snack("Not done: try again."));
    return true;
  }
  document.addEventListener("submit", (e) => {
    const f = e.target, b = e.submitter;
    if (!f.matches || !f.matches("[data-bulk], [data-thread-actions]") || !b || !b.name || e.defaultPrevented) return;
    if (offlineAct(f, b.name, b.value, b.getAttribute("formaction") || f.getAttribute("action"))) e.preventDefault();
  });

  // --- list page ------------------------------------------------------------------------------------
  const bulk = $("[data-bulk]");
  if (bulk) {
    const rows = $$(".gm-row", bulk);
    const boxes = () => $$('input[name="threads"]', bulk);
    const sync = () => {
      const n = boxes().filter((b) => b.checked).length;
      $(".gm-tb-selected", bulk).hidden = n === 0 || CFG.readonly;
      $(".gm-tb-idle", bulk).hidden = n > 0 && !CFG.readonly;
      rows.forEach((r) => {
        const on = $('input[name="threads"]', r).checked;
        r.classList.toggle("selected", on);
        const av = $("[data-select-row]", r); if (av) av.setAttribute("aria-checked", on ? "true" : "false");
      });
      document.body.classList.toggle("selecting", n > 0 && !CFG.readonly);
      const all = $("[data-select-all]", bulk);
      all.checked = n > 0 && n === boxes().length;
    };
    $("[data-select-all]", bulk).onchange = (e) => { boxes().forEach((b) => b.checked = e.target.checked); sync(); };
    // Discard drafts: the ticked drafts by their ids (a conversation's thread can hold a teammate's draft too).
    bulk.addEventListener("submit", (e) => {
      if (!e.submitter || e.submitter.value !== "discard") return;
      $$('input[name="draft_ids"]', bulk).forEach((i) => i.remove());
      rows.filter((r) => r.dataset.draft && $('input[name="threads"]', r).checked).forEach((r) => {
        const i = document.createElement("input"); i.type = "hidden"; i.name = "draft_ids"; i.value = r.dataset.draft; bulk.appendChild(i);
      });
    }, true);
    boxes().forEach((b) => b.onchange = sync);
    $$("[data-select-and]", bulk).forEach((b) => b.onclick = () => {
      boxes().forEach((x) => x.checked = true);
      if (offlineAct(bulk, "action", b.dataset.selectAnd, bulk.getAttribute("action"))) return;
      const i = document.createElement("input"); i.type = "hidden"; i.name = "action"; i.value = b.dataset.selectAnd; bulk.appendChild(i); bulk.submit();
    });
    // Phones (no tick boxes): tap the avatar to select, as in the Gmail app; while anything is
    // selected, tapping a row selects or unselects it instead of opening it.
    const toggleRow = (r) => { const c = $('input[name="threads"]', r); c.checked = !c.checked; sync(); };
    $$("[data-select-row]", bulk).forEach((av) => {
      av.addEventListener("click", (e) => { e.stopPropagation(); toggleRow(av.closest(".gm-row")); });
      av.addEventListener("keydown", (e) => { if (e.key === " " || e.key === "Enter") { e.preventDefault(); toggleRow(av.closest(".gm-row")); } });
    });
    // Ctrl/Cmd-click or middle-click opens the conversation in a new tab, as a link would:
    // the persona desk keeps its list in one tab and works conversations in others.
    const newTab = (r) => { if (r.dataset.href) window.open(r.dataset.href, "_blank", "noopener"); };
    rows.forEach((r) => r.addEventListener("auxclick", (e) => {
      if (e.button !== 1 || e.target.closest("button, a, label")) return;
      e.preventDefault(); newTab(r);
    }));
    rows.forEach((r) => r.addEventListener("mousedown", (e) => { if (e.button === 1 && r.dataset.href && !e.target.closest("a")) e.preventDefault(); }));  // no autoscroll
    // Tab reaches each row; Enter opens it.
    rows.forEach((r) => r.addEventListener("keydown", (e) => { if (e.key === "Enter" && e.target === r) { e.preventDefault(); r.click(); } }));
    rows.forEach((r) => r.addEventListener("click", (e) => {
      if (e.target.closest("button, a, label")) return;
      if ((e.metaKey || e.ctrlKey) && r.dataset.href) { newTab(r); return; }
      if (document.body.classList.contains("selecting") && getComputedStyle($("[data-select-row]", r) || r).display === "flex") {
        toggleRow(r); return;
      }
      if (r.dataset.draft) { openDraft(r.dataset.draft); return; }
      location.href = r.dataset.href;
    }));
    $$("[data-star-thread]").forEach((b) => b.onclick = async (e) => {
      e.stopPropagation();
      const on = !b.classList.contains("on");
      await post(`${BASE}/action/`, { action: on ? "star" : "unstar", threads: b.dataset.starThread });
      b.classList.toggle("on", on);
      b.innerHTML = on ? STAR : STAR_BORDER;
    });
    $$("[data-row-action]").forEach((b) => b.onclick = async (e) => {
      e.stopPropagation();
      const row = b.closest(".gm-row");
      const act = b.dataset.rowAction;
      const params = new URLSearchParams([["action", act], ["threads", row.dataset.thread]]);
      if (act === "discard") { params.append("draft_ids", row.dataset.draft); if (dock()) dock().forget([row.dataset.draft]); }
      await post(`${BASE}/action/`, params);
      if (act === "read" || act === "unread") { location.reload(); return; }
      row.remove();
      snack(act === "archive" ? "Conversation archived." : act === "trash" ? "Conversation moved to Trash." : act === "restore" ? "Conversation moved to Inbox." : "Draft discarded.",
        act === "archive" || act === "trash" ? { label: "Undo", run: async () => { await post(`${BASE}/action/`, { action: act === "archive" ? "unarchive" : "restore", threads: row.dataset.thread }); location.reload(); } } : null);
    });
    // The persona desk: a conversation needs no reply (desk.mark), from its row.
    $$("[data-desk-act]").forEach((b) => b.onclick = async (e) => {
      e.stopPropagation();
      const row = b.closest(".gm-row");
      const r = await post("/inbox/desk/mark/", { act: b.dataset.deskAct, threads: row.dataset.thread });
      if (!r.ok) { snack("Not saved: try again."); return; }
      sessionStorage.setItem("simex-snack", "Marked as needing no reply.");
      location.reload();
    });
    // keyboard focus in the list
    let focus = -1;
    window.simexListMove = (d) => {
      if (!rows.length) return;
      rows.forEach((r) => r.classList.remove("focus"));
      focus = Math.max(0, Math.min(rows.length - 1, focus + d));
      rows[focus].classList.add("focus"); rows[focus].scrollIntoView({ block: "nearest" });
    };
    window.simexListOpen = () => { if (focus >= 0) rows[focus].click(); };
    window.simexListOpenTab = () => { if (focus >= 0) newTab(rows[focus]); };
    // Back to the list's tab after working conversations in others: reload it so what was answered
    // there has moved on (not while anything is selected or being written).
    let hiddenAt = 0;
    document.addEventListener("visibilitychange", () => {
      if (document.hidden) { hiddenAt = Date.now(); return; }
      if (hiddenAt && Date.now() - hiddenAt > 5000 && !boxes().some((b) => b.checked) && !(dock() && dock().busy())) location.reload();
    });
    // Back from a conversation with the browser's Back (a phone keeps the old page as it was):
    // reload the list, so what was just read is no longer bold and the counts are right.
    window.addEventListener("pageshow", (e) => {
      const nav = performance.getEntriesByType && performance.getEntriesByType("navigation")[0];
      if (!(e.persisted || (nav && nav.type === "back_forward"))) { sessionStorage.removeItem("simex-back"); return; }
      if (boxes().some((b) => b.checked) || (dock() && dock().busy())) return;
      if (sessionStorage.getItem("simex-back") === location.href) { sessionStorage.removeItem("simex-back"); return; }
      sessionStorage.setItem("simex-back", location.href);  // once: the reload itself is a back_forward page too
      location.reload();
    });
    window.simexListAct = (act) => { if (focus >= 0) { const b = $(`[data-row-action="${act}"]`, rows[focus]); if (b) b.click(); } };
    window.simexListToggle = () => { if (focus >= 0) { const c = $('input[name="threads"]', rows[focus]); c.checked = !c.checked; sync(); } };
  }
  // --- labels (the team's own folders): Move to, Label as, create / edit / colour / remove, drag & drop
  const after = (text) => { sessionStorage.setItem("simex-snack", text); location.reload(); };
  const threadForm = $("[data-thread-actions]");
  // The conversations a toolbar menu acts on, each with the ids of its labels.
  const targets = () => (threadForm ? [threadForm] : $$('input[name="threads"]:checked').map((b) => b.closest(".gm-row")))
    .map((el) => ({ thread: el.dataset.thread, labels: (el.dataset.labels || "").split(",").filter(Boolean) }));
  const labelName = (id) => ((CFG.labels || []).find((l) => String(l.id) === String(id)) || {}).name || "";
  const convs = (n) => (n === 1 ? "Conversation" : `${n} conversations`);
  async function relabel(params, done) {
    const r = await post(`${BASE}/action/`, params);
    if (r.ok) after(done); else snack("Something went wrong. Try again.");
  }
  async function move(threads, to) {
    const p = new URLSearchParams([["action", "move"], ["to", to], ["from", CFG.folder]]);
    threads.forEach((t) => p.append("threads", t));
    const r = await post(`${BASE}/action/`, p);
    if (!r.ok) { snack("Something went wrong. Try again."); return; }
    sessionStorage.setItem("simex-snack", `${convs(threads.length)} moved to "${to === "inbox" ? "Inbox" : labelName(to)}".`);
    if (threadForm) location.href = $("[data-back]")?.href || `${BASE}/?folder=${encodeURIComponent(CFG.folder)}`; else location.reload();  // as Gmail: back to the list
  }
  $$("[data-label-filter]").forEach((f) => f.addEventListener("input", () => {
    const q = f.value.trim().toLowerCase();
    $$("[data-name]", f.closest(".gm-lmenu")).forEach((el) => { el.hidden = q && !el.dataset.name.includes(q); });
  }));
  $$("[data-move-to]").forEach((b) => b.onclick = () => move(targets().map((t) => t.thread), b.dataset.moveTo));
  $$("[data-label-menu]").forEach((menu) => {
    const boxes = $$('input[type="checkbox"]', menu);
    const apply = $("[data-label-apply]", menu);
    menu.previousElementSibling.addEventListener("click", () => {  // opening: tick what the selection already has
      const ts = targets();
      boxes.forEach((b) => {
        const n = ts.filter((t) => t.labels.includes(b.value)).length;
        b.checked = n > 0 && n === ts.length; b.indeterminate = n > 0 && n < ts.length;
        b.dataset.was = b.indeterminate ? "some" : b.checked ? "all" : "none";
      });
      apply.hidden = true;
      const f = $("[data-label-filter]", menu); f.value = ""; f.dispatchEvent(new Event("input"));
      setTimeout(() => f.focus(), 0);
    });
    boxes.forEach((b) => b.onchange = () => {
      apply.hidden = !boxes.some((x) => (x.indeterminate ? "some" : x.checked ? "all" : "none") !== x.dataset.was);
    });
    apply.onclick = async () => {
      const threads = targets().map((t) => t.thread);
      const add = boxes.filter((b) => !b.indeterminate && b.checked && b.dataset.was !== "all").map((b) => b.value);
      const del = boxes.filter((b) => !b.indeterminate && !b.checked && b.dataset.was !== "none").map((b) => b.value);
      for (const [act, ids] of [["label_add", add], ["label_remove", del]]) {
        if (!ids.length) continue;
        const p = new URLSearchParams([["action", act]]);
        threads.forEach((t) => p.append("threads", t)); ids.forEach((i) => p.append("label", i));
        await post(`${BASE}/action/`, p);
      }
      after(add.length === 1 && !del.length ? `${convs(threads.length)} added to "${labelName(add[0])}".`
        : del.length === 1 && !add.length ? `${convs(threads.length)} removed from "${labelName(del[0])}".` : "Labels changed.");
    };
  });
  $$("[data-unlabel]").forEach((b) => b.onclick = () =>
    relabel({ action: "label_remove", threads: threadForm.dataset.thread, label: b.dataset.unlabel },
            `Conversation removed from "${labelName(b.dataset.unlabel)}".`));

  // New label / edit: a small dialog. From a Move to / Label as menu the new label is applied at once.
  const dlg = $("#label-dialog");
  function labelDialog({ title, prompt, ok, name = "", submit }) {
    const f = $("[data-label-form]", dlg), err = $("[data-dialog-err]", dlg);
    $("[data-dialog-title]", dlg).textContent = title; $("[data-dialog-prompt]", dlg).textContent = prompt;
    $("[data-dialog-ok]", dlg).textContent = ok; f.elements.name.value = name; err.hidden = true;
    f.onsubmit = async (e) => {
      e.preventDefault();
      const r = await post(`${BASE}/labels/`, submit(f.elements.name.value));
      const j = await r.json().catch(() => ({}));
      if (!r.ok) { err.textContent = j.error || "Something went wrong."; err.hidden = false; return; }
      dlg.close(); after(submit.done(f.elements.name.value.trim()));
    };
    $("[data-dialog-cancel]", dlg).onclick = () => dlg.close();
    dlg.showModal(); f.elements.name.select();
  }
  $$("[data-label-create]").forEach((b) => b.onclick = () => {
    const mode = b.dataset.labelCreate;  // "" (sidebar), "move" or "label"
    const threads = mode ? targets().map((t) => t.thread) : [];
    const submit = (name) => {
      const p = new URLSearchParams([["op", "create"], ["name", name], ["from", CFG.folder]]);
      if (mode === "move") p.append("move", "1");
      threads.forEach((t) => p.append("threads", t));
      return p;
    };
    submit.done = (name) => (threads.length ? `${convs(threads.length)} ${mode === "move" ? "moved" : "added"} to "${name}".`
      : `Label "${name}" created.`);
    labelDialog({ title: "New label", prompt: "Please enter a new label name:", ok: "Create", submit });
  });
  $$("[data-label-rename]").forEach((b) => b.onclick = () => {
    const submit = (name) => ({ op: "rename", id: b.dataset.labelRename, name });
    submit.done = (name) => `Label renamed to "${name}".`;
    labelDialog({ title: "Edit label", prompt: "Label name:", ok: "Save", name: b.dataset.name, submit });
  });
  $$("[data-label-delete]").forEach((b) => b.onclick = async () => {
    if (!confirm(`Remove the label "${b.dataset.name}"? Its conversations stay in your mailbox (All mail).`)) return;
    await post(`${BASE}/labels/`, { op: "delete", id: b.dataset.labelDelete });
    const here = CFG.folder === `l${b.dataset.labelDelete}`;
    sessionStorage.setItem("simex-snack", `Label "${b.dataset.name}" removed.`);
    if (here) location.href = `${BASE}/`; else location.reload();
  });
  $$(".gm-lmore [data-menu]").forEach((b) => b.addEventListener("click", () => {
    const m = b.nextElementSibling, r = b.getBoundingClientRect();
    m.style.top = `${Math.min(r.bottom + 4, window.innerHeight - 220)}px`;
    m.style.left = `${Math.max(8, Math.min(r.left, window.innerWidth - 200))}px`;
  }));
  $$("[data-label-colour]").forEach((b) => b.onclick = async () => {
    await post(`${BASE}/labels/`, { op: "colour", id: b.dataset.id, colour: b.dataset.labelColour });
    location.reload();
  });

  // Drag conversations (the selected ones, or the one dragged) onto a label or the Inbox: Move to.
  let dragged = null;
  $$(".gm-row[draggable]").forEach((r) => r.addEventListener("dragstart", (e) => {
    const box = $('input[name="threads"]', r);
    dragged = box.checked ? $$('input[name="threads"]:checked').map((b) => b.value) : [r.dataset.thread];
    e.dataTransfer.effectAllowed = "move";
    e.dataTransfer.setData("text/plain", convs(dragged.length));
  }));
  document.addEventListener("dragend", () => { dragged = null; $$(".drop-over").forEach((x) => x.classList.remove("drop-over")); });
  $$("[data-drop-to]").forEach((a) => {
    if (CFG.readonly) return;
    a.addEventListener("dragover", (e) => { if (dragged) { e.preventDefault(); a.classList.add("drop-over"); } });
    a.addEventListener("dragleave", () => a.classList.remove("drop-over"));
    a.addEventListener("drop", (e) => { if (!dragged) return; e.preventDefault(); move(dragged, a.dataset.dropTo); });
  });

  const STAR = '<svg class="ic" width="20" height="20" viewBox="0 0 24 24"><path d="M12 17.27L18.18 21l-1.64-7.03L22 9.24l-7.19-.61L12 2 9.19 8.63 2 9.24l5.46 4.73L5.82 21z"/></svg>';
  const STAR_BORDER = '<svg class="ic" width="20" height="20" viewBox="0 0 24 24"><path d="M22 9.24l-7.19-.62L12 2 9.19 8.63 2 9.24l5.46 4.73L5.82 21 12 17.27 18.18 21l-1.63-7.03L22 9.24zM12 15.4l-3.76 2.27 1-4.28-3.32-2.88 4.38-.38L12 6.1l1.71 4.04 4.38.38-3.32 2.88 1 4.28L12 15.4z"/></svg>';

  async function openDraft(id) {
    if (!window.simexCompose) return;
    const r = await fetch(`${BASE}/draft/${id}/`, { credentials: "same-origin" });
    if (r.ok) window.simexCompose(await r.json());
  }

  // --- thread page ----------------------------------------------------------------------------------
  const tdata = $("#thread-data") ? JSON.parse($("#thread-data").textContent) : null;
  let inline = null;
  if (tdata) {
    $$("[data-toggle-msg]").forEach((h) => h.addEventListener("click", (e) => {
      if (e.target.closest("button, a, .gm-details")) return;
      const art = h.closest(".gm-msg");
      if (art.classList.contains("closed")) { art.classList.remove("closed"); art.classList.add("open"); }
      else if (art.nextElementSibling && art.nextElementSibling.classList.contains("gm-msg")) { art.classList.add("closed"); art.classList.remove("open"); }
    }));
    $$(".gm-msg.closed").forEach((a) => a.addEventListener("click", (e) => { if (!e.target.closest("button, a")) { a.classList.remove("closed"); a.classList.add("open"); } }));
    $$("[data-star-mail]").forEach((b) => b.onclick = async (e) => {
      e.stopPropagation();
      const r = await post(`${BASE}/star/${b.dataset.starMail}/`, {});
      const j = await r.json();
      const starred = j.queued ? !b.classList.contains("on") : j.starred;  // offline: as it will be
      b.classList.toggle("on", starred); b.innerHTML = starred ? STAR : STAR_BORDER;
    });
    const box = $(".gm-inline-reply");
    if (box) {
      inline = new Composer($("form", box), { inline: true, onClose: () => { box.hidden = true; box.classList.remove("popped"); document.body.classList.remove("reply-popped"); $("[data-reply-actions]").hidden = false; } });
      const re = (s) => /^re:/i.test(s) ? s : `Re: ${s}`;
      const fw = (s) => /^fwd?:/i.test(s) ? s : `Fwd: ${s}`;
      // Something was typed, attached or already saved (an opened reply always has a To and a subject,
      // so empty() can't tell).
      const written = (c) => !!(c.dirty || c.form.elements.draft_id.value || c.files.length);
      const openInline = async (mode, id) => {
        // A reply being written is never thrown away by asking for another: the same one again
        // just goes back to it; another one is asked about, and the first kept in Drafts.
        if (!box.hidden && !inline.sending && written(inline)) {
          const was = $(".gm-inline-form", box).dataset.mode || "reply";
          const same = mode === "forward" ? was === "forward" && inline.form.elements.forward_of.value === String(id)
            : was !== "forward" && inline.form.elements.in_reply_to.value === String(id) && (mode === "all") === (was === "all");
          if (same) { box.classList.remove("min"); inline.rte.focus(); return; }
          if (!confirm("You are already writing a reply here. Keep it in Drafts and start another?")) { inline.rte.focus(); return; }
          await inline.save();
        }
        const m = tdata.msgs[id] || tdata.msgs[tdata.last];
        let d;
        if (mode === "forward") {
          const head = `---------- Forwarded message ---------\nFrom: ${m.from} <${m.addr}>\nDate: ${m.date}\nSubject: ${m.subject}\nTo: ${m.to}`;
          d = { to: [], subject: fw(m.subject), forward_of: id, from: m.as || tdata.from,
            body: `\n\n${head}\n\n${m.body}`,
            // a formatted message is forwarded as it is, its pictures with it
            html: m.html ? `<div><br></div><div><br></div><div>${esc(head).replace(/\n/g, "<br>")}</div><div><br></div>${m.html}` : "" };
        } else {
          // The conversation above is the context, so (as in webmail) the quote is not pasted in.
          d = { to: mode === "all" ? tdata.replyAll : (m.reply && m.reply.length ? m.reply : tdata.reply), subject: re(m.subject), in_reply_to: id, body: "",
                from: m.as || tdata.from };  // the persona desk answers as the persona written to
        }
        inline.load(d);
        $(".gm-inline-form", box).dataset.mode = mode;
        box.hidden = false; box.classList.remove("min"); $("[data-reply-actions]").hidden = true;
        title();
        inline.rte.focus(true);
        if (!box.classList.contains("popped")) box.scrollIntoView({ block: "nearest", behavior: "smooth" });
        if (mode === "forward") $('[data-chip-input="to"]', box).focus();
      };
      // Pop out (as in webmail): the same reply, in a window over the page, so the conversation
      // scrolls while it is written; pop in puts it back under the conversation.
      const title = () => { $("[data-reply-title]", box).textContent = inline.form.elements.subject.value || "Reply"; };
      inline.form.elements.subject.addEventListener("input", title);
      const relayout = () => { if (dock()) dock().layout(); };  // a popped out reply sits in the dock's row
      const pop = (on) => {
        box.classList.toggle("popped", on); box.classList.remove("min");
        document.body.classList.toggle("reply-popped", on);
        inline.rte.focus();
        if (!on) box.scrollIntoView({ block: "nearest", behavior: "smooth" });
        relayout();
      };
      const shut = () => { box.hidden = true; box.classList.remove("popped", "min"); document.body.classList.remove("reply-popped"); $("[data-reply-actions]").hidden = false; relayout(); };
      $("[data-reply-popout]", box).onclick = () => pop(true);
      $("[data-reply-popin]", box).onclick = (e) => { e.stopPropagation(); pop(false); };
      $("[data-reply-minimize]", box).onclick = (e) => { e.stopPropagation(); box.classList.toggle("min"); relayout(); };
      $("[data-reply-head]", box).onclick = () => { box.classList.remove("min"); relayout(); };
      // A reply being written goes with the page to the next (compose_dock.js: there, a window in
      // the dock; back in this conversation, here again, as it was).
      window.simexInline = {
        composer: inline, box, thread: tdata.thread,
        open: () => !box.hidden && !inline.sending,
        state: () => ({ mode: $(".gm-inline-form", box).dataset.mode || "reply", popped: box.classList.contains("popped"), min: box.classList.contains("min") }),
        restore: (s, kept) => {
          inline.restore(s, kept);
          $(".gm-inline-form", box).dataset.mode = s.mode || "reply";
          box.hidden = false; $("[data-reply-actions]").hidden = true;
          title();
          box.classList.toggle("popped", !!s.popped); box.classList.toggle("min", !!(s.popped && s.min));
          document.body.classList.toggle("reply-popped", !!s.popped);
        },
      };
      $("[data-reply-close]", box).onclick = async (e) => { e.stopPropagation(); await inline.save(); shut(); if (inline.form.elements.draft_id.value) snack("Draft saved"); };
      window.simexReplyPopped = () => !box.hidden && box.classList.contains("popped");
      inline.opts.onClose = shut;
      $$("[data-reply]").forEach((b) => b.onclick = (e) => { e.stopPropagation(); openInline("reply", b.dataset.reply); });
      $$("[data-reply-all]").forEach((b) => b.onclick = (e) => { e.stopPropagation(); openInline("all", b.dataset.replyAll); });
      $$("[data-forward]").forEach((b) => b.onclick = (e) => { e.stopPropagation(); openInline("forward", b.dataset.forward); });
      window.simexReply = (mode) => openInline(mode, String(tdata.last));
      // Suggest a reply (suggest.js): answer that message with the suggested text.
      window.simexReplyWith = async (id, body) => {
        const to = tdata.msgs[id] ? id : String(tdata.last);
        if (!box.hidden && !inline.sending && written(inline)) {  // a reply being written: asked before it is written over
          if (!confirm("Put this text in place of the reply you are writing? Yours is kept in Drafts.")) return;
          await inline.save();
          inline.load({});
        }
        await openInline("reply", to);
        inline.rte.setText(body);
        inline.rte.focus(true);
      };
    }
    // The persona desk: an AI persona's answer not sent yet (_npc_scheduled.html). Answer it
    // myself: cancel it, and its draft goes into the reply box to be written as a person.
    const mineBtn = $("[data-npc-mine]");
    if (mineBtn) mineBtn.onclick = async () => {
      const form = mineBtn.closest("form"), text = $("[data-npc-body]", form);
      const r = await post(form.action, { act: "cancel" });
      if (!r.ok) { snack(((await r.json().catch(() => ({}))).error) || "Not cancelled"); return; }
      form.closest("[data-npc-job]").remove();
      if (window.simexReplyWith) window.simexReplyWith(String(tdata.last), text ? text.value : "");
      snack("The AI persona's answer is cancelled: yours goes instead");
    };
    // The persona desk: who else on the desk has this conversation open, or is answering it.
    const pres = $("[data-presence]");
    if (pres && tdata.presence) {
      const ping = async () => {
        if (document.hidden) return;
        const replying = !!(box && !box.hidden && inline && !inline.empty());
        try {
          const r = await post(tdata.presence, { thread: tdata.thread, replying: replying ? "1" : "0" });
          if (!r.ok) return;
          const others = (await r.json()).others || [];
          const busy = others.filter((o) => o.replying), names = (l) => l.map((o) => o.name).join(", ");
          pres.hidden = !others.length;
          pres.classList.toggle("replying", busy.length > 0);
          pres.textContent = busy.length ? `${names(busy)} ${busy.length > 1 ? "are" : "is"} writing an answer in this conversation.`
            : `${names(others)} also ${others.length > 1 ? "have" : "has"} this conversation open.`;
        } catch (e) { /* offline: next time */ }
      };
      ping();
      setInterval(ping, 15000);
      if (box) box.addEventListener("input", () => { if (!ping.sent) { ping.sent = true; ping(); } });
    }
  }

  // A team's mailbox (ops/answered.py): a teammate writing an answer in this conversation now; and
  // this reply, open with something in it, tells the others.
  const wr = tdata && tdata.writing && $("[data-writing]");
  if (wr) {
    const rbox = $(".gm-inline-reply");
    const show = (names) => {
      wr.hidden = !names.length;
      $("[data-writing-names]", wr).textContent = names.length ? `${names.join(", ")} ${names.length > 1 ? "are" : "is"} writing an answer…` : "";
    };
    let was = false;
    const tick = async () => {
      if (document.hidden || !navigator.onLine) return;
      const on = !CFG.readonly && !!(rbox && !rbox.hidden && inline && !inline.empty());
      try {
        const r = on || was ? await post(tdata.writing, { on: on ? "1" : "0" }) : await fetch(tdata.writing, { credentials: "same-origin" });
        was = on;
        if (r.ok) show(((await r.json()).writers) || []);
      } catch (e) { /* offline: next time */ }
    };
    setInterval(tick, 20000);
    // The first thing typed says so at once: one request, not one per key while it is on its way
    // (or failing: the next try is a few seconds later, else the timer's).
    let telling = false;
    if (rbox) rbox.addEventListener("input", () => {
      if (was || telling) return;
      telling = true;
      tick().finally(() => setTimeout(() => { telling = false; }, 5000));
    });
  }

  // Light mode (PRODUCT-486): pictures in a message load when asked for; the side bar's toggle.
  $$("[data-show-pics]").forEach((b) => b.addEventListener("click", () => {
    const art = b.closest(".gm-msg-body") || document;
    $$("img[data-light]", art).forEach((img) => { img.src = img.dataset.src; img.removeAttribute("data-light"); });
    b.hidden = true;
  }));
  $$("[data-light-toggle]").forEach((b) => b.addEventListener("click", () => {
    const on = !CFG.light;
    document.cookie = `simex_light=${on ? "1" : "0"}; path=/; max-age=${365 * 86400}; samesite=lax`;
    sessionStorage.setItem("simex-snack", on ? "Light mode is on: pictures load when you ask, nothing is saved ahead." : "Light mode is off.");
    location.reload();
  }));

  // --- keyboard shortcuts ---------------------------------------------------------------------------
  document.addEventListener("keydown", (e) => {
    const t = e.target;
    if (e.key === "Escape") {
      $$("[data-fmore][open]").forEach((d) => { d.open = false; });
      if (dock() && dock().escape()) { /* the window last written in: saved and closed */ }
      else if (window.simexReplyPopped && window.simexReplyPopped()) { $("[data-reply-close]").click(); }
      if (t.matches && t.matches("input, textarea, [contenteditable]")) t.blur();
      return;
    }
    if (e.metaKey || e.ctrlKey || e.altKey) {
      if ((e.key === "Enter") && t.closest && t.closest("[data-composer]")) { t.closest("[data-composer]").requestSubmit(); }
      return;
    }
    if (t.matches && t.matches("input, textarea, select, [contenteditable]")) return;
    const k = e.key;
    if (k === "c" && window.simexCompose && !$("[data-cal]")) { e.preventDefault(); window.simexCompose(); }  // the Calendar's own C: a new event
    else if ((k === "v" || k === "l") && !CFG.readonly) {  // Move to / Labels, for the open or selected conversations
      const b = $(k === "v" ? "[data-key-move]" : "[data-key-label]");
      if (b && b.offsetParent) { e.preventDefault(); b.click(); }
    }
    else if (k === "/") { e.preventDefault(); $("[data-search]").focus(); }
    else if (tdata) {
      if (k === "r" && window.simexReply) { e.preventDefault(); window.simexReply("reply"); }
      else if (k === "a" && window.simexReply) { e.preventDefault(); window.simexReply("all"); }
      else if (k === "f" && window.simexReply) { e.preventDefault(); window.simexReply("forward"); }
      else if (k === "j") { const a = $("[data-key-j]"); if (a && !a.classList.contains("disabled")) location.href = a.href; }
      else if (k === "k") { const a = $("[data-key-k]"); if (a && !a.classList.contains("disabled")) location.href = a.href; }
      else if (k === "e") { const b = $("[data-key-archive]"); if (b) b.click(); }
      else if (k === "#") { const b = $("[data-key-trash]"); if (b) b.click(); }
      else if (k === "u") { location.href = $("[data-back]").href; }
    } else if (bulk) {
      if (k === "j") window.simexListMove(1);
      else if (k === "k") window.simexListMove(-1);
      else if (k === "O") window.simexListOpenTab();
      else if (k === "Enter" || k === "o") window.simexListOpen();
      else if (k === "e") window.simexListAct("archive");
      else if (k === "#") window.simexListAct("trash");
      else if (k === "x") window.simexListToggle();
    }
  });

  // --- the persona desk's bell: this person's own notices (desk.notify) -----------------------------
  const dn = (() => {
    const box = $("[data-dn]");
    if (!box) return { update() {} };
    const panel = $("[data-dn-panel]", box), list = $("[data-dn-list]", box), badge = $("[data-dn-n]", box);
    const btn = $("[data-dn-toggle]", box);
    const start = JSON.parse(($("#simex-dn") || {}).textContent || "{}");
    const seenKey = "simex-dn-latest";
    let latest = Number(localStorage.getItem(seenKey) || 0), known = start.latest || 0;
    if (!localStorage.getItem(seenKey)) { latest = known; localStorage.setItem(seenKey, String(known)); }
    const setBadge = (n) => { badge.textContent = n ? n : ""; };
    async function load() {
      const r = await fetch("/inbox/desk/notices/", { credentials: "same-origin", headers: { "X-Requested-With": "fetch" } });
      if (!r.ok) return null;
      const j = await r.json();
      setBadge(j.unread);
      list.innerHTML = j.items.length ? j.items.map((n) => `<li class="gm-dn-item${n.read ? "" : " unread"} k-${esc(n.kind)}" data-id="${n.id}" data-url="${esc(n.url)}">
          <button type="button" class="gm-dn-open"><b>${esc(n.title)}</b>${n.test ? ' <span class="gm-label test">Test</span>' : ""}
          ${n.body ? `<span class="gm-dn-body">${esc(n.body)}</span>` : ""}<small>${esc(n.at)} · ${esc(n.ago)}</small></button>
          <button type="button" class="gm-icon-btn sm gm-dn-x" data-dn-x title="Dismiss" aria-label="Dismiss">✕</button></li>`).join("")
        : '<li class="gm-dn-empty">Nothing for you yet.</li>';
      return j;
    }
    const open = (on) => { panel.hidden = !on; btn.setAttribute("aria-expanded", on ? "true" : "false"); if (on) load(); };
    btn.onclick = () => open(panel.hidden);  // no stopPropagation: opening it closes the What's new panel
    document.addEventListener("click", (e) => { if (!panel.hidden && !e.target.closest("[data-dn]")) open(false); });
    document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !panel.hidden) open(false); });
    list.addEventListener("click", async (e) => {
      const li = e.target.closest(".gm-dn-item");
      if (!li) return;
      if (e.target.closest("[data-dn-x]")) {
        const r = await post("/inbox/desk/notices/mark/", { act: "dismiss", ids: li.dataset.id });
        if (r.ok) { li.remove(); setBadge((await r.json()).unread); if (!$(".gm-dn-item", list)) load(); }
        return;
      }
      await post("/inbox/desk/notices/mark/", { act: "read", ids: li.dataset.id });
      if (li.dataset.url) location.href = li.dataset.url; else load();
    });
    $("[data-dn-all]", box).onclick = async () => { await post("/inbox/desk/notices/mark/", { act: "read", all: "1" }); load(); };
    $("[data-dn-clear]", box).onclick = async () => { await post("/inbox/desk/notices/mark/", { act: "dismiss", all: "1" }); load(); };
    return {
      async update(c) {  // from the poll: {unread, latest}
        setBadge(c.unread);
        if (c.latest > known) { known = c.latest; if (!panel.hidden) load(); }
        if (c.latest > latest) {
          const j = !panel.hidden ? null : await load();
          const fresh = j ? j.items.filter((n) => n.id > latest && !n.read) : [];
          latest = c.latest; localStorage.setItem(seenKey, String(latest));
          if (fresh.length) {
            const n = fresh[0], more = fresh.length > 1 ? ` (+${fresh.length - 1} more)` : "";
            snack(`${n.title}${more}`, { label: "Open", run: () => open(true) }, true);
          }
        } else if (c.latest < latest) { latest = c.latest; localStorage.setItem(seenKey, String(latest)); }  // cleared
      },
    };
  })();

  // --- the persona desk's gear: this login's own settings (desk.prefs_of), saved as they change -----
  (() => {
    const box = $("[data-dp]");
    if (!box) return;
    const panel = $("[data-dp-panel]", box), btn = $("[data-dp-toggle]", box), saved = $("[data-dp-saved]", box);
    const open = (on) => { panel.hidden = !on; btn.setAttribute("aria-expanded", on ? "true" : "false"); };
    btn.onclick = () => open(panel.hidden);
    document.addEventListener("click", (e) => { if (!panel.hidden && !e.target.closest("[data-dp]")) open(false); });
    document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !panel.hidden) open(false); });
    const only = $("[data-dp-only-mine]", box);
    only.onchange = async () => {
      const r = await post("/inbox/desk/prefs/", { only_mine: only.checked ? "1" : "0" }).catch(() => null);
      if (!r || !r.ok) { only.checked = !only.checked; snack("Not saved: try again."); return; }
      saved.hidden = false; setTimeout(() => { saved.hidden = true; }, 1500);
    };
  })();

  // --- polling: unread count, tab title and icon, chime, desktop notification ----------------------
  const N = window.simexNotify;
  const soundBtn = $("[data-sound]");
  const paintSound = () => {
    if (!soundBtn) return;
    soundBtn.classList.toggle("on", N.enabled());
    soundBtn.title = N.enabled() ? "Alerts on: sound and notifications (click to mute)" : "Alerts muted (click to turn on)";
  };
  if (soundBtn) soundBtn.onclick = async () => {
    N.setEnabled(!N.enabled()); paintSound();
    if (N.enabled()) { await N.ask(); N.beep(); paintBanner(); pushOn(); } else pushOff();
  };
  paintSound();

  // Push (Web Push via the service worker): new mail is notified even with SimexOS Mail closed, e.g.
  // on an iPhone once it is on the home screen. While this device is subscribed the page leaves
  // system notifications to the service worker (no doubles) and keeps the chime and the snackbar.
  const PUSH = "simex-push";
  // A team leader's tabs (their mail, the team inbox read-only, the Dashboard) all keep their device
  // subscribed for their own mailbox; ExCon's read-only views never subscribe.
  const alertsHere = !CFG.readonly || CFG.leader;
  const PUSH_BASE = CFG.pushBase || BASE;
  const pushable = alertsHere && !!CFG.vapid && "serviceWorker" in navigator && "PushManager" in window;
  const swReady = pushable ? navigator.serviceWorker.register("/inbox/sw.js", { scope: "/inbox/" }).catch(() => null)
    : Promise.resolve(null);
  const b64 = (s) => Uint8Array.from(atob(s.replace(/-/g, "+").replace(/_/g, "/") + "===".slice((s.length + 3) % 4)),
                                     (c) => c.charCodeAt(0));
  const sameKey = (sub, key) => {
    const k = sub.options && sub.options.applicationServerKey;
    return !k || new Uint8Array(k).join() === key.join();
  };
  async function pushOn() {
    const reg = await swReady;
    if (!reg || !N.enabled() || N.permission() !== "granted") return;
    try {
      const key = b64(CFG.vapid);
      let sub = await reg.pushManager.getSubscription();
      if (sub && !sameKey(sub, key)) { await sub.unsubscribe(); sub = null; }  // the server key changed
      sub = sub || await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: key });
      const j = sub.toJSON();
      const r = await post(`${PUSH_BASE}/push/`, { endpoint: j.endpoint, p256dh: j.keys.p256dh, auth: j.keys.auth });
      if (r.ok) localStorage.setItem(PUSH, "1");
    } catch (e) { localStorage.removeItem(PUSH); }
  }
  async function pushOff() {
    localStorage.removeItem(PUSH);
    const reg = await swReady;
    const sub = reg && await reg.pushManager.getSubscription();
    if (!sub) return;
    // Off on this device first (nothing more is shown here), then said to the server in a request
    // that outlives the page: signing out on a slow connection used to do neither in time.
    const body = new URLSearchParams({ endpoint: sub.endpoint, off: "1" });
    await sub.unsubscribe().catch(() => {});
    await fetch(`${PUSH_BASE}/push/`, { method: "POST", body, keepalive: true, credentials: "same-origin",
                                        headers: { "X-CSRFToken": csrf(), "X-Requested-With": "fetch" } }).catch(() => {});
  }
  const pushing = () => pushable && localStorage.getItem(PUSH) === "1" && N.permission() === "granted";
  if (pushable) {
    pushOn();  // keeps the server's copy current (new login on this device, restored backup, new key)
    navigator.serviceWorker.addEventListener("message", (e) => { if (e.data && e.data.type === "simex-push") poll(); });
    // Signing out stops this device's notifications (a shared phone or laptop must not show the
    // last team's mail); signing in again turns them back on.
    // (Switching login, form[data-switch], keeps them: the server moves them to the new login.)
    for (const out of document.querySelectorAll('form[action="/logout/"]')) out.addEventListener("submit", (e) => {
      if (out.dataset.done) return;
      e.preventDefault();
      out.dataset.done = "1";
      Promise.race([pushOff().catch(() => {}), new Promise((r) => setTimeout(r, 2000))]).then(() => out.submit());
    });
  }

  // iPhone/iPad in Safari: notifications only work from the home-screen app, so say how to add it.
  const install = $("#gm-install");
  const ios = /iPad|iPhone|iPod/.test(navigator.userAgent) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
  const standalone = navigator.standalone || matchMedia("(display-mode: standalone)").matches;
  if (install && CFG.vapid && alertsHere && ios && !standalone && localStorage.getItem("simex-install-asked") !== "1") {
    install.hidden = false;
    $("[data-install-ok]", install).onclick = () => { localStorage.setItem("simex-install-asked", "1"); install.hidden = true; };
  }

  // Ask once for desktop notifications (it needs a click), unless muted or already decided.
  const banner = $("#gm-alerts");
  function paintBanner() {
    if (!banner) return;
    banner.hidden = !alertsHere || !N.enabled() || N.permission() !== "default" || localStorage.getItem("simex-alerts-asked") === "1";
  }
  if (banner) {
    $("[data-alerts-on]", banner).onclick = async () => {
      await N.ask(); N.beep(); localStorage.setItem("simex-alerts-asked", "1"); paintBanner(); pushOn();
    };
    $("[data-alerts-later]", banner).onclick = () => { localStorage.setItem("simex-alerts-asked", "1"); paintBanner(); };
    paintBanner();
  }

  // The device setup page after a QR sign-in: the one step this device still needs.
  const setup = $("[data-setup]");
  if (setup) {
    [banner, install].forEach((el) => { if (el) el.hidden = true; });  // this page says it instead
    const paintSetup = () => {
      const p = N.permission();
      const step = ios && !standalone ? "install" : p === "unsupported" ? "nonotify" : p === "denied" ? "blocked"
        : p === "granted" && N.enabled() ? "done" : "alerts";
      $$("[data-step]", setup).forEach((el) => { el.hidden = el.dataset.step !== step; });
      // The home-screen app starts at the page it was added from (or the manifest's start): make
      // that this person's sign-in link, as an iPhone's app doesn't share Safari's sign-in.
      if (step === "install") history.replaceState(null, "", setup.dataset.appUrl);
    };
    $("[data-setup-alerts]", setup).onclick = async () => {
      N.setEnabled(true); paintSound();
      await N.ask(); N.beep(); localStorage.setItem("simex-alerts-asked", "1"); pushOn(); paintSetup();
    };
    paintSetup();
  }

  // The simulation clock (ops/simclock.py): ticks from the time the server gave and its speed;
  // each poll brings it back in line (ExCon may set it, change its speed or turn it off).
  const simEl = $("[data-simclock]");
  const simCfg = document.getElementById("simex-clock");
  let sim = simCfg ? JSON.parse(simCfg.textContent) : null, simT0 = Date.now();
  function simTick() {
    if (!simEl || !sim) return;
    const tz = sim.tz, at = new Date(sim.sim + (Date.now() - simT0) * sim.rate);
    const part = (o) => new Intl.DateTimeFormat("en-GB", { timeZone: tz, ...o }).format(at);
    $("[data-sim-mon]", simEl).textContent = part({ month: "short" });
    $("[data-sim-day]", simEl).textContent = part({ day: "numeric" });
    $("[data-sim-time]", simEl).textContent = part({ hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
    $("[data-sim-date]", simEl).textContent = part({ weekday: "short", day: "numeric", month: "short", year: "numeric" }).replace(/,/g, "");
    const real = $("[data-real-time]", simEl);
    if (real) {
      const now = new Date(), r = (o) => new Intl.DateTimeFormat("en-GB", { timeZone: tz, ...o }).format(now);
      real.textContent = r({ hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
      $("[data-real-date]", simEl).textContent = r({ weekday: "short", day: "numeric", month: "short" }).replace(/,/g, "");
    }
  }
  function simSync(c) {
    if (!simEl) return;
    simEl.hidden = !c;
    if (c) { sim = c; simT0 = Date.now(); simTick(); }
  }
  if (simEl) { simTick(); setInterval(simTick, 1000); }

  // SimexOS Calendar (ops/calendar.py poll_info): the drawer's Calendar badge, and a toast with the alert
  // sound for an event about to start, once per event (and change) on this device.
  const CAL_SEEN = "simex-cal-reminded";
  function calSync(c) {
    $$('[data-app="calendar"] .sx-app-ic, [data-app="viewed_cal"] .sx-app-ic').forEach((ic) => {
      let b = $(".sx-app-n", ic);
      if (!b) { b = document.createElement("span"); b.className = "sx-app-n"; ic.appendChild(b); }
      b.hidden = !c.badge;
      b.textContent = c.badge || "";
      b.setAttribute("aria-label", `${c.invites} invitation${c.invites === 1 ? "" : "s"} to answer, ${c.badge - c.invites} event${c.badge - c.invites === 1 ? "" : "s"} starting soon`);
    });
    let seen = [];
    try { seen = JSON.parse(localStorage.getItem(CAL_SEEN) || "[]"); } catch (e) { seen = []; }
    const fresh = (c.soon || []).filter((s) => !seen.includes(s.key));
    if (!fresh.length) return;
    localStorage.setItem(CAL_SEEN, JSON.stringify(seen.concat(fresh.map((s) => s.key)).slice(-200)));
    const s = fresh[0];
    snack(`${s.title}${s.body ? " · " + s.body : ""}`, { label: "Open", run: () => { location.href = s.url; } }, true);
    if (!CFG.readonly) N.alert({ title: s.title, body: s.body, url: `${location.origin}${s.url}`, tag: `cal-${s.key}`,
                                 flashText: s.title, desktop: !pushing() });
  }
  // The side bar's Upcoming: shown or folded, this browser's choice.
  const up = $("[data-upcoming]");
  if (up) {
    const UP = "simex-upcoming-off", list = $("[data-upcoming-list]", up), btn = $("[data-upcoming-toggle]", up);
    const paint = () => { const off = localStorage.getItem(UP) === "1"; list.hidden = off; btn.setAttribute("aria-expanded", off ? "false" : "true"); up.classList.toggle("off", off); };
    btn.addEventListener("click", () => { localStorage.setItem(UP, localStorage.getItem(UP) === "1" ? "0" : "1"); paint(); });
    paint();
  }

  const seenKey = `simex-latest:${BASE}`;
  let latest = localStorage.getItem(seenKey) === null ? null : Number(localStorage.getItem(seenKey));
  let pollSignedOut = 0, pollHash = "";
  async function poll() {
    try {
      const q = latest === null ? "" : `?since=${latest}${pollHash ? `&h=${pollHash}` : ""}`;
      const r = await fetch(`${BASE}/poll/${q}`, { credentials: "same-origin", headers: { "X-Requested-With": "fetch" } });
      // Twice running: one such answer can be a request that was on its way while another tab
      // changed login (the old session had just ended), and the next one is fine.
      if (signedOut(r)) { pollSignedOut += 1; if (pollSignedOut === 2) signInAgain(); return; }
      pollSignedOut = 0;
      if (r.status === 204) return true;  // nothing changed since the last answer (h): no body
      if (!r.ok) return false;
      const j = await r.json();
      pollHash = j.h || "";
      if ("clock" in j) simSync(j.clock);
      const n = j.unread;
      $$("[data-unread-count]").forEach((el) => el.textContent = n ? n : "");
      const inboxLink = $('[data-folder="inbox"]'); if (inboxLink) inboxLink.classList.toggle("bold", n > 0);
      if (j.me_unread !== undefined) {  // a member's tab bar: the team inbox and their own mailbox
        // As the page first shows them: on every tab but the mailbox's own (Calendar and Drive too).
        const open = (el) => { const tab = el.closest("a"); return tab && tab.classList.contains("on"); };
        $$("[data-tab-me]").forEach((el) => el.textContent = j.me_unread && !open(el) ? j.me_unread : "");
        $$("[data-tab-teambox]").forEach((el) => el.textContent = j.team_unread && !open(el) ? j.team_unread : "");
      }
      if (j.dn) dn.update(j.dn);  // the persona desk's bell
      if (j.cal) calSync(j.cal);  // SimexOS Calendar: events about to start, invitations to answer
      if (j.desk_unread !== undefined) {  // the persona desk's tab bar
        $$("[data-tab-desk]").forEach((el) => el.textContent = j.desk_unread && !BASE.startsWith("/inbox/desk") ? j.desk_unread : "");
      }
            if (j.mail_unread !== undefined) {  // a team leader's tab bar
        $$("[data-tab-mail]").forEach((el) => el.textContent = j.mail_unread ? j.mail_unread : "");
        $$("[data-tab-team]").forEach((el) => el.textContent = j.team_new && !BASE.endsWith("/team") ? j.team_new : "");
      }
      N.title(n);
      N.favicon(n, "#0b57d0");
      let badge = j.mail_unread !== undefined ? j.mail_unread : n;  // a leader's badge: their own mail
      if (window.simexBadge) badge = window.simexBadge(`${PUSH_BASE}/`, badge);  // the one SimexOS app: every app's
      if (alertsHere && navigator.setAppBadge) (badge ? navigator.setAppBadge(badge) : navigator.clearAppBadge()).catch(() => {});
      const fresh = latest !== null ? (j.new || []).filter((m) => m.id > latest) : [];
      if (fresh.length) {
        const m = fresh[0];
        const more = fresh.length > 1 ? ` (+${fresh.length - 1} more)` : "";
        const url = m.url || `${BASE}/t/${m.thread}/`;  // mail to a member personally opens in My mail
        snack(`New message from ${m.from}: ${m.subject}${more}`, { label: "Open", run: () => { location.href = url; } }, true);
        if (!CFG.readonly) {
          N.alert({ title: `${m.from}${more}`, body: m.subject, url: `${location.origin}${url}`, tag: `mail-${m.id}`,
                    flashText: `New message from ${m.from}`, desktop: !pushing() });
        }
        if (!m.other && CFG.folder === "inbox" && bulk && !$$('input[name="threads"]:checked').length && !(dock() && dock().busy())) {
          setTimeout(() => {  // show the new row; the alert comes back after the reload
            if ($$('input[name="threads"]:checked').length || (dock() && dock().busy()) || $("[data-composer] [data-rte]:focus")) return;
            sessionStorage.setItem("simex-snack-new", JSON.stringify({ text: `New message from ${m.from}: ${m.subject}${more}`, url }));
            location.reload();
          }, 4000);
        }
      }
      latest = latest !== null && j.latest < latest ? j.latest : Math.max(latest ?? 0, j.latest);  // lower: the data was restored
      localStorage.setItem(seenKey, String(latest));
      return true;
    } catch (e) { return false; /* offline: try again next time */ }
  }
  // How often (PRODUCT-486): every 10 s while the page is in view on a good connection; less often
  // hidden (pushes say when mail comes, if the device gets them), on a slow or data-saving
  // connection or in light mode, and backing off while the server can't be reached.
  let pollFails = 0, pollTimer = null;
  const slowNet = () => { const c = navigator.connection; return !!(c && (c.saveData || /(^|-)2g$/.test(c.effectiveType || ""))); };
  const pollEvery = () => {
    let ms = CFG.light || slowNet() ? 30000 : 10000;
    if (document.hidden) ms = pushing() ? 120000 : Math.max(ms, 30000);
    if (pollFails) ms = Math.min(300000, ms * 2 ** Math.min(pollFails, 5));
    return ms;
  };
  async function pollLoop() {
    clearTimeout(pollTimer);
    const t0 = Date.now();
    const ok = await poll();
    pollFails = ok === false ? pollFails + 1 : 0;
    if (ok !== false && Date.now() - t0 > 4000) pollFails = Math.max(pollFails, 1);  // a slow answer: back off a step
    pollTimer = setTimeout(pollLoop, pollEvery());
  }
  pollLoop();
  document.addEventListener("visibilitychange", () => { if (!document.hidden) { pollFails = 0; pollLoop(); } });
  window.addEventListener("online", () => { pollFails = 0; pollLoop(); });

  const fresh = sessionStorage.getItem("simex-snack-new");
  if (fresh) {
    sessionStorage.removeItem("simex-snack-new");
    const f = JSON.parse(fresh);
    snack(f.text, { label: "Open", run: () => { location.href = f.url; } }, true);
  }
  const pending = sessionStorage.getItem("simex-snack");
  if (pending) { sessionStorage.removeItem("simex-snack"); snack(pending); }
})();

// The persona desk's list: three chips a row, in their order of importance (mail.css), the rest
// counted in a "+n" chip that names them; all of it is inside the conversation.
(function () {
  "use strict";
  const KEEP = 3;
  document.querySelectorAll(".gm-chips").forEach((box) => {
    const chips = Array.from(box.children).map((el, i) => ({ el, i, o: Number(getComputedStyle(el).order) || 0 }))
      .sort((a, b) => a.o - b.o || a.i - b.i);
    if (chips.length <= KEEP) return;
    const off = chips.slice(KEEP);
    off.forEach((c) => c.el.setAttribute("data-chip-off", ""));
    const more = document.createElement("span");
    more.className = "gm-label gm-more";
    more.textContent = "+" + off.length;
    more.title = off.map((c) => c.el.textContent.trim().replace(/\s+/g, " ")).join(" · ");
    more.setAttribute("aria-label", off.length + " more: " + more.title);
    box.appendChild(more);
  });
})();

// The tab bar under the top bar (the desk's, a leader's, a member's): tabs that don't fit go into
// a "More" menu at its end, so none is cut off; the open tab always stays in the bar.
(function () {
  "use strict";
  const nav = document.querySelector(".gm-tabs");
  if (!nav) return;
  const orig = Array.from(nav.querySelectorAll(":scope > a"));
  const last = nav.querySelector(":scope > .gm-chat-tab");
  const more = document.createElement("details");
  more.className = "gm-tabs-more";
  more.innerHTML = '<summary aria-label="More tabs">More</summary><div class="gm-tabs-menu"></div>';
  const menu = more.lastChild;
  nav.classList.add("fitted");
  function fit() {
    more.open = false;
    orig.forEach((a) => nav.insertBefore(a, last));
    more.remove();
    if (nav.scrollWidth <= nav.clientWidth + 1) return;
    nav.insertBefore(more, last);
    for (let i = orig.length - 1; i > 0 && nav.scrollWidth > nav.clientWidth + 1; i--) {
      if (!orig[i].classList.contains("on")) menu.insertBefore(orig[i], menu.firstChild);
    }
    more.classList.toggle("has-new", !!menu.querySelector(".gm-tab-n:not(:empty)"));
  }
  let t = 0;
  window.addEventListener("resize", () => { clearTimeout(t); t = setTimeout(fit, 80); });
  document.addEventListener("click", (e) => { if (!more.contains(e.target)) more.open = false; });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && more.open) { more.open = false; more.firstChild.focus(); } });
  fit();
  if (document.fonts && document.fonts.ready) document.fonts.ready.then(fit);
})();
