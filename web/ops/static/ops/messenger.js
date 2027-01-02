// SimexOS Messenger (templates/ops/chat/app.html, ops/views_messenger.py): the room list, one room's
// posts, the composer, and a poll of the server's change feed by cursor (a 204 when nothing changed):
// every 2 s with a room open and the page in view, 6 s otherwise, 30 s hidden; a push wakes it.
// Text is never inserted as HTML: posts are built with textContent and a few safe inline formats.
// Offline (CFG.offline): the rooms and each room's latest posts are kept on this device (IndexedDB,
// per login), shown at once and then brought up to date; what is sent waits in an outbox (files
// too) until the server has it, under its client key (sent once, messenger.post); chat/sw.js keeps
// the app's page so it opens with no connection. Signing out wipes it all.
(function () {
  "use strict";
  const CFG = JSON.parse(document.getElementById("mx-config").textContent);
  const BASE = CFG.base;
  const $ = (s, el) => (el || document).querySelector(s);
  const $$ = (s, el) => Array.from((el || document).querySelectorAll(s));
  const csrf = () => (document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/) || [])[1] || "";
  const H = { "X-CSRFToken": csrf(), "X-Requested-With": "fetch" };

  async function get(url) {
    let r;
    try { r = await fetch(url, { headers: H, credentials: "same-origin" }); } catch (e) { setOnline(false); throw e; }
    setOnline(true);
    if (r.status === 204) return null;
    if (r.status === 401) { location.href = "/login/?next=" + encodeURIComponent(location.pathname); return null; }
    const j = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(j.error || "Something went wrong.");
    return j;
  }
  async function post(url, data) {
    let body = data;
    if (!(data instanceof FormData)) {
      body = new FormData();
      for (const [k, v] of Object.entries(data || {})) {
        if (Array.isArray(v)) v.forEach((x) => body.append(k, x)); else if (v !== undefined && v !== null) body.append(k, v);
      }
    }
    const r = await fetch(url, { method: "POST", body, headers: { ...H, "X-CSRFToken": csrf() }, credentials: "same-origin" });
    const j = await r.json().catch(() => ({}));
    if (!r.ok) { const err = new Error(j.error || (r.status === 403 ? "That isn't allowed (or you are signed out)." : "Something went wrong.")); err.status = r.status; throw err; }
    return j;
  }
  const snack = (text) => {
    const s = $("[data-snack]");
    s.textContent = text; s.hidden = false;
    clearTimeout(snack.t); snack.t = setTimeout(() => { s.hidden = true; }, 4000);
  };
  const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text !== undefined) e.textContent = text; return e; };
  const initial = (name) => ((name || "?").replace(/^[^A-Za-z0-9]+/, "")[0] || "?").toUpperCase();
  // A person's colour as text: darkened until it reads on a light bubble (4.5 to 1 against white).
  const inkOf = (colour) => {
    const m = /^#?([0-9a-f]{6})$/i.exec(colour || "");
    if (!m) return "#3c4043";
    let c = [0, 2, 4].map((i) => parseInt(m[1].slice(i, i + 2), 16));
    const lum = (v) => { const f = v.map((x) => { x /= 255; return x <= 0.03928 ? x / 12.92 : Math.pow((x + 0.055) / 1.055, 2.4); }); return 0.2126 * f[0] + 0.7152 * f[1] + 0.0722 * f[2]; };
    for (let i = 0; i < 12 && 1.05 / (lum(c) + 0.05) < 4.5; i++) c = c.map((x) => Math.round(x * 0.85));
    return "#" + c.map((x) => x.toString(16).padStart(2, "0")).join("");
  };
  const avatar = (name, colour, small) => { const a = el("span", "mx-av" + (small ? " sm" : ""), initial(name)); a.style.background = colour || "#5f6368"; return a; };
  // --- this device's copy (IndexedDB): "kv" (rooms, posts:<room>) and "outbox" ---------------------
  const OFF = !!CFG.offline && !!CFG.uid && "indexedDB" in window;
  const DBN = "simex-chat-offline";
  let dbp = null;
  const db = () => dbp || (dbp = new Promise((resolve, reject) => {
    const r = indexedDB.open(DBN, 1);
    r.onupgradeneeded = () => { r.result.createObjectStore("kv"); r.result.createObjectStore("outbox", { keyPath: "key" }); };
    r.onsuccess = () => resolve(r.result); r.onerror = () => reject(r.error);
  }));
  const idb = async (store, mode, fn) => {
    const d = await db();
    return new Promise((resolve, reject) => {
      const t = d.transaction(store, mode), q = fn(t.objectStore(store));
      t.oncomplete = () => resolve(q && q.result); t.onerror = t.onabort = () => reject(t.error);
    });
  };
  const kv = {
    get: async (k) => { if (!OFF) return null; try { const v = await idb("kv", "readonly", (st) => st.get(k)); return v && v.uid === CFG.uid ? v.val : null; } catch (e) { return null; } },
    put: (k, val) => (OFF ? idb("kv", "readwrite", (st) => st.put({ uid: CFG.uid, val }, k)).catch(() => null) : null),
  };
  const outboxAll = async () => (OFF ? (await idb("outbox", "readonly", (st) => st.getAll()).catch(() => []) || [])
    .filter((i) => i.uid === CFG.uid).sort((a, b) => a.at - b.at) : []);
  const outboxPut = (item) => (OFF ? idb("outbox", "readwrite", (st) => st.put({ ...item, uid: CFG.uid })).catch(() => null) : null);
  const outboxDel = (key) => (OFF ? idb("outbox", "readwrite", (st) => st.delete(key)).catch(() => null) : null);
  // What waits in the other app's outbox on this device (SimexOS Mail's or Messenger's), asked about on sign-out.
  const waitingIn = (name, store) => new Promise((resolve) => {
    if (!indexedDB.databases) { resolve(0); return; }
    indexedDB.databases().then((list) => {
      if (!list.some((d) => d.name === name)) { resolve(0); return; }
      const r = indexedDB.open(name);
      r.onsuccess = () => { const d = r.result; if (!d.objectStoreNames.contains(store)) { d.close(); resolve(0); return; }
        const q = d.transaction(store).objectStore(store).getAll();
        q.onsuccess = () => { d.close(); resolve(q.result.filter((i) => i.kind === undefined || i.kind === "send" || i.kind === "draft").length); };
        q.onerror = () => { d.close(); resolve(0); }; };
      r.onerror = () => resolve(0);
    }).catch(() => resolve(0));
  });
  const offlineErr = (e) => e instanceof TypeError || /Failed to fetch|NetworkError|Load failed/i.test(e && e.message || "");
  let online = navigator.onLine;
  function paintNet() {
    document.body.classList.toggle("mx-offline", !online);
    const n = $("[data-net]");
    if (n) n.hidden = online;
  }
  const setOnline = (v) => { if (online !== v) { online = v; paintNet(); if (v) setTimeout(() => flushOutbox(), 0); } };

  const ICONS = {
    reply: "M10 9V5l-7 7 7 7v-4.1c5 0 8.5 1.6 11 5.1-1-5-4-10-11-11z",
    react: "M11.99 2C6.47 2 2 6.48 2 12s4.47 10 9.99 10C17.52 22 22 17.52 22 12S17.52 2 11.99 2zM12 20c-4.42 0-8-3.58-8-8s3.58-8 8-8 8 3.58 8 8-3.58 8-8 8zm3.5-9c.83 0 1.5-.67 1.5-1.5S16.33 8 15.5 8 14 8.67 14 9.5s.67 1.5 1.5 1.5zm-7 0c.83 0 1.5-.67 1.5-1.5S9.33 8 8.5 8 7 8.67 7 9.5 7.67 11 8.5 11zm3.5 6.5c2.33 0 4.31-1.46 5.11-3.5H6.89c.8 2.04 2.78 3.5 5.11 3.5z",
    edit: "M3 17.25V21h3.75L17.81 9.94l-3.75-3.75L3 17.25zM20.71 7.04a.996.996 0 0 0 0-1.41l-2.34-2.34a.996.996 0 0 0-1.41 0l-1.83 1.83 3.75 3.75 1.83-1.83z",
    trash: "M6 19c0 1.1.9 2 2 2h8c1.1 0 2-.9 2-2V7H6v12zM19 4h-3.5l-1-1h-5l-1 1H5v2h14V4z",
    copy: "M16 1H4c-1.1 0-2 .9-2 2v14h2V3h12V1zm3 4H8c-1.1 0-2 .9-2 2v14c0 1.1.9 2 2 2h11c1.1 0 2-.9 2-2V7c0-1.1-.9-2-2-2zm0 16H8V7h11v14z",
  };
  const svg = (name, n = 18) => {
    const x = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    x.setAttribute("viewBox", "0 0 24 24"); x.setAttribute("width", n); x.setAttribute("height", n); x.setAttribute("aria-hidden", "true");
    x.classList.add("ic");
    const d = document.createElementNS("http://www.w3.org/2000/svg", "path"); d.setAttribute("d", ICONS[name]); x.appendChild(d);
    return x;
  };
  const phone = () => matchMedia("(max-width: 760px)").matches;
  const size = (n) => n > 1048576 ? (n / 1048576).toFixed(1) + " MB" : n > 1024 ? Math.round(n / 1024) + " KB" : n + " B";

  // *bold*, _italic_, `code`, links and @mentions, from text (never HTML).
  function rich(parent, text, mentions) {
    const re = /(https?:\/\/[^\s<>"]+)|(\*[^*\n]+\*)|(_[^_\n]+_)|(`[^`\n]+`)|(@\[[mlpt]:[^\]]+\])/g;
    let at = 0, m;
    while ((m = re.exec(text))) {
      if (m.index > at) parent.appendChild(document.createTextNode(text.slice(at, m.index)));
      const t = m[0];
      if (m[1]) { const a = el("a", "", t); a.href = t; a.target = "_blank"; a.rel = "noopener noreferrer"; parent.appendChild(a); }
      else if (m[2]) parent.appendChild(el("b", "", t.slice(1, -1)));
      else if (m[3]) parent.appendChild(el("i", "", t.slice(1, -1)));
      else if (m[4]) parent.appendChild(el("code", "", t.slice(1, -1)));
      else { const key = t.slice(2, -1); parent.appendChild(el("span", "mx-at", "@" + (names[key] || key))); }
      at = m.index + t.length;
    }
    if (at < text.length) parent.appendChild(document.createTextNode(text.slice(at)));
    return parent;
  }

  // --- state ----------------------------------------------------------------------------------
  let rooms = [], cursor = 0, open = null, openRoom = null, posts = new Map(), more = false, loadingOlder = false;
  let replyTo = null, editing = null, files = [], names = {}, members = [];
  const listEl = $("[data-rooms]"), postsEl = $("[data-posts]"), roomEl = $("[data-room]"), placeholder = $("[data-placeholder]");
  const body = document.body;

  // --- the room list --------------------------------------------------------------------------
  function paintRooms() {
    const q = ($("[data-search]").value || "").trim().toLowerCase();
    listEl.textContent = "";
    const shown = rooms.filter((r) => !q || r.name.toLowerCase().includes(q) || (r.last && r.last.body.toLowerCase().includes(q)));
    if (!shown.length) { listEl.appendChild(el("li", "mx-empty", q ? "No chat matches." : CFG.readonly ? "No chats yet." : "No chats yet: start one with the pencil.")); return; }
    let section = null;
    for (const r of shown) {
      if (CFG.desk && r.section !== section) {
        section = r.section;
        listEl.appendChild(el("li", "mx-sec " + section, CFG.sections[section] || section));
      }
      const li = el("li", "mx-rrow" + (r.id === open ? " on" : "") + (r.unread ? " unread" : ""));
      const a = el("a"); a.href = `${BASE}/r/${r.id}/`; a.dataset.id = r.id;
      const av = avatar(r.kind === "group" ? r.name : r.name, r.colour);
      if (r.kind === "group") av.classList.add("group");
      if (r.kind === "team") av.classList.add("team");
      a.appendChild(av);
      const mid = el("span", "mx-rmid");
      const top = el("span", "mx-rtop");
      top.appendChild(el("b", "", r.name));
      if (r.last) top.appendChild(el("small", "", r.last.t === undefined ? "" : (isToday(r.last) ? r.last.t : r.last.day)));
      mid.appendChild(top);
      const line = el("span", "mx-rlast");
      if (r.last) line.textContent = (r.last.system ? "" : r.last.name ? r.last.name + ": " : "") + r.last.body;
      else line.textContent = r.kind === "team" ? "Your whole team" : "";
      mid.appendChild(line);
      a.appendChild(mid);
      const side = el("span", "mx-rside");
      if (r.pinned) side.appendChild(el("span", "mx-pin mx-word", "pinned"));
      if (r.muted) side.appendChild(el("span", "mx-muted-ic mx-word", "muted"));
      if (r.frozen) side.appendChild(el("span", "mx-muted-ic mx-word", "closed"));
      if (CFG.desk && r.npc) side.appendChild(el("span", "mx-owner", "AI: " + r.npc));
      if (CFG.desk && r.owner) side.appendChild(el("span", "mx-owner" + (r.mine ? " mine" : ""), r.mine ? "You" : r.owner));
      if (CFG.desk && r.section === "attention" && r.since) {
        const mins = Math.floor((Date.now() - r.since) / 60000);
        side.appendChild(el("span", "mx-wait" + (mins < 5 ? " warn" : ""), mins < 1 ? "now" : mins + " min"));
      }
      if (r.unread) side.appendChild(el("span", "mx-badge", String(r.unread)));
      a.appendChild(side);
      a.onclick = (e) => { e.preventDefault(); openChat(r.id, true); };
      li.appendChild(a);
      listEl.appendChild(li);
    }
  }
  const today = () => new Date().toDateString();
  const isToday = (x) => new Date(x.ms).toDateString() === today() || CFG.simOnly;
  function mergeRooms(list) {
    const by = new Map(rooms.map((r) => [r.id, r]));
    for (const r of list) by.set(r.id, r);
    const order = Object.keys(CFG.sections || {});
    rooms = Array.from(by.values()).sort((a, b) => CFG.desk
      ? (order.indexOf(a.section) - order.indexOf(b.section)) ||
        (a.section === "attention" ? (a.since || 0) - (b.since || 0) : (b.last ? b.last.id : 0) - (a.last ? a.last.id : 0))
      : (b.pinned - a.pinned) || ((b.last ? b.last.id : 0) - (a.last ? a.last.id : 0)));
    paintRooms();
    badge();
    if (OFF && cursor) kv.put("rooms", rooms);
  }
  function badge() {
    const n = CFG.desk ? rooms.filter((r) => r.section === "attention").length : rooms.filter((r) => r.unread && !r.muted).length;
    document.title = (n ? `(${n}) ` : "") + document.title.replace(/^\(\d+\) /, "");
    const all = window.simexBadge ? window.simexBadge("/chat/", n) : n;  // the one SimexOS app's icon: every app's
    if (navigator.setAppBadge && !CFG.readonly) { try { all ? navigator.setAppBadge(all) : navigator.clearAppBadge(); } catch (e) { /* none */ } }
  }
  $("[data-search]").addEventListener("input", paintRooms);

  // --- one room -------------------------------------------------------------------------------
  async function openChat(id, push) {
    open = id;
    if (push) history.pushState({ room: id }, "", `${BASE}/r/${id}/`);
    body.classList.add("mx-in-room");
    roomEl.hidden = false; placeholder.hidden = true;
    postsEl.textContent = ""; posts = new Map(); replyTo = null; cancelEdit(); paintReply();
    loadDraft(id);
    paintRooms();
    const kept = await kv.get("posts:" + id);
    if (kept && open === id) await paintChat(id, kept, true);
    let j;
    try { j = await get(`${BASE}/r/${id}/posts/`); } catch (e) {
      if (!(kept && offlineErr(e))) snack(offlineErr(e) ? "You're offline, and this chat isn't saved on this device yet." : e.message);
      return;
    }
    if (!j || open !== id) return;
    if (kept) { postsEl.textContent = ""; posts = new Map(); }
    await paintChat(id, j, false);
    kv.put("posts:" + id, { room: j.room, posts: j.posts.slice(-KEEP), more: j.more || j.posts.length > KEEP });
  }
  const KEEP = 80;  // posts of a room kept on the device
  let saveT = null;
  function saveRoom() {  // the open room as it is now (new posts from the poll), a moment later
    if (!OFF || !open || !openRoom) return;
    clearTimeout(saveT);
    const id = open;
    saveT = setTimeout(() => {
      if (open !== id) return;
      const list = Array.from(posts.values()).map((x) => x.data).filter((p) => !p.pending).sort((a, b) => a.id - b.id);
      kv.put("posts:" + id, { room: openRoom, posts: list.slice(-KEEP), more: more || list.length > KEEP });
    }, 800);
  }
  async function paintChat(id, j, fromDevice) {
    openRoom = j.room; members = j.room.members; more = j.more;
    names = Object.fromEntries(members.map((m) => [m.key, m.name]));
    const head = $(".mx-room-head");
    const av = $("[data-room-av]", head);
    const r = rooms.find((x) => x.id === id) || {};
    av.textContent = initial(j.room.name); av.style.background = r.colour || "#5f6368";
    $("[data-room-name]").textContent = j.room.name;
    const live = members.filter((m) => !m.left);
    $("[data-room-sub]").textContent = CFG.desk ? (j.room.personas || []).map((p) => p.name).join(", ") + " · " + live.filter((m) => !m.key.startsWith("p:")).map((m) => m.name).join(", ")
      : j.room.kind === "direct" ? (live.find((m) => m.key !== CFG.me.key) || {}).org || "Direct chat"
      : j.room.kind === "team" ? "Everyone in the team and its leader" : live.length + " members";
    const form = $("[data-compose]");
    if (form) {
      $("[data-frozen]").hidden = !j.room.frozen;
      $(".mx-row", form).hidden = !j.room.canPost;
    }
    if (CFG.desk) paintDesk(j.room);
    for (const p of j.posts) addPost(p);
    for (const item of await outboxAll()) {  // still to go: posts as pending, changes as done
      if (item.room !== id || open !== id) continue;
      if (!item.kind) showPending(item);
      else { const x = posts.get(item.pid); if (x) addPost(applied(x.data, item)); }
    }
    scrollEnd(true);
    if (!fromDevice) markRead();
    if (form && matchMedia("(pointer: fine)").matches && document.activeElement !== $("[data-text]")) $("[data-text]").focus();
  }
  function paintDesk(room) {
    const sel = $("[data-as]");
    if (sel) {
      sel.textContent = "";
      for (const p of room.personas || []) { const o = el("option", "", p.name); o.value = p.local; sel.appendChild(o); }
      if (room.addressed) sel.value = room.addressed;
      sel.hidden = !(room.personas || []).length;
    }
    const st = $("[data-deskstate]");
    const what = { attention: "A team is waiting for an answer", chatter: "The team wrote, nobody asked a persona", later: "Later",
                   rest: "Answered or nothing to answer" }[room.section] || "";
    st.textContent = what + (room.owner ? ` · ${room.mine ? "yours" : room.owner + "'s"}` : " · nobody has it") +
      (room.npc ? ` · AI persona answering (${room.npc.who || ""})` : "");
    $('[data-desk-act="take"]').hidden = room.mine;
    $('[data-desk-act="release"]').hidden = !room.mine;
  }
  $$("[data-desk-act]").forEach((b) => {
    b.onclick = async () => {
      try { await post(`${BASE}/r/${open}/mark/`, { act: b.dataset.deskAct }); snack({ take: "It's yours.", release: "Released.", done: "Marked: no reply needed.", watch: "You follow this chat." }[b.dataset.deskAct]); }
      catch (e) { snack(e.message); return; }
      await refreshRooms(); openChat(open, false);
    };
  });
  function closeChat() {
    open = null; openRoom = null;
    body.classList.remove("mx-in-room");
    roomEl.hidden = true; placeholder.hidden = false;
    paintRooms();
  }
  $("[data-back]").onclick = () => { history.pushState({}, "", `${BASE}/`); closeChat(); };
  window.addEventListener("popstate", () => {
    const m = location.pathname.match(/\/r\/(\d+)\/$/);
    if (m) openChat(Number(m[1]), false); else closeChat();
  });

  function dayOf(p) { return p.day; }
  function addPost(p, atTop) {
    const old = posts.get(p.id);
    const node = renderPost(p);
    posts.set(p.id, { data: p, node });
    if (old) { old.node.replaceWith(node); return; }
    if (atTop) {
      postsEl.insertBefore(node, postsEl.firstChild);
    } else {
      const last = Array.from(posts.values()).map((x) => x.data).filter((x) => x.id < p.id).pop();
      if (!last || dayOf(last) !== dayOf(p)) postsEl.appendChild(el("div", "mx-day", p.day));
      postsEl.appendChild(node);
    }
  }
  function renderPost(p) {
    if (p.kind === "system") { const s = el("div", "mx-sys", p.body); s.id = "p" + p.id; return s; }
    const w = el("div", "mx-post" + (p.mine ? " mine" : "") + (p.deleted ? " deleted" : "") + (p.npc ? " npc" : "") + (p.pending ? " pending" : "") +
                 (p.by && p.by.startsWith("p:") ? " persona" : ""));
    w.id = "p" + p.id;
    w.dataset.id = p.id;
    const prev = Array.from(posts.values()).map((x) => x.data).filter((x) => x.id < p.id && x.kind !== "system").pop();
    const grouped = prev && prev.by === p.by && dayOf(prev) === p.day && p.ms - prev.ms < 5 * 60000;
    if (!p.mine && !grouped) w.appendChild(avatar(p.name, p.colour, true)); else if (!p.mine) w.appendChild(el("span", "mx-av-space"));
    const b = el("div", "mx-bubble");
    if ((!p.mine || CFG.desk) && !grouped && openRoom && (openRoom.kind !== "direct" || CFG.desk)) { const n = el("div", "mx-pname", p.name); n.style.color = inkOf(p.colour); b.appendChild(n); }
    if (p.reply) {
      const q = el("button", "mx-quote"); q.type = "button";
      q.appendChild(el("b", "", p.reply.name)); q.appendChild(el("span", "", p.reply.body));
      q.onclick = () => { const t = document.getElementById("p" + p.reply.id); if (t) { t.scrollIntoView({ block: "center" }); t.classList.add("flash"); setTimeout(() => t.classList.remove("flash"), 1200); } };
      b.appendChild(q);
    }
    if (p.deleted && !p.body) b.appendChild(el("div", "mx-text mx-gone", "This message was deleted"));
    else {
      if (p.deleted) b.appendChild(el("div", "mx-gone-tag", `Deleted by ${p.deleted_by || "its author"}${p.deleted_at ? " · " + p.deleted_at : ""}`));
      if (p.body) b.appendChild(rich(el("div", "mx-text" + (/^(\p{Extended_Pictographic}\uFE0F?){1,3}$/u.test(p.body.trim()) ? " jumbo" : "")), p.body, p.mentions));
      for (const f of p.files || []) {
        if (f.image) {
          const a = el("a", "mx-img"); a.href = f.url + "?inline=1"; a.target = "_blank"; a.rel = "noopener";
          const img = el("img"); img.src = f.url + "?inline=1"; img.alt = f.name; img.loading = "lazy";
          a.appendChild(img); b.appendChild(a);
        } else {
          const a = el("a", "mx-file"); a.href = f.url; a.setAttribute("download", "");
          a.appendChild(el("span", "mx-file-ic", (f.name.split(".").pop() || "file").slice(0, 4).toUpperCase()));
          const t = el("span"); t.appendChild(el("b", "", f.name)); t.appendChild(el("small", "", size(f.size)));
          a.appendChild(t); b.appendChild(a);
        }
      }
      for (const e of p.edits || []) b.appendChild(el("div", "mx-edit-was", `Before the edit (${e.at}): ${e.body}`));
    }
    const meta = el("div", "mx-meta");
    if (p.npc) meta.appendChild(el("span", "mx-ai", "AI persona"));
    if (p.edited && !p.deleted) meta.appendChild(el("span", "", "edited"));
    meta.appendChild(el("span", "", p.t));
    if (p.sim) { const s = el("span", "mx-sim", "◷ " + p.sim); s.title = "Scenario time"; meta.appendChild(s); }
    if (p.mine && !p.pending) meta.appendChild(el("span", "mx-tick" + (p.seen ? " seen" : ""), p.seen ? "✓✓" : "✓"));
    if (p.pending) meta.appendChild(el("span", "mx-tick", p.failed ? "!" : "sending…"));
    b.appendChild(meta);
    const reacts = Object.entries(p.reactions || {});
    if (reacts.length) {
      const r = el("div", "mx-reacts");
      for (const [emo, who] of reacts) { const c = el("span", "mx-react" + (emo === p.my_reaction ? " mine" : ""), `${emo} ${who.length}`); c.title = who.join(", "); r.appendChild(c); }
      b.appendChild(r);
    }
    w.appendChild(b);
    if (!grouped) w.classList.add("first");
    const acts = actions(p);
    if (acts.length) {
      // A laptop: icons beside the message on hover. A phone: tap it for a sheet of actions, or swipe it right to reply.
      const tools = el("div", "mx-tools");
      for (const a of acts.filter((x) => x.icon !== "copy")) {
        const x = el("button", "mx-tool"); x.type = "button"; x.title = a.label; x.setAttribute("aria-label", a.label);
        x.appendChild(svg(a.icon));
        x.onclick = (e) => { e.stopPropagation(); if (a.icon === "react") reactMenu(p, tools); else a.run(); };
        tools.appendChild(x);
      }
      w.appendChild(tools);
      b.addEventListener("click", (e) => {
        if (e.target.closest("a, button") || !phone() || String(window.getSelection() || "")) return;
        openSheet(p, acts);
      });
      if (acts.some((a) => a.icon === "reply")) swipeToReply(w, b, p);
    }
    return w;
  }
  function actions(p) {
    if (CFG.readonly || p.deleted || p.pending || !openRoom) return [];
    const out = [];
    if (openRoom.canPost) out.push({ icon: "reply", label: "Reply", run: () => { replyTo = p; paintReply(); $("[data-text]").focus(); } });
    if (p.body && navigator.clipboard) out.push({ icon: "copy", label: "Copy", run: () => navigator.clipboard.writeText(p.body).then(() => snack("Copied")).catch(() => null) });
    if (!CFG.desk && openRoom.canPost) {
      out.push({ icon: "react", label: "React", run: null });
      if (p.mine && Date.now() - p.ms < CFG.editMinutes * 60000) out.push({ icon: "edit", label: "Edit", run: () => startEdit(p) });
      if (p.mine) out.push({ icon: "trash", label: "Delete for everyone", run: () => del(p), danger: true });
    }
    return out;
  }
  // The phone's sheet: a row of reactions, then the actions, over a dimmed chat.
  const sheet = $("[data-sheet]");
  function openSheet(p, acts) {
    const emo = $("[data-sheet-emoji]", sheet), list = $("[data-sheet-acts]", sheet);
    emo.textContent = ""; list.textContent = "";
    emo.hidden = !acts.some((a) => a.icon === "react");
    for (const e of CFG.emoji) {
      const x = el("button", e === p.my_reaction ? "on" : "", e); x.type = "button"; x.setAttribute("aria-label", "React " + e);
      x.onclick = () => { closeSheet(); act(p, "react", { emoji: e }); };
      emo.appendChild(x);
    }
    for (const a of acts.filter((x) => x.icon !== "react")) {
      const x = el("button", a.danger ? "danger" : ""); x.type = "button"; x.setAttribute("role", "menuitem");
      x.appendChild(svg(a.icon, 20)); x.appendChild(el("span", "", a.label));
      x.onclick = () => { closeSheet(); a.run(); };
      list.appendChild(x);
    }
    sheet.hidden = false;
    requestAnimationFrame(() => sheet.classList.add("on"));
  }
  function closeSheet() { sheet.classList.remove("on"); setTimeout(() => { sheet.hidden = true; }, 160); }
  sheet.addEventListener("click", (e) => { if (e.target === sheet) closeSheet(); });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !sheet.hidden) closeSheet(); });
  function swipeToReply(w, b, p) {
    let x0 = null, y0 = 0, dx = 0;
    b.addEventListener("touchstart", (e) => { x0 = e.touches[0].clientX; y0 = e.touches[0].clientY; dx = 0; }, { passive: true });
    b.addEventListener("touchmove", (e) => {
      if (x0 === null) return;
      dx = e.touches[0].clientX - x0;
      if (Math.abs(e.touches[0].clientY - y0) > 24 && dx < 24) { x0 = null; b.style.transform = ""; return; }  // scrolling
      if (dx > 0) { b.style.transform = `translateX(${Math.min(dx, 72)}px)`; w.classList.toggle("swiping", dx > 56); }
    }, { passive: true });
    b.addEventListener("touchend", () => {
      if (x0 !== null && dx > 56) { replyTo = p; paintReply(); $("[data-text]").focus(); if (navigator.vibrate) navigator.vibrate(10); }
      x0 = null; b.style.transform = ""; w.classList.toggle("swiping", false);
    });
  }
  function reactMenu(p, anchor) {
    const old = $(".mx-emoji"); if (old) old.remove();
    const m = el("div", "mx-emoji");
    for (const e of CFG.emoji) {
      const x = el("button", "", e); x.type = "button";
      x.onclick = () => { m.remove(); act(p, "react", { emoji: e }); };
      m.appendChild(x);
    }
    anchor.appendChild(m);
    setTimeout(() => document.addEventListener("click", function off(ev) { if (!m.contains(ev.target)) { m.remove(); document.removeEventListener("click", off); } }), 0);
  }
  async function del(p) {
    if (!confirm("Delete this message for everyone? It says “This message was deleted” instead (ExCon can still read it).")) return;
    act(p, "delete", {});
  }
  // A reaction, an edit or a deletion: to the server, or, offline, shown at once and queued in the
  // outbox (a reaction as "set on / off", so sending it again never toggles it back).
  async function act(p, kind, data) {
    if (kind === "react") data = { ...data, set: p.my_reaction === data.emoji ? "0" : "1" };
    const item = { key: "a" + Date.now().toString(36) + Math.random().toString(36).slice(2, 8), kind, pid: p.id, room: open, data, at: Date.now() };
    try {
      const j = await post(`${BASE}/p/${p.id}/${kind}/`, data);
      addPost(j.post); saveRoom();
    } catch (e) {
      if (!OFF || !offlineErr(e)) { snack(e.message); return; }
      await keepItem(item);
      addPost(applied(p, item)); saveRoom();
      snack("You're offline: done here, and in the chat once you're back online.");
    }
  }
  function applied(p, item) {  // a post as it will be once the queued change is made
    const q = { ...p, reactions: { ...(p.reactions || {}) } };
    if (item.kind === "edit") { q.body = item.data.body; q.edited = true; }
    else if (item.kind === "delete") { q.deleted = true; }
    else if (item.kind === "react") {
      const me = CFG.me.name;
      for (const [emo, who] of Object.entries(q.reactions)) { q.reactions[emo] = who.filter((n) => n !== me); if (!q.reactions[emo].length) delete q.reactions[emo]; }
      if (item.data.set === "1") { q.reactions[item.data.emoji] = [...(q.reactions[item.data.emoji] || []), me]; q.my_reaction = item.data.emoji; }
      else q.my_reaction = "";
    }
    return q;
  }
  function startEdit(p) {
    editing = p; replyTo = null; paintReply();
    $("[data-editing]").hidden = false;
    const t = $("[data-text]"); t.value = p.body; t.focus(); grow();
  }
  function cancelEdit() {
    editing = null;
    const e = $("[data-editing]"); if (e) e.hidden = true;
  }
  const down = $("[data-down]");
  let missed = 0;
  function scrollEnd(force) {
    const near = postsEl.scrollHeight - postsEl.scrollTop - postsEl.clientHeight < 160;
    if (force || near) { postsEl.scrollTop = postsEl.scrollHeight; missed = 0; } else missed += 1;
    paintDown();
  }
  function paintDown() {  // the round button back to the latest, with how many came meanwhile
    const away = postsEl.scrollHeight - postsEl.scrollTop - postsEl.clientHeight > 240;
    if (!away) missed = 0;
    down.hidden = !away;
    $("[data-down-n]", down).textContent = missed ? String(missed) : "";
  }
  down.onclick = () => { postsEl.scrollTo({ top: postsEl.scrollHeight, behavior: "smooth" }); missed = 0; paintDown(); };
  postsEl.addEventListener("scroll", async () => {
    if (postsEl.scrollTop < 80 && more && !loadingOlder && open) {
      loadingOlder = true;
      const first = Math.min(...posts.keys());
      const h = postsEl.scrollHeight;
      try {
        const j = await get(`${BASE}/r/${open}/posts/?before=${first}`);
        more = j.more;
        for (const p of j.posts.slice().reverse()) addPost(p, true);
        postsEl.scrollTop = postsEl.scrollHeight - h;
      } catch (e) { /* next scroll */ }
      loadingOlder = false;
    }
    if (postsEl.scrollHeight - postsEl.scrollTop - postsEl.clientHeight < 40) markRead();
    paintDown();
  });
  const readSent = {};  // per room: post ids run across all the rooms, so one mark for all left older rooms unread
  function markRead() {
    if (CFG.readonly || CFG.desk || !open || document.hidden) return;
    const top = Math.max(0, ...posts.keys());
    if (!top || top <= (readSent[open] || 0)) return;
    readSent[open] = top;
    post(`${BASE}/r/${open}/read/`, { upto: top }).catch(() => {});
    const r = rooms.find((x) => x.id === open);
    if (r && r.unread) { r.unread = 0; paintRooms(); badge(); }
  }

  // --- composing ------------------------------------------------------------------------------
  const form = $("[data-compose]");
  const text = $("[data-text]");
  // What is being written, per room, kept on this device (as messaging apps do).
  const draftKey = (id) => `simex-chat-draft:${CFG.uid}:${id}`;
  let draftT = null;
  function saveDraft() {
    if (!text || !open || CFG.readonly) return;
    const id = open, v = text.value;
    clearTimeout(draftT);
    draftT = setTimeout(() => { if (v.trim()) localStorage.setItem(draftKey(id), v); else localStorage.removeItem(draftKey(id)); }, 300);
  }
  function loadDraft(id) {
    if (!text) return;
    text.value = editing ? text.value : (localStorage.getItem(draftKey(id)) || "");
    grow(); paintSend();
  }
  function paintSend() { const b = $("[data-send]"); if (b && text) b.classList.toggle("ready", !!(text.value.trim() || files.length)); }
  function grow() {
    if (!text) return;
    text.style.height = "auto"; text.style.height = Math.min(text.scrollHeight, 160) + "px";
    roomEl.style.setProperty("--mx-compose-h", form.offsetHeight + "px");  // the button back to the latest sits above it
  }
  function paintReply() {
    const r = $("[data-replying]"); if (!r) return;
    r.hidden = !replyTo;
    if (replyTo) { $("[data-replying-name]").textContent = replyTo.name || "You"; $("[data-replying-text]").textContent = " " + (replyTo.body || "").slice(0, 100); }
  }
  function paintFiles() {
    const a = $("[data-attached]"); a.textContent = "";
    files.forEach((f, i) => {
      const c = el("span", "mx-chip", `${f.name} (${size(f.size)})`);
      const x = el("button", "", "×"); x.type = "button"; x.setAttribute("aria-label", "Remove " + f.name);
      x.onclick = () => { files.splice(i, 1); paintFiles(); };
      c.appendChild(x); a.appendChild(c);
    });
  }
  // The outbox: a message is kept on this device (IndexedDB, files too; localStorage before, and
  // where IndexedDB isn't there) until the server has it, under its client key, so a flaky or
  // missing connection never loses or doubles one.
  const OUTBOX = "simex-chat-outbox";
  const lsOutbox = () => { try { return JSON.parse(localStorage.getItem(OUTBOX) || "[]"); } catch (e) { return []; } };
  const outbox = async () => (OFF ? outboxAll() : lsOutbox());
  async function keepItem(item) { if (OFF) await outboxPut(item); else if (!(item.files || []).length) localStorage.setItem(OUTBOX, JSON.stringify(lsOutbox().concat([item]).slice(-50))); }
  async function dropItem(key) { if (OFF) await outboxDel(key); localStorage.setItem(OUTBOX, JSON.stringify(lsOutbox().filter((x) => x.key !== key))); }
  if (OFF && lsOutbox().length) { lsOutbox().forEach((i) => outboxPut({ at: Date.now(), ...i })); localStorage.removeItem(OUTBOX); }  // the old outbox, moved
  async function deliver(item) {
    if (item.kind) {  // a reaction, an edit or a deletion made offline
      let j;
      try { j = await post(`${BASE}/p/${item.pid}/${item.kind}/`, item.data); } catch (e) { if (offlineErr(e)) setOnline(false); throw e; }
      setOnline(true);
      await dropItem(item.key);
      return j.post;
    }
    const fd = new FormData();
    fd.append("body", item.body); fd.append("client_key", item.key);
    if (item.reply) fd.append("reply_to", item.reply);
    (item.mentions || []).forEach((k) => fd.append("mentions", k));
    if (item.persona) fd.append("persona", item.persona);
    (item.files || []).forEach((f) => fd.append("files", f, f.name || "file"));
    let j;
    try { j = await post(`${BASE}/r/${item.room}/send/`, fd); } catch (e) { if (offlineErr(e)) setOnline(false); throw e; }
    setOnline(true);
    await dropItem(item.key);
    return j.post;
  }
  function showPending(item, failed) {
    let tmp = document.querySelector(`.mx-post[data-key="${item.key}"]`);
    const node = renderPost({ id: 0, kind: "text", by: CFG.desk ? "p:" + item.persona : CFG.me.key, name: CFG.me.name, mine: true, pending: true,
                              failed, body: item.body, files: (item.files || []).map((f) => ({ name: f.name || "file", size: f.size })),
                              t: "", day: "", ms: item.at || Date.now(), reactions: {} });
    node.dataset.key = item.key;
    if (failed) node.title = "Not sent: " + failed;
    if (tmp) tmp.replaceWith(node); else postsEl.appendChild(node);
    return node;
  }
  // Refused for good (an edit too late, a chat left...). Not: signed out (401: the message waits for
  // the sign-in), or asked to wait (408, 409, 429): those stay in the outbox.
  const WAIT = [401, 408, 409, 429];
  const fatal = (e) => !WAIT.includes(e.status) && ((e.status && e.status < 500) || /not in this chat|frozen|Write something|MB in all/.test(e.message));
  let saidSignedOut = false;
  function signedOut(e) {  // kept, and said once; the poll doesn't leave for the sign-in page under it
    if (e.status !== 401) return false;
    if (!saidSignedOut) { saidSignedOut = true; alertSignedOut(); }
    return true;
  }
  function alertSignedOut() {
    const s = $("[data-snack]");
    s.textContent = "You are signed out. Your messages are kept on this device: ";
    const a = el("a", "", "sign in again"); a.href = "/login/?next=" + encodeURIComponent(location.pathname);
    s.appendChild(a); s.hidden = false; clearTimeout(snack.t);
  }
  let flushing = false;
  async function flushOutbox() {
    if (flushing) return;
    flushing = true;
    try {
      for (const item of await outbox()) {
        try {
          const p = await deliver(item);
          const tmp = item.kind ? null : document.querySelector(`.mx-post[data-key="${item.key}"]`);
          if (tmp) tmp.remove();
          if (item.room === open && p) { addPost(p); if (!item.kind) scrollEnd(false); saveRoom(); }
        } catch (e) {
          if (signedOut(e)) break;
          if (fatal(e)) {  // refused (an edit too late, a chat left...): out of the outbox, said
            await dropItem(item.key);
            if (!item.kind) { const tmp = document.querySelector(`.mx-post[data-key="${item.key}"]`); if (tmp) showPending(item, e.message); }
            snack((item.kind ? "Not done: " : "Not sent: ") + e.message);
            if (item.kind && item.room === open) openChat(open, false);  // as the server has it
            continue;
          }
          break;  // still offline: the rest waits, in order
        }
      }
    } finally { flushing = false; }
  }
  if (form) {
    text.addEventListener("input", () => { grow(); typingPing(); mentionMenu(); saveDraft(); paintSend(); });
    text.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey && matchMedia("(pointer: fine)").matches) { e.preventDefault(); form.requestSubmit(); }
      if (e.key === "Escape") { replyTo = null; paintReply(); cancelEdit(); }
    });
    $("[data-file]").addEventListener("change", (e) => {
      const max = CFG.maxMb * 1048576;
      for (const f of e.target.files) files.push(f);
      if (files.reduce((n, f) => n + f.size, 0) > max) { snack(`Files can be ${CFG.maxMb} MB in all.`); files = files.slice(0, -e.target.files.length); }
      e.target.value = ""; paintFiles(); paintSend();
    });
    $("[data-reply-cancel]").onclick = () => { replyTo = null; paintReply(); };
    $("[data-edit-cancel]").onclick = () => { cancelEdit(); text.value = ""; grow(); };
    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      const bodyText = text.value.trim();
      if (!open || (!bodyText && !files.length)) return;
      if (editing) {
        const was = editing;
        cancelEdit(); text.value = ""; grow(); paintSend(); saveDraft();
        await act(was, "edit", { body: bodyText });
        return;
      }
      const item = { key: (crypto.randomUUID ? crypto.randomUUID() : String(Math.random()).slice(2)).replace(/-/g, "").slice(0, 32),
                     room: open, body: bodyText, reply: replyTo ? replyTo.id : null, persona: CFG.desk ? ($("[data-as]") || {}).value : undefined,
                     mentions: pickedMentions.filter((k) => bodyText.includes("@[" + k + "]")), files: files.slice(), at: Date.now() };
      const tmp = showPending(item); scrollEnd(true);
      text.value = ""; grow(); files = []; paintFiles(); paintSend(); replyTo = null; paintReply(); pickedMentions = []; saveDraft();
      await keepItem(item);
      if (flushing) return;  // the outbox is sending: this one goes after the others, in order
      try {
        const p = await deliver(item);
        tmp.remove(); addPost(p); scrollEnd(true); saveRoom();
        if (CFG.desk && openRoom) { openRoom.section = "rest"; paintDesk(openRoom); refreshRooms(); }
      } catch (err) {
        if (signedOut(err)) return;
        if (fatal(err)) { await dropItem(item.key); showPending(item, err.message); snack(err.message); return; }
        if (!OFF && item.files.length) { showPending(item, err.message); snack(err.message); return; }
        snack(OFF || !item.files.length ? "You're offline: it goes as soon as the connection is back." : err.message);
      }
    });
  }
  let lastTyping = 0;
  function typingPing() {
    if (!open || Date.now() - lastTyping < 4000) return;
    lastTyping = Date.now();
    post(`${BASE}/r/${open}/typing/`, {}).catch(() => {});
  }
  // @mentions: typing "@" offers the room's members; picked, the text holds @[key] (shown as @Name).
  let pickedMentions = [];
  function mentionMenu() {
    const box = $("[data-mention]");
    const m = text.value.slice(0, text.selectionStart).match(/@([\w .-]{0,30})$/);
    if (!m || !openRoom || openRoom.kind === "direct") { box.hidden = true; return; }
    const q = m[1].toLowerCase();
    const opts = members.filter((x) => !x.left && x.key !== CFG.me.key && !x.key.startsWith("t:") && x.name.toLowerCase().includes(q)).slice(0, 6);
    box.textContent = "";
    if (!opts.length) { box.hidden = true; return; }
    for (const o of opts) {
      const b = el("button", "", o.name); b.type = "button";
      b.onclick = () => {
        const before = text.value.slice(0, text.selectionStart).replace(/@([\w .-]{0,30})$/, `@[${o.key}] `);
        text.value = before + text.value.slice(text.selectionStart);
        pickedMentions.push(o.key); names[o.key] = o.name; box.hidden = true; text.focus();
      };
      box.appendChild(b);
    }
    box.hidden = false;
  }

  // --- new chat, chat info -------------------------------------------------------------------
  const newDialog = $("[data-new-dialog]");
  let bookList = [], picked = new Set();
  if ($("[data-new]")) $("[data-new]").onclick = async () => {
    picked = new Set(); paintPicked();
    $("[data-new-err]").hidden = true;
    newDialog.showModal();
    try {
      const j = await get(`${BASE}/book/`);
      bookList = j.book;
      const as = $("[data-new-as]");
      if (as) { as.textContent = ""; for (const p of j.personas || []) { const o = el("option", "", p.name + (p.org ? " · " + p.org : "")); o.value = p.local; as.appendChild(o); } }
    } catch (e) { bookList = []; }
    paintBook();
  };
  function paintBook() {
    const q = ($("[data-book-search]").value || "").toLowerCase();
    const ul = $("[data-book]"); ul.textContent = "";
    const kinds = CFG.desk ? { team: "Teams (their shared chat with the persona)", member: "Members", tl: "Team leaders" }
      : { member: "Your team", leader: "Your team leader", persona: "People in the exercise", team: "Other teams" };
    let last = "";
    for (const b of bookList.filter((x) => !q || x.name.toLowerCase().includes(q) || (x.org || "").toLowerCase().includes(q))) {
      if (b.kind !== last) { ul.appendChild(el("li", "mx-book-h", kinds[b.kind] || "")); last = b.kind; }
      const li = el("li");
      const lab = el("label", "mx-bk");
      const cb = el("input"); cb.type = "checkbox"; cb.checked = picked.has(b.key);
      cb.onchange = () => {
        if (CFG.desk) { picked = new Set(cb.checked ? [b.key] : []); $$("input[type=checkbox]", ul).forEach((x) => { if (x !== cb) x.checked = false; }); }
        else cb.checked ? picked.add(b.key) : picked.delete(b.key);
        paintPicked();
      };
      lab.appendChild(cb);
      lab.appendChild(avatar(b.name, b.kind === "persona" ? "#0f7b5f" : "#5f6368", true));
      const t = el("span"); t.appendChild(el("b", "", b.name)); if (b.org) t.appendChild(el("small", "", b.org));
      lab.appendChild(t); li.appendChild(lab); ul.appendChild(li);
    }
    if (!ul.children.length) ul.appendChild(el("li", "mx-empty", "Nobody matches."));
  }
  function paintPicked() {
    const n = picked.size;
    $("[data-group-name]").hidden = n < 2 || !CFG.canGroup;
    $("[data-picked]").textContent = n > 1 ? (CFG.canGroup ? `${n} people: a group` : "Pick one person (members can't start groups)") : "";
    $("[data-new-ok]").disabled = !n || (n > 1 && !CFG.canGroup);
    $("[data-new-ok]").textContent = n > 1 ? "Create group" : "Chat";
  }
  $("[data-book-search]").addEventListener("input", paintBook);
  $("[data-new-form]").addEventListener("submit", async (e) => {
    e.preventDefault();
    const title = picked.size > 1 ? $("[name=title]", newDialog).value : "";
    try {
      const j = await post(`${BASE}/new/`, CFG.desk ? { key: Array.from(picked)[0], persona: $("[data-new-as]").value }
                                                : { keys: Array.from(picked), title });
      newDialog.close();
      await refreshRooms();
      openChat(j.id, true);
    } catch (err) { const x = $("[data-new-err]"); x.textContent = err.message; x.hidden = false; }
  });
  $$("[data-dialog-cancel]").forEach((b) => { b.onclick = (e) => { e.preventDefault(); b.closest("dialog").close(); }; });

  const infoDialog = $("[data-info-dialog]");
  $$("[data-info]").forEach((b) => { b.onclick = () => openInfo(); });
  function openInfo() {
    if (!openRoom) return;
    $("[data-info-title]").textContent = openRoom.name;
    $("[data-info-err]").hidden = true;
    const ul = $("[data-members]"); ul.textContent = "";
    for (const m of members.filter((x) => !x.left || CFG.readonly)) {
      const li = el("li");
      li.appendChild(avatar(m.name, m.colour, true));
      const t = el("span"); t.appendChild(el("b", "", m.name + (m.key === CFG.me.key ? " (you)" : "")));
      const sub = [m.org, m.admin ? "admin" : "", m.key.startsWith("t:") ? "every member of the team" : "", m.left ? "left" : ""].filter(Boolean).join(" · ");
      if (sub) t.appendChild(el("small", "", sub));
      li.appendChild(t);
      if (openRoom.admin && openRoom.kind === "group" && m.key !== CFG.me.key && !m.left) {
        const x = el("button", "mx-pill sm", "Remove"); x.type = "button";
        x.onclick = () => roomAct("remove", { keys: [m.key] });
        li.appendChild(x);
      }
      ul.appendChild(li);
    }
    const acts = $("[data-info-actions]"); acts.textContent = "";
    const btn = (label, fn) => { const b = el("button", "mx-pill", label); b.type = "button"; b.onclick = fn; acts.appendChild(b); };
    if (!CFG.readonly) {
      btn(openRoom.muted ? "Unmute" : "Mute", () => roomAct(openRoom.muted ? "unmute" : "mute"));
      btn(openRoom.pinned ? "Unpin" : "Pin to the top", () => roomAct(openRoom.pinned ? "unpin" : "pin"));
      if (openRoom.kind === "group" && openRoom.admin && openRoom.canPost) {
        btn("Rename", () => { const t = prompt("Group name", openRoom.name); if (t) roomAct("rename", { title: t }); });
        btn("Add people", async () => {
          infoDialog.close();
          picked = new Set(); paintPicked();
          try { bookList = (await get(`${BASE}/book/`)).book.filter((b) => !members.some((m) => m.key === b.key && !m.left)); } catch (e) { bookList = []; }
          newDialog.showModal(); paintBook();
          $("[data-new-ok]").textContent = "Add";
          $("[data-group-name]").hidden = true;
          newDialog.dataset.adding = "1";
        });
      }
      if (openRoom.kind === "group" && openRoom.canPost) btn("Leave the group", () => { if (confirm("Leave this group?")) roomAct("leave"); });
    }
    infoDialog.showModal();
  }
  $("[data-new-form]").addEventListener("submit", async (e) => {
    if (newDialog.dataset.adding !== "1") return;
    e.stopImmediatePropagation();
  }, true);
  $("[data-new-ok]").addEventListener("click", async (e) => {
    if (newDialog.dataset.adding !== "1") return;
    e.preventDefault();
    delete newDialog.dataset.adding;
    newDialog.close();
    await roomAct("add", { keys: Array.from(picked) }, true);
  });
  newDialog.addEventListener("close", () => { delete newDialog.dataset.adding; });
  async function roomAct(act, extra, quiet) {
    try {
      await post(`${BASE}/r/${open}/settings/`, { act, ...(extra || {}) });
      if (infoDialog.open) infoDialog.close();
      if (act === "leave") { closeChat(); rooms = rooms.filter((r) => r.id !== open); }
      await refreshRooms();
      if (open) openChat(open, false);
    } catch (err) {
      if (quiet) snack(err.message); else { const x = $("[data-info-err]"); x.textContent = err.message; x.hidden = false; }
    }
  }

  // --- the poll ------------------------------------------------------------------------------
  async function refreshRooms() {
    let j;
    try { j = await get(`${BASE}/rooms/`); } catch (e) {
      if (!offlineErr(e)) throw e;
      const kept = await kv.get("rooms");  // offline: the rooms as this device last saw them
      if (kept && !rooms.length) { rooms = []; mergeRooms(kept); }
      return;
    }
    if (!j) return;
    rooms = []; mergeRooms(j.rooms);
    kv.put("rooms", j.rooms);
    if (!cursor) cursor = j.c;
  }
  let polling = false, timer = null, fails = 0;
  async function poll() {
    if (polling) return;
    polling = true;
    clearTimeout(timer);
    try {
      if (!cursor) { await refreshRooms(); if (!cursor) throw new Error("offline"); }  // started offline: the list first
      const j = await get(`${BASE.replace(/\/$/, "")}/poll/?c=${cursor}${open ? "&r=" + open : ""}`);
      if (j) {
        cursor = j.c;
        if (j.rooms && j.rooms.length) mergeRooms(j.rooms);
        for (const p of j.posts || []) {
          const pending = document.querySelector(".mx-post[data-key]");
          if (p.mine && pending && !posts.has(p.id)) continue;  // our own, on its way back from send
          const isNew = !posts.has(p.id);
          addPost(p);
          if (isNew) { scrollEnd(false); if (!p.mine) chime(); }
        }
        if (j.seen) for (const [id, n] of Object.entries(j.seen)) { const x = posts.get(Number(id)); if (x && x.data.mine && x.data.seen !== n) { x.data.seen = n; addPost(x.data); } }
        $("[data-typing]").textContent = (j.typing || []).length ? `${j.typing.join(", ")} ${j.typing.length > 1 ? "are" : "is"} typing…` : "";
        if (open && (j.posts || []).length) { markRead(); saveRoom(); }
      } else if ($("[data-typing]").textContent) {
        $("[data-typing]").textContent = "";
      }
      fails = 0;
    } catch (e) { fails++; /* offline: try again later, less often each time */ }
    polling = false;
    // Low bandwidth (PRODUCT-486): slower on a slow or data-saving connection, backing off while
    // the server can't be reached (up to 2 minutes); a 204 answer has no body anyway.
    const c = navigator.connection, slow = !!(c && (c.saveData || /(^|-)2g$/.test(c.effectiveType || "")));
    let gap = document.hidden ? 30000 : open ? (slow ? 5000 : 2000) : (slow ? 15000 : 6000);
    if (fails) gap = Math.min(120000, gap * 2 ** Math.min(fails, 6));
    clearTimeout(timer);  // one chain only, however often poll() was called
    timer = setTimeout(poll, gap);
  }
  document.addEventListener("visibilitychange", () => { if (!document.hidden) { poll(); markRead(); flushOutbox(); } });
  window.addEventListener("online", () => { fails = 0; setOnline(true); flushOutbox(); poll(); });
  window.addEventListener("offline", () => setOnline(false));
  let ctx = null;
  function chime() {
    if (!document.hidden || CFG.readonly) return;
    try {
      ctx = ctx || new (window.AudioContext || window.webkitAudioContext)();
      const o = ctx.createOscillator(), g = ctx.createGain();
      o.frequency.value = 880; g.gain.value = 0.05; o.connect(g); g.connect(ctx.destination);
      o.start(); o.stop(ctx.currentTime + 0.12);
    } catch (e) { /* no sound */ }
  }

  // --- alerts (Web Push, Messenger's own service worker and subscription) ---------------------
  const pushable = !CFG.readonly && !!CFG.vapid && "serviceWorker" in navigator && "PushManager" in window;
  const swReady = "serviceWorker" in navigator ? navigator.serviceWorker.register(CFG.sw, { scope: "/chat/" }).catch(() => null) : Promise.resolve(null);
  const b64 = (s) => Uint8Array.from(atob(s.replace(/-/g, "+").replace(/_/g, "/") + "===".slice((s.length + 3) % 4)), (c) => c.charCodeAt(0));
  async function pushOn() {
    const reg = await swReady;
    if (!reg || !pushable || Notification.permission !== "granted") return false;
    try {
      const key = b64(CFG.vapid);
      let sub = await reg.pushManager.getSubscription();
      sub = sub || await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: key });
      const j = sub.toJSON();
      await post(`/chat/push/`, { endpoint: j.endpoint, p256dh: j.keys.p256dh, auth: j.keys.auth });
      return true;
    } catch (e) { return false; }
  }
  const bar = $("[data-alerts-bar]");
  const ios = /iPad|iPhone|iPod/.test(navigator.userAgent) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
  const standalone = navigator.standalone || matchMedia("(display-mode: standalone)").matches;
  function paintAlerts() {
    if (CFG.readonly || !CFG.vapid) { bar.hidden = true; $("[data-alerts]").hidden = true; return; }
    if (ios && !standalone) {
      $("[data-alerts-text]").textContent = CFG.oneApp ? "Tap Share, then Add to Home Screen, and open SimexOS from your home screen: Messenger is in it, beside Mail."
        : "Tap Share, then Add to Home Screen, and open Messenger from your home screen: it is an app of its own, beside Mail.";
      $("[data-alerts-on]").hidden = true;
      bar.hidden = localStorage.getItem("simex-chat-install") === "1";
      return;
    }
    bar.hidden = !("Notification" in window) || Notification.permission !== "default" || localStorage.getItem("simex-chat-alerts") === "later";
  }
  $("[data-alerts-on]").onclick = async () => {
    const p = await Notification.requestPermission();
    if (p === "granted") { await pushOn(); snack("Alerts are on for this device."); }
    paintAlerts();
  };
  $("[data-alerts-later]").onclick = () => { localStorage.setItem(ios && !standalone ? "simex-chat-install" : "simex-chat-alerts", ios && !standalone ? "1" : "later"); bar.hidden = true; };
  $("[data-alerts]").onclick = async () => {
    if (!("Notification" in window)) { snack("This browser can't show alerts."); return; }
    if (Notification.permission === "granted") { snack((await pushOn()) ? "Alerts are on for this device." : "Alerts need the home-screen app on this device."); return; }
    localStorage.removeItem("simex-chat-alerts"); paintAlerts();
  };
  if (pushable) {
    pushOn();
    navigator.serviceWorker.addEventListener("message", (e) => { if (e.data && e.data.type === "simex-push") poll(); });
    const out = $("form.mx-signout");
    if (out) out.addEventListener("submit", (e) => {  // a shared phone must not show the last person's chats
      if (out.dataset.done) return;
      e.preventDefault(); out.dataset.done = "1";
      const off = (async () => { const reg = await swReady; const sub = reg && await reg.pushManager.getSubscription();
        if (!sub) return;  // off on this device first, then said to the server in a request that outlives the page
        const body = new URLSearchParams({ endpoint: sub.endpoint, off: "1" });
        await sub.unsubscribe().catch(() => {});
        await fetch(`/chat/push/`, { method: "POST", body, keepalive: true, credentials: "same-origin", headers: { ...H, "X-CSRFToken": csrf() } }).catch(() => {}); })();
      Promise.race([off.catch(() => {}), new Promise((r) => setTimeout(r, 2000))]).then(() => out.submit());
    });
  }
  paintAlerts();

  // The first time: Messenger is monitored, said plainly.
  if (!CFG.readonly && !CFG.desk && localStorage.getItem("simex-chat-notice") !== "1") {
    const d = $("[data-notice-dialog]");
    d.addEventListener("close", () => localStorage.setItem("simex-chat-notice", "1"));
    d.showModal();
  }

  // --- start ---------------------------------------------------------------------------------
  // A room's address opens it (the page kept offline may be another room's: the address says which).
  const here = Number((location.pathname.match(/\/r\/(\d+)\/$/) || [])[1]) || CFG.room;
  paintNet();
  refreshRooms().then(() => {
    if (here) openChat(here, false);
    flushOutbox();
    poll();
  }).catch((e) => snack(e.message));
  if (OFF) {
    swReady.then((reg) => { const w = navigator.serviceWorker.controller || (reg && (reg.active || reg.waiting || reg.installing)); if (w) w.postMessage({ type: "hello", uid: CFG.uid, offline: true }); });
    if (navigator.storage && navigator.storage.persist) navigator.storage.persist().catch(() => null);
    // Signing out wipes this device's copy: the chats, the outbox (asked first if anything waits), the page kept.
    document.addEventListener("submit", async (e) => {
      const out = e.target;
      if (!out.matches || !out.matches("form.mx-signout") || out.dataset.offlineDone) return;
      e.preventDefault(); e.stopImmediatePropagation();
      const waiting = (await outboxAll()).filter((i) => !i.kind).length + await waitingIn("simex-mail-offline", "outbox");
      if (waiting && !confirm(`${waiting} message${waiting === 1 ? "" : "s"} on this device (Messenger, Mail's Outbox) ${waiting === 1 ? "hasn't" : "haven't"} been sent yet. Sign out anyway? ${waiting === 1 ? "It" : "They"} will be deleted from this device.`)) return;
      await Promise.race([(async () => {
        const reg = await swReady; const w = navigator.serviceWorker.controller || (reg && reg.active); if (w) w.postMessage({ type: "clear" });
        // SimexOS Mail's copy too (mail_offline.js): signing out here signs out of both.
        for (const k of await caches.keys()) if (k.startsWith("simex-chat-pages") || k.startsWith("simex-mail-pages") || k.startsWith("simex-assistant-pages")) await caches.delete(k);
        if (dbp) (await dbp).close();
        for (const name of [DBN, "simex-mail-offline"]) await new Promise((r) => { const d = indexedDB.deleteDatabase(name); d.onsuccess = d.onerror = d.onblocked = r; });
        Object.keys(localStorage).filter((k) => k.startsWith("simex-chat-draft:")).forEach((k) => localStorage.removeItem(k));
      })().catch(() => null), new Promise((r) => setTimeout(r, 2500))]);
      out.dataset.offlineDone = "1";
      out.requestSubmit ? out.requestSubmit() : out.submit();
    }, true);
  }
})();
