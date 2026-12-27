/* SimexOS Assistant (templates/ops/assistant/app.html, views_assistant.py): the chat list, a chat's
   questions and answers, asking (with files), the answer as it streams (polled), Stop, the documents
   it wrote (Word, Markdown, Save to Drive). The answers' HTML comes cleaned from the server. */
(function () {
  "use strict";
  const root = document.querySelector("[data-as]");
  if (!root) return;
  const cfg = JSON.parse(document.getElementById("as-config").textContent);
  const $ = (s, el) => (el || root).querySelector(s);
  const csrf = () => (document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/) || [])[1] ||
    (document.querySelector('meta[name="csrf-token"]') || {}).content || "";
  const H = () => ({ "X-CSRFToken": csrf(), "X-Requested-With": "fetch" });
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const log = $("[data-log]"), hello = $("[data-hello]"), text = $("[data-text]"), list = $("[data-chats]");
  const send = $("[data-send]"), stopBtn = $("[data-stop]"), fileIn = $("[data-file]"), attached = $("[data-attached]");
  const fromPath = () => { const m = location.pathname.match(/\/assistant\/c\/(\d+)\//); return m ? +m[1] : null; };
  let chatId = cfg.chat || fromPath(), files = [], running = null, timer = null, chats = [];

  async function get(url) {
    const r = await fetch(url, { headers: H(), credentials: "same-origin" });
    const j = await r.json().catch(() => ({ error: "Something went wrong." }));
    if (!r.ok) throw new Error(j.error || "Something went wrong.");
    return j;
  }
  async function post(url, body) {
    const r = await fetch(url, { method: "POST", body: body || new FormData(), headers: H(), credentials: "same-origin" });
    const j = await r.json().catch(() => ({ error: "Something went wrong." }));
    if (!r.ok) throw new Error(j.error || "Something went wrong.");
    return j;
  }
  function snack(msg) {
    const s = $("[data-snack]");
    s.textContent = msg; s.hidden = false;
    clearTimeout(snack.t); snack.t = setTimeout(() => { s.hidden = true; }, 3500);
  }
  const bottom = () => { log.scrollTop = log.scrollHeight; };
  const nearBottom = () => log.scrollHeight - log.scrollTop - log.clientHeight < 120;

  // --- the chat list ---
  async function loadChats() {
    try {
      const j = await get("/assistant/chats/");
      chats = j.chats;
      offState(j.off, j.left);
      drawChats();
    } catch (e) { list.innerHTML = `<li class="as-empty">${esc(e.message)}</li>`; }
  }
  function drawChats() {
    if (!chats.length) { list.innerHTML = '<li class="as-empty">Your chats will be here.</li>'; return; }
    let day = "", html = "";
    for (const c of chats) {
      if (c.at.day !== day) { day = c.at.day; html += `<li class="as-day">${esc(day)}</li>`; }
      html += `<li><a href="/assistant/c/${c.id}/" data-chat="${c.id}" class="${c.id === chatId ? "on" : ""}">${esc(c.title)}</a></li>`;
    }
    list.innerHTML = html;
  }
  function offState(off, left) {
    const o = $("[data-off]");
    o.hidden = !off; o.textContent = off || "";
    send.disabled = !!off;
    const l = $("[data-left]");
    if (l) l.textContent = left != null ? ` ${left} question${left === 1 ? "" : "s"} left today.` : "";
  }

  // --- a chat ---
  function turnHtml(t) {
    let q = `<div class="as-q"><div class="as-bubble">${esc(t.question)}`;
    if (t.files.length) q += `<div class="as-qfiles">${t.files.map((f) => `<a class="as-chip" href="/assistant/file/${f.id}/">${esc(f.name)}</a>`).join("")}</div>`;
    q += `</div><small class="as-muted">${esc(t.at.t)}</small></div>`;
    return q + `<div class="as-a" data-turn="${t.id}">${answerHtml(t)}</div>`;
  }
  function answerHtml(t) {
    let h = "";
    if (t.trace.length) {
      const steps = `<div class="as-steps">${t.trace.map((s) => `<span>${esc(s.label)}${s.detail ? ": " + esc(s.detail) : ""}</span>`).join("")}</div>`;
      h += t.status === "running" ? steps : `<details class="as-steps-d"><summary>${esc(summary(t.trace))}</summary>${steps}</details>`;
    }
    if (t.html) h += `<div class="as-md">${t.html}</div>`;
    else if (t.status === "running") h += `<div class="as-thinking">${t.trace.length ? "Working on it" : "Thinking"}</div>`;
    for (const d of t.documents) {
      const saved = (t.saved || []).some((s) => s.doc === d.id);
      h += `<div class="as-doc" data-doc="${d.id}"><div class="as-doc-head"><b>${esc(d.title)}</b>` +
        (t.status === "running" ? "" :
          `<a class="as-pill" href="/assistant/turn/${t.id}/doc/${d.id}/">Word</a>` +
          `<a class="as-pill" href="/assistant/turn/${t.id}/doc/${d.id}/?format=md">Markdown</a>` +
          `<button type="button" class="as-pill" data-copy-doc>Copy</button>` +
          (cfg.drive ? `<button type="button" class="as-pill${saved ? "" : " primary"}" data-drive>${saved ? "Saved to Drive" : "Save to Drive"}</button>` : "") +
          `<button type="button" class="as-pill" data-expand>Show all</button>`) +
        `</div><div class="as-md as-doc-body">${d.html}</div></div>`;
    }
    if (t.sources.length) {
      // Those that open (a page, a mail, a Drive file) first; the kind of each in a word.
      const word = (s) => ({ page: "web", upload: "file", drive: "drive", doc: "library", mail: "mail", mailfile: "file" }[s.kind] || (s.url ? "web" : ""));
      const srcs = t.sources.filter((s) => s.url).concat(t.sources.filter((s) => !s.url));
      h += `<div class="as-sources">${srcs.map((s) => s.url
        ? `<a class="as-chip" data-src href="${esc(s.url)}" target="_blank" rel="noopener" title="${esc(s.title)}"><b>${esc(word(s))}</b><span>${esc(s.title)}</span></a>`
        : `<span class="as-chip" title="${esc(s.title)}"><b>${esc(word(s))}</b><span>${esc(s.title)}</span></span>`).join("")}</div>`;
    }
    if (t.status === "failed") h += `<p class="as-err">${esc(t.error || "Something went wrong.")} </p>`;
    if (t.status === "stopped") h += `<p class="as-muted as-err" style="color:#646b75">Stopped.</p>`;
    if (t.status !== "running" && t.answer) h += `<div class="as-acts"><button type="button" data-copy>Copy</button>` +
      `<button type="button" data-rate="1" aria-pressed="${t.rating > 0}" title="This answer helped">Helpful</button>` +
      `<button type="button" data-rate="-1" aria-pressed="${t.rating < 0}" title="This answer was wrong or no use">Not helpful</button></div>`;
    return h;
  }
  function summary(trace) {  // "Searched the web twice, read 2 sources and wrote a document"
    const n = (k) => trace.filter((s) => s.tool === k).length;
    const times = (x) => (x === 1 ? "" : x === 2 ? " twice" : ` ${x} times`);
    const bits = [];
    if (n("search_web")) bits.push("searched the web" + times(n("search_web")));
    if (n("search_files")) bits.push("searched files" + times(n("search_files")));
    if (n("search_mail")) bits.push("searched mail" + times(n("search_mail")));
    if (n("read")) bits.push(`read ${n("read")} source${n("read") === 1 ? "" : "s"}`);
    if (n("write_document")) bits.push(n("write_document") === 1 ? "wrote a document" : `wrote ${n("write_document")} documents`);
    const s = bits.length > 1 ? bits.slice(0, -1).join(", ") + " and " + bits[bits.length - 1] : bits[0] || "";
    return s.charAt(0).toUpperCase() + s.slice(1);
  }
  function links(el) { el.querySelectorAll(".as-md a[href^='http']").forEach((a) => { a.target = "_blank"; a.rel = "noopener"; }); }

  async function openChat(id, push) {
    stopPolling();
    chatId = id;
    drawChats();
    closeSide();
    if (push) history.pushState({ chat: id }, "", id ? `/assistant/c/${id}/` : "/assistant/");
    if (!id) { showNew(); return; }
    try {
      const j = await get(`/assistant/chat/${id}/`);
      showHead(j.chat.title);
      hello.hidden = true;
      log.querySelectorAll(".as-q, .as-a").forEach((n) => n.remove());
      log.insertAdjacentHTML("beforeend", j.chat.turns.map(turnHtml).join(""));
      links(log);
      bottom();
      const r = j.chat.turns.find((t) => t.status === "running");
      if (r) poll(r.id);
    } catch (e) { snack(e.message); showNew(); }
  }
  function showNew() {
    chatId = null;
    $("[data-head]").hidden = true;
    log.querySelectorAll(".as-q, .as-a").forEach((n) => n.remove());
    hello.hidden = false;
    text.focus();
  }
  function showHead(title) { $("[data-head]").hidden = false; $("[data-title]").textContent = title; document.title = `${title} - SimexOS Assistant`; }

  // --- asking ---
  async function ask() {
    const q = text.value.trim();
    if ((!q && !files.length) || running) return;
    const fd = new FormData();
    fd.append("question", q);
    if (chatId) fd.append("chat", chatId);
    for (const f of files) fd.append("files", f);
    send.disabled = true;
    try {
      const j = await post("/assistant/ask/", fd);
      text.value = ""; files = []; drawFiles(); grow();
      if (j.new) { chatId = j.chat.id; history.pushState({ chat: chatId }, "", `/assistant/c/${chatId}/`); }
      showHead(j.chat.title);
      hello.hidden = true;
      log.insertAdjacentHTML("beforeend", turnHtml(j.turn));
      bottom();
      if (j.turn.status === "running") poll(j.turn.id); else loadChats();
      if (j.new) loadChats();
    } catch (e) { snack(navigator.onLine === false ? "You're offline: ask again once you're back online." : e.message); send.disabled = false; }
  }
  function poll(tid) {
    running = tid;
    send.hidden = true; stopBtn.hidden = false;
    const tick = async () => {
      if (running !== tid) return;
      let t;
      try { t = (await get(`/assistant/turn/${tid}/`)).turn; } catch (e) { timer = setTimeout(tick, 4000); return; }
      const el = log.querySelector(`[data-turn="${tid}"]`);
      const stick = nearBottom();
      if (el) { el.innerHTML = answerHtml(t); links(el); }
      if (stick) bottom();
      if (t.status === "running") timer = setTimeout(tick, document.hidden ? 4000 : 900);
      else { stopPolling(); loadChats(); }
    };
    timer = setTimeout(tick, 600);
  }
  function stopPolling() {
    clearTimeout(timer); running = null;
    send.hidden = false; stopBtn.hidden = true; send.disabled = !!$("[data-off]").textContent;
  }

  // --- files ---
  function drawFiles() {
    attached.innerHTML = files.map((f, i) => `<span class="as-chip">${esc(f.name)}<button type="button" data-unfile="${i}" aria-label="Remove">×</button></span>`).join("");
  }
  function addFiles(list) {
    for (const f of list) {
      if (files.length >= cfg.maxFiles) { snack(`${cfg.maxFiles} files at most.`); break; }
      if (f.size > cfg.maxMb * 1024 * 1024) { snack(`“${f.name}” is over ${cfg.maxMb} MB.`); continue; }
      files.push(f);
    }
    drawFiles();
  }
  if (fileIn) fileIn.addEventListener("change", () => { addFiles(fileIn.files); fileIn.value = ""; });
  root.addEventListener("dragover", (e) => { if (cfg.files) e.preventDefault(); });
  root.addEventListener("drop", (e) => { if (!cfg.files) return; e.preventDefault(); addFiles(e.dataTransfer.files); });
  text.addEventListener("paste", (e) => {
    const fl = [...(e.clipboardData || {}).files || []];
    if (fl.length && cfg.files) { e.preventDefault(); addFiles(fl); }
  });

  // --- the composer ---
  function grow() { text.style.height = "auto"; text.style.height = Math.min(text.scrollHeight, 220) + "px"; }
  text.addEventListener("input", grow);
  text.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing && !matchMedia("(pointer: coarse)").matches) { e.preventDefault(); ask(); }
  });
  $("[data-compose]").addEventListener("submit", (e) => { e.preventDefault(); ask(); });
  stopBtn.addEventListener("click", async () => { if (running) { try { await post(`/assistant/turn/${running}/stop/`); } catch (e) { snack(e.message); } } });

  // What the person does with an answer (opens a source, copies, rates), for ExCon's figures: told to
  // the server without waiting, and never in the way of the click.
  function tell(tid, kind, data) {
    if (!tid) return;
    const fd = new FormData();
    fd.append("kind", kind);
    for (const k in data || {}) fd.append(k, data[k]);
    fetch(`/assistant/turn/${tid}/event/`, { method: "POST", body: fd, headers: H(), credentials: "same-origin", keepalive: true }).catch(() => null);
  }
  const opened = (e) => {  // a source chip or a link in the answer's text (a middle click too)
    const a = e.target.closest && e.target.closest("[data-turn] a[href^='http']");
    if (!a || a.closest(".as-doc-head")) return;
    tell(a.closest("[data-turn]").dataset.turn, "source", { url: a.href, title: ((a.querySelector("span") || a).textContent || "").replace(/^web/, "").trim().slice(0, 200), where: a.matches("[data-src]") ? "chip" : "text" });
  };
  root.addEventListener("click", opened, true);
  root.addEventListener("auxclick", (e) => { if (e.button === 1) opened(e); }, true);

  // --- clicks ---
  root.addEventListener("click", async (e) => {
    const a = e.target.closest("[data-chat]");
    if (a) { e.preventDefault(); openChat(+a.dataset.chat, true); return; }
    const idea = e.target.closest("[data-idea]");
    if (idea) { text.value = idea.dataset.idea; grow(); text.focus(); return; }
    const un = e.target.closest("[data-unfile]");
    if (un) { files.splice(+un.dataset.unfile, 1); drawFiles(); return; }
    if (e.target.closest("[data-new]")) { history.pushState({}, "", "/assistant/"); openChat(null); return; }
    if (e.target.closest("[data-menu]")) { $("[data-side]").classList.add("open"); $("[data-scrim]").hidden = false; return; }
    if (e.target.closest("[data-scrim]")) { closeSide(); return; }
    const turnEl = e.target.closest("[data-turn]");
    if (e.target.closest("[data-copy]") && turnEl) { copy(turnEl.querySelector(".as-md")); tell(turnEl.dataset.turn, "copy", { what: "answer" }); return; }
    const rate = e.target.closest("[data-rate]");
    if (rate && turnEl) {
      const on = rate.getAttribute("aria-pressed") === "true";
      turnEl.querySelectorAll("[data-rate]").forEach((b) => b.setAttribute("aria-pressed", "false"));
      rate.setAttribute("aria-pressed", String(!on));
      tell(turnEl.dataset.turn, "rate", { value: on ? 0 : rate.dataset.rate });
      return;
    }
    const docEl = e.target.closest("[data-doc]");
    if (docEl && e.target.closest("[data-copy-doc]")) { copy(docEl.querySelector(".as-doc-body")); if (turnEl) tell(turnEl.dataset.turn, "copy", { what: "doc", doc: docEl.dataset.doc }); return; }
    if (docEl && e.target.closest("[data-expand]")) { docEl.classList.toggle("open"); e.target.textContent = docEl.classList.contains("open") ? "Show less" : "Show all"; return; }
    const dr = e.target.closest("[data-drive]");
    if (dr && docEl && turnEl) {
      dr.disabled = true;
      try {
        const j = await post(`/assistant/turn/${turnEl.dataset.turn}/doc/${docEl.dataset.doc}/drive/`);
        dr.textContent = "Saved to Drive"; dr.classList.remove("primary");
        snack(`Saved to your team's Drive as “${j.name}”${j.new ? "" : " (a new version)"}.`);
      } catch (err) { snack(err.message); }
      dr.disabled = false;
      return;
    }
    if (e.target.closest("[data-rename]") && chatId) {
      const c = chats.find((x) => x.id === chatId);
      const title = prompt("Rename the chat", c ? c.title : $("[data-title]").textContent);
      if (!title) return;
      const fd = new FormData(); fd.append("title", title);
      try { const j = await post(`/assistant/chat/${chatId}/rename/`, fd); showHead(j.chat.title); loadChats(); } catch (err) { snack(err.message); }
      return;
    }
    if (e.target.closest("[data-delete]") && chatId) {
      if (!confirm("Delete this chat? It goes from your list. ExCon can still read it.")) return;
      try { await post(`/assistant/chat/${chatId}/delete/`); history.pushState({}, "", "/assistant/"); openChat(null); loadChats(); } catch (err) { snack(err.message); }
    }
  });
  function closeSide() { $("[data-side]").classList.remove("open"); $("[data-scrim]").hidden = true; }
  async function copy(el) {
    if (!el) return;
    try {
      const html = el.innerHTML, plain = el.innerText;
      if (window.ClipboardItem) {
        await navigator.clipboard.write([new ClipboardItem({ "text/html": new Blob([html], { type: "text/html" }), "text/plain": new Blob([plain], { type: "text/plain" }) })]);
      } else await navigator.clipboard.writeText(plain);
      snack("Copied.");
    } catch (e) { snack("Couldn't copy: select the text instead."); }
  }
  window.addEventListener("popstate", () => {
    const m = location.pathname.match(/\/assistant\/c\/(\d+)\//);
    openChat(m ? +m[1] : null);
  });

  // --- offline (templates/ops/assistant/sw.js): the page and the chats as last fetched, per login ---
  const net = $("[data-net]");
  const paintNet = () => { if (net) net.hidden = navigator.onLine !== false; };
  window.addEventListener("online", () => { paintNet(); loadChats(); });
  window.addEventListener("offline", paintNet);
  paintNet();
  if ("serviceWorker" in navigator && cfg.sw) {
    navigator.serviceWorker.register(cfg.sw, { scope: "/assistant/" }).then((reg) => {
      const w = navigator.serviceWorker.controller || reg.active || reg.waiting || reg.installing;
      if (w) w.postMessage({ type: "hello", uid: cfg.uid, offline: !!cfg.offline });
    }).catch(() => null);
  }
  // Messages still to go in Mail's Outbox or Messenger's on this device (written offline).
  const waitingIn = (name) => new Promise((resolve) => {
    if (!window.indexedDB || !indexedDB.databases) { resolve(0); return; }
    indexedDB.databases().then((list) => {
      if (!list.some((d) => d.name === name)) { resolve(0); return; }
      const r = indexedDB.open(name);
      r.onsuccess = () => { const d = r.result; if (!d.objectStoreNames.contains("outbox")) { d.close(); resolve(0); return; }
        const q = d.transaction("outbox").objectStore("outbox").getAll();
        q.onsuccess = () => { d.close(); resolve(q.result.filter((i) => !i.kind || i.kind === "send" || i.kind === "draft").length); };
        q.onerror = () => { d.close(); resolve(0); }; };
      r.onerror = () => resolve(0);
    }).catch(() => resolve(0));
  });
  // Signing out (or switching login) wipes this device's copies of every app: the Assistant's, Mail's, Messenger's.
  document.addEventListener("submit", async (e) => {
    const out = e.target;
    if (!out.matches || !out.matches('form[action="/logout/"], form[data-switch]') || out.dataset.offlineDone) return;
    e.preventDefault(); e.stopImmediatePropagation();
    // Asked first, as Mail and Messenger do, if messages written offline there still wait to be sent.
    const waiting = await waitingIn("simex-mail-offline") + await waitingIn("simex-chat-offline");
    if (waiting && !confirm(`${waiting} message${waiting === 1 ? "" : "s"} on this device (Mail's Outbox, Messenger) ${waiting === 1 ? "hasn't" : "haven't"} been sent yet. ${out.dataset.switch !== undefined ? "Switch login" : "Sign out"} anyway? ${waiting === 1 ? "It" : "They"} will be deleted from this device.`)) return;
    await Promise.race([(async () => {
      const reg = "serviceWorker" in navigator ? await navigator.serviceWorker.getRegistration("/assistant/") : null;
      if (reg && reg.active) reg.active.postMessage({ type: "clear" });
      for (const k of await caches.keys()) if (/^simex-(assistant|mail|chat)-pages/.test(k)) await caches.delete(k);
      for (const name of ["simex-mail-offline", "simex-chat-offline"]) await new Promise((r) => { const d = indexedDB.deleteDatabase(name); d.onsuccess = d.onerror = d.onblocked = r; });
    })().catch(() => null), new Promise((r) => setTimeout(r, 2500))]);
    out.dataset.offlineDone = "1";
    out.requestSubmit ? out.requestSubmit() : out.submit();
  }, true);

  loadChats();
  if (chatId) openChat(chatId); else text.focus();
})();
