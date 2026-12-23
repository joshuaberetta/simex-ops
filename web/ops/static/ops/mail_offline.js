// SimexOS Mail offline (with the service worker, templates/ops/mail/sw.js): the Outbox, kept on this
// device in IndexedDB, of what was written or done without a connection (messages, drafts, stars,
// archive, labels... and conversations read offline), sent in order as soon as the connection is
// back (each message once: the server knows a compose session's key, views_inbox._already_sent);
// the bar saying the page is the copy on this device; saving ahead the newest conversations of a
// list; and clearing it all on sign-out. Loaded before mail.js, which uses window.SimexOffline.
(function () {
  "use strict";
  const CFG = JSON.parse(document.getElementById("simex-config").textContent);
  const on = !!CFG.offline && !!CFG.uid && "serviceWorker" in navigator && "indexedDB" in window;
  const $ = (s, el = document) => el.querySelector(s);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const html = document.documentElement;
  const copyAt = html.dataset.offlineCopy;  // set by the service worker on a page from the device
  const why = html.dataset.offlineWhy || "";  // "offline" | "slow" | "none" (no copy saved)
  const api = { on, isCopy: copyAt !== undefined, why, snack: null, open: null };
  window.SimexOffline = api;

  // --- the Outbox (IndexedDB) ---------------------------------------------------------------------
  const DB = "simex-mail-offline", STORE = "outbox";
  let dbp = null;
  function db() {
    if (!dbp) dbp = new Promise((resolve, reject) => {
      const r = indexedDB.open(DB, 1);
      r.onupgradeneeded = () => r.result.createObjectStore(STORE, { keyPath: "id", autoIncrement: true });
      r.onsuccess = () => resolve(r.result);
      r.onerror = () => reject(r.error);
    });
    return dbp;
  }
  async function tx(mode, fn) {
    const d = await db();
    return new Promise((resolve, reject) => {
      const t = d.transaction(STORE, mode), s = t.objectStore(STORE);
      let out;
      Promise.resolve(fn(s)).then((v) => { out = v; });
      t.oncomplete = () => resolve(out);
      t.onerror = t.onabort = () => reject(t.error);
    });
  }
  const req = (r) => new Promise((resolve, reject) => { r.onsuccess = () => resolve(r.result); r.onerror = () => reject(r.error); });
  async function all() {
    if (!on) return [];
    const items = await tx("readonly", (s) => req(s.getAll()));
    return items.filter((i) => i.uid === CFG.uid).sort((a, b) => a.id - b.id);
  }
  const put = (item) => tx("readwrite", (s) => req(s.put(item)));
  const del = (id) => tx("readwrite", (s) => req(s.delete(id)));
  async function dropWhere(test) {
    for (const i of await all()) if (test(i)) await del(i.id);
  }
  // FormData into storable entries (strings, and Files as they are: IndexedDB keeps Blobs) and back.
  function entries(data) {
    if (data instanceof FormData) return Array.from(data.entries()).map(([k, v]) => (v instanceof File ? [k, v, v.name] : [k, String(v)]));
    return Array.from(new URLSearchParams(data).entries());
  }
  function body(item) {
    if (!item.form) return new URLSearchParams(item.entries);
    const fd = new FormData();
    for (const [k, v, name] of item.entries) { if (v instanceof Blob) fd.append(k, v, name || "file"); else fd.append(k, v); }
    return fd;
  }
  const field = (item, name) => (item.entries.find(([k]) => k === name) || [])[1] || "";

  api.queueSend = async (url, fd, meta = {}) => {
    const key = fd.get("draft_key");
    await dropWhere((i) => i.kind === "draft" && i.key === key);
    await put({ kind: "send", url, form: true, entries: entries(fd), key, uid: CFG.uid, base: CFG.base, at: Date.now(), ...meta });
    paint(); later();
  };
  api.queueDraft = async (url, fd, meta = {}) => {
    const key = fd.get("draft_key");
    await dropWhere((i) => i.kind === "draft" && i.key === key);
    await put({ kind: "draft", url, form: true, entries: entries(fd), key, uid: CFG.uid, base: CFG.base, at: Date.now(), ...meta });
    paint();
  };
  api.dropDraft = (key) => (on && key ? dropWhere((i) => i.kind === "draft" && i.key === key).then(paint) : Promise.resolve());
  api.queuePost = async (url, data) => {
    await put({ kind: "post", url, form: data instanceof FormData, entries: entries(data), uid: CFG.uid, at: Date.now() });
    paint(); later();
  };
  api.queueView = async (url) => {
    await dropWhere((i) => i.kind === "view" && i.url === url);
    await put({ kind: "view", url, entries: [], uid: CFG.uid, at: Date.now() });
  };
  // Mailbox changes that can wait for the connection (mail.js post()): the rest needs the server now.
  api.queueable = (url) => /\/(action|labels)\/$|\/star\/\d+\/$/.test(new URL(url, location.href).pathname);

  // --- sending what waits ---------------------------------------------------------------------------
  const csrf = () => (document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/) || [])[1] || ($('[name="csrfmiddlewaretoken"]') || {}).value || "";
  const signedOut = (r) => r.redirected && /\/login\//.test(r.url) || r.status === 401 || r.status === 403;
  let flushing = false, needSignIn = false, backOnline = false;
  async function flushNow() {
    if (!on || flushing || !navigator.onLine) return;
    flushing = true;
    const sent = [];
    try {
      for (const item of await all()) {
        let r;
        try {
          r = item.kind === "view"
            ? await fetch(item.url, { credentials: "same-origin" })
            : await fetch(item.url, { method: "POST", body: body(item), credentials: "same-origin",
                                      headers: { "X-CSRFToken": csrf(), "X-Requested-With": "fetch" } });
        } catch (e) { break; }  // still offline: the rest waits, in order
        if (signedOut(r)) { needSignIn = true; break; }
        needSignIn = false;
        // The server is struggling, or still sending this very message (its first try is on its
        // way there): try again later, nothing dropped.
        if (r.status >= 500 || r.status === 409 || r.status === 408 || r.status === 429) break;
        if (item.kind === "send") {
          const j = await r.json().catch(() => ({}));
          if (r.ok && j.ok) { await del(item.id); sent.push(item); }
          else { item.error = j.error || "It couldn't be sent."; await put(item); }
        } else {
          await del(item.id);  // done, or no longer possible (a draft sent meanwhile, a conversation gone)
        }
      }
    } finally { flushing = false; }
    paint();
    if (sent.length && api.snack) {
      api.snack(sent.length === 1 ? `Sent from your Outbox: ${sent[0].subject || "(no subject)"}` : `${sent.length} messages sent from your Outbox`,
        { label: "Reload", run: () => location.reload() }, true);
    }
  }
  // One tab at a time sends (another would send the same message again).
  api.flush = () => (navigator.locks ? navigator.locks.request("simex-mail-outbox", { ifAvailable: true }, (l) => (l ? flushNow() : null)) : flushNow());
  let retry = null;
  function later() { if (!retry) retry = setTimeout(() => { retry = null; api.flush(); }, 1500); }

  // --- the bar and the Outbox dialog ----------------------------------------------------------------
  const bar = $("[data-offline-bar]"), dlg = $("#outbox-dialog");
  function ago(ms) {
    const m = Math.round((Date.now() - ms) / 60000);
    if (m < 1) return "just now";
    if (m < 60) return `${m} min ago`;
    const h = Math.round(m / 60);
    if (h < 24) return `${h} hour${h === 1 ? "" : "s"} ago`;
    const d = Math.round(h / 24);
    return `${d} day${d === 1 ? "" : "s"} ago`;
  }
  async function paint() {
    if (!bar) return;
    const items = await all().catch(() => []);
    const mail = items.filter((i) => i.kind === "send"), failed = mail.filter((i) => i.error), drafts = items.filter((i) => i.kind === "draft");
    const offline = !navigator.onLine || why === "offline" || why === "none";
    const saved = copyAt ? ` (saved ${ago(Number(copyAt))})` : "";
    let text = "";
    if (offline && navigator.onLine && backOnline) text = `<b>You're back online.</b> This page is the copy saved on this device${saved}: try again for the latest.`;
    else if (offline && navigator.onLine) text = `<b>This is the copy saved on this device${saved}.</b> The connection failed: try again, or keep reading here.`;
    else if (offline) text = `<b>You're offline.</b> You're reading the mail saved on this device${saved}. You can still write: messages wait in your Outbox and go as soon as you're back online.`;
    else if (why === "slow") text = `<b>Slow connection:</b> this is the copy saved on this device${saved}.`;
    else if (needSignIn && (mail.length || drafts.length)) text = "<b>Sign in again</b> to send what's in your Outbox.";
    else if (failed.length) text = `<b>${failed.length} message${failed.length === 1 ? "" : "s"} in your Outbox couldn't be sent.</b> Open the Outbox to see why.`;
    else if (mail.length) text = `Sending ${mail.length} message${mail.length === 1 ? "" : "s"} from your Outbox…`;
    $("[data-offline-text]", bar).innerHTML = text;
    $("[data-offline-reload]", bar).hidden = !(copyAt !== undefined && navigator.onLine);
    const outbox = $("[data-outbox-open]", bar);
    outbox.hidden = !(mail.length || drafts.length);
    $("[data-outbox-n]", bar).textContent = mail.length + drafts.length || "";
    bar.hidden = !text && outbox.hidden;
    bar.classList.toggle("warn", !!failed.length || needSignIn);
    if (dlg && dlg.open) list(items);
  }
  function list(items) {
    const ul = $("[data-outbox-list]", dlg);
    const shown = items.filter((i) => i.kind === "send" || i.kind === "draft");
    ul.innerHTML = shown.length ? shown.map((i) => `<li data-id="${i.id}">
      <div class="gm-ob-main"><b>${esc(i.subject || field(i, "subject") || "(no subject)")}</b>
        <small>${i.to ? "To: " + esc(i.to) + " · " : ""}${i.kind === "draft" ? "Draft, kept on this device" : "Waiting to send"} · ${ago(i.at)}</small>
        ${i.error ? `<small class="gm-ob-err">Couldn't send: ${esc(i.error)}</small>` : ""}</div>
      ${api.open && (i.kind === "draft" || i.error) ? '<button type="button" class="gm-text-btn" data-ob-open>Open</button>' : ""}
      <button type="button" class="gm-text-btn" data-ob-del>Delete</button></li>`).join("")
      : '<li class="gm-ob-empty">Nothing waiting.</li>';
    $("[data-outbox-send]", dlg).hidden = !shown.some((i) => i.kind === "send") || !navigator.onLine;
  }
  if (on && bar && dlg) {
    $("[data-outbox-open]", bar).onclick = async () => { list(await all()); dlg.showModal(); };
    $("[data-offline-reload]", bar).onclick = () => location.reload();
    $("[data-outbox-close]", dlg).onclick = () => dlg.close();
    $("[data-outbox-send]", dlg).onclick = () => api.flush();
    $("[data-outbox-list]", dlg).addEventListener("click", async (e) => {
      const li = e.target.closest("[data-id]");
      if (!li) return;
      const item = (await all()).find((i) => i.id === Number(li.dataset.id));
      if (!item) return;
      if (e.target.closest("[data-ob-del]")) {
        if (item.kind === "send" && !confirm("Delete this message? It hasn't been sent.")) return;
        await del(item.id); paint();
      } else if (e.target.closest("[data-ob-open]") && api.open) {
        await del(item.id);
        dlg.close();
        api.open(item, field, (n) => item.entries.filter(([k]) => k === n).map(([, v]) => v));
        paint();
      }
    });
  }

  if (!on) return;

  // --- this device, this login -----------------------------------------------------------------------
  const sw = navigator.serviceWorker.register("/inbox/sw.js", { scope: "/inbox/" }).catch(() => null);
  const tell = async (msg) => {
    const reg = await sw;
    const w = navigator.serviceWorker.controller || (reg && (reg.active || reg.waiting || reg.installing));
    if (w) w.postMessage(msg);
  };
  // home: this mailbox's first page, for the worker to open when /inbox/ itself only redirects there
  // (a member's own mailbox in single-mailbox mode, the desk); said by a list page of one's own.
  tell({ type: "hello", uid: CFG.uid, offline: true, home: !CFG.readonly && $("[data-bulk]") ? `${CFG.base}/` : "" });
  // Another login's Outbox on this browser can't be sent from here: it goes.
  tx("readonly", (s) => req(s.getAll())).then(async (items) => { for (const i of items) if (i.uid !== CFG.uid) await del(i.id); }).catch(() => null);
  if (navigator.storage && navigator.storage.persist) navigator.storage.persist().catch(() => null);  // not to be evicted

  // The copy on the device as the Outbox will leave it: archived or deleted conversations gone from
  // the list, read / unread and stars as done (the saved page is from before them).
  if (api.isCopy) all().then((items) => {
    for (const i of items) {
      if (i.kind !== "post" || !/\/action\/$/.test(new URL(i.url, location.href).pathname)) continue;
      const act = field(i, "action");
      const threads = i.entries.filter(([k]) => k === "threads").flatMap(([, v]) => String(v).split(",")).filter(Boolean);
      for (const t of threads) {
        for (const row of document.querySelectorAll(`.gm-row[data-thread="${CSS.escape(t)}"]`)) {
          if (["archive", "trash", "delete", "move", "spam"].includes(act) && CFG.folder !== "trash") row.remove();
          else if (act === "read") row.classList.remove("unread");
          else if (act === "unread") row.classList.add("unread");
          else if (act === "star" || act === "unstar") { const st = row.querySelector(".gm-star"); if (st) st.classList.toggle("on", act === "star"); }
        }
      }
    }
  }).catch(() => null);

  // A conversation read offline is read for real once the connection is back (opened again then).
  if (copyAt !== undefined && why === "offline" && !CFG.readonly && /\/t\/[^/]+\/$/.test(location.pathname)) api.queueView(location.href);

  // Saving ahead (online only): this list's newest conversations (only those changed: data-ver),
  // the folders in the side bar, and this conversation's files.
  function saveAhead() {
    if (!navigator.onLine || api.isCopy) return;
    const conn = navigator.connection;
    const good = !conn || (!conn.saveData && (!conn.effectiveType || conn.effectiveType === "4g"));
    const items = [];
    if (CFG.prefetch) {
      for (const row of Array.from(document.querySelectorAll(".gm-row[data-href]")).slice(0, CFG.prefetch)) {
        items.push({ url: new URL(row.dataset.href, location.href).href, ver: row.dataset.ver || "", thread: true });
      }
      for (const a of document.querySelectorAll(".gm-side a[href]")) {
        const u = new URL(a.href, location.href);
        if (u.origin === location.origin && u.pathname === `${CFG.base}/` && u.href !== location.href) items.push({ url: u.href });
      }
    }
    if (good) for (const a of document.querySelectorAll("a.gm-file[href]")) items.push({ url: new URL(a.href, location.href).href, file: true });
    if (items.length) tell({ type: "prefetch", items: items.slice(0, 80), files: good });
  }
  setTimeout(saveAhead, 2500);  // after the page has settled

  // An attachment, offline or on a copy from the device: a click on a download link doesn't go
  // through the service worker in every browser (Chrome's downloads pass it by), so the file kept
  // on the device is fetched here (which does) and handed over as a download. Before preview.js:
  // a preview isn't kept, the file is.
  document.addEventListener("click", async (e) => {
    const a = e.target.closest && e.target.closest("a.gm-file[download]");
    if (!a || (navigator.onLine && !api.isCopy) || e.button || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    e.preventDefault(); e.stopPropagation();
    const r = await fetch(a.href, { credentials: "same-origin" }).catch(() => null);
    if (!r || !r.ok) { if (api.snack) api.snack("You're offline, and this file isn't saved on this device."); return; }
    const url = URL.createObjectURL(await r.blob()), x = document.createElement("a");
    x.href = url; x.download = (($(".gm-file-name", a) || {}).textContent || "file").trim();
    document.body.appendChild(x); x.click(); x.remove();
    setTimeout(() => URL.revokeObjectURL(url), 60000);
  }, true);

  // Messenger's messages still to go on this device (messenger.js), asked about on sign-out too.
  const chatWaiting = () => new Promise((resolve) => {
    if (!indexedDB.databases) { resolve(0); return; }
    indexedDB.databases().then((list) => {
      if (!list.some((d) => d.name === "simex-chat-offline")) { resolve(0); return; }
      const r = indexedDB.open("simex-chat-offline");
      r.onsuccess = () => { const d = r.result; if (!d.objectStoreNames.contains("outbox")) { d.close(); resolve(0); return; }
        const q = d.transaction("outbox").objectStore("outbox").count();
        q.onsuccess = () => { d.close(); resolve(q.result); }; q.onerror = () => { d.close(); resolve(0); }; };
      r.onerror = () => resolve(0);
    }).catch(() => resolve(0));
  });
  // Signing out clears this device: the pages kept and the Outbox (asked first if anything waits);
  // so does switching to another login or adding one (form[data-switch], ops/accounts.py).
  document.addEventListener("submit", async (e) => {
    const out = e.target;
    if (!out.matches || !out.matches('form[action="/logout/"], form[data-switch]') || out.dataset.offlineDone) return;
    e.preventDefault(); e.stopImmediatePropagation();
    const waiting = (await all().catch(() => [])).filter((i) => i.kind === "send" || i.kind === "draft").length + await chatWaiting();
    if (waiting && !confirm(`${waiting} message${waiting === 1 ? "" : "s"} on this device (Mail's Outbox, Messenger) ${waiting === 1 ? "hasn't" : "haven't"} been sent yet. ${out.dataset.switch !== undefined ? "Switch login" : "Sign out"} anyway? ${waiting === 1 ? "It" : "They"} will be deleted from this device.`)) return;
    await Promise.race([(async () => {
      await tell({ type: "clear" });
      // Messenger's copy too (messenger.js): signing out here signs out of both.
      for (const k of await caches.keys()) if (k.startsWith("simex-mail-pages") || k.startsWith("simex-chat-pages") || k.startsWith("simex-assistant-pages")) await caches.delete(k);
      if (dbp) (await dbp).close();
      for (const name of [DB, "simex-chat-offline"]) await new Promise((r) => { const d = indexedDB.deleteDatabase(name); d.onsuccess = d.onerror = d.onblocked = r; });
      Object.keys(localStorage).filter((k) => k.startsWith("simex-chat-draft:")).forEach((k) => localStorage.removeItem(k));
    })().catch(() => null), new Promise((r) => setTimeout(r, 2500))]);
    out.dataset.offlineDone = "1";
    out.requestSubmit ? out.requestSubmit() : out.submit();
  }, true);

  window.addEventListener("online", () => { backOnline = true; paint(); api.flush(); });
  window.addEventListener("offline", () => { backOnline = false; paint(); });
  document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible") api.flush(); });
  setInterval(() => { if (navigator.onLine) api.flush(); }, 30000);
  paint();
  api.flush();
})();
