// SimexOS Messenger's service worker (scope /chat/, views_messenger.service_worker): its pushes, the
// app's own files (versioned by name in production: a new release, a new cache), and, so the app
// opens with no connection, the app's page and the files and photos seen in it, kept per login
// (the page says who, "hello"; wiped for another login or on sign-out). The chats themselves are
// kept by the page (messenger.js, IndexedDB), never here. Never the read-only views (/chat/team/,
// /chat/desk/), never for a login that isn't offline-enabled.
const CACHE = "simex-messenger-{{ version }}";
const PAGES = "simex-chat-pages";  // + "-" + user id
const META = "simex-chat-meta";
const ONE_APP = {{ one_app|yesno:'true,false' }};  // Settings one_app (ops/launcher.py)
const ASSETS = [{% for a in assets %}"{{ a|escapejs }}"{% if not forloop.last %}, {% endif %}{% endfor %}];
const SHELL = /^\/chat\/(r\/\d+\/)?$/;  // the app's page (a room's address is the same app)
const FILE = /^\/chat\/f\/\d+\/$/;
const NAV_WAIT = 4000;
const MAX_KEPT = 300;

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(ASSETS)).catch(() => null).then(() => self.skipWaiting()));
});
self.addEventListener("activate", (e) => e.waitUntil((async () => {
  for (const k of await caches.keys()) if (k.startsWith("simex-messenger-") && k !== CACHE) await caches.delete(k);
  await self.clients.claim();
})()));

let state = null;
async function getState() {
  if (state) return state;
  try { const r = await (await caches.open(META)).match("/chat/__offline__"); state = r ? await r.json() : {}; } catch (e) { state = {}; }
  return state;
}
async function setState(s) {
  state = s;
  await (await caches.open(META)).put("/chat/__offline__", new Response(JSON.stringify(s), { headers: { "Content-Type": "application/json" } }));
}
async function wipe() { for (const k of await caches.keys()) if (k.startsWith(PAGES)) await caches.delete(k); }
const kept = (uid) => caches.open(`${PAGES}-${uid}`);
async function keep(uid, key, resp) {
  const c = await kept(uid);
  await c.put(key, resp);
  const keys = await c.keys();
  for (const k of keys.slice(0, Math.max(0, keys.length - MAX_KEPT))) await c.delete(k);
}

async function shell(e) {  // network first; the page kept when it fails or is too slow
  const st = await getState();
  const net = fetch(e.request).then(async (r) => {
    if (st.uid && st.offline && r.status === 200 && r.type === "basic") await keep(st.uid, "/chat/", r.clone());
    return r;
  });
  if (!st.uid || !st.offline) return net;
  let timer;
  const slow = new Promise((resolve) => { timer = setTimeout(resolve, NAV_WAIT); });
  const copy = async () => (await kept(st.uid)).match("/chat/");
  try {
    const first = await Promise.race([net, slow.then(() => "slow")]);
    if (first !== "slow") return first;
    const hit = await copy();
    if (hit) { e.waitUntil(net.catch(() => null)); return hit; }
    return await net;
  } catch (err) {
    const hit = await copy();
    if (hit) return hit;
    return new Response("<!doctype html><meta name=viewport content='width=device-width'><title>Offline</title>" +
      "<p style='font:16px system-ui;padding:24px'>You're offline, and Messenger hasn't been opened on this device yet. Try again once you're connected.</p>",
      { status: 200, headers: { "Content-Type": "text/html; charset=utf-8" } });
  } finally { clearTimeout(timer); }
}

async function file(e) {  // a file or photo seen in a chat: kept, to open again offline
  const st = await getState();
  if (!st.uid || !st.offline) return fetch(e.request);
  const c = await kept(st.uid);
  const hit = await c.match(e.request.url);
  if (hit) return hit;  // a posted file never changes
  const r = await fetch(e.request);
  if (r.status === 200 && Number(r.headers.get("Content-Length") || 0) < 8 * 1024 * 1024) e.waitUntil(keep(st.uid, e.request.url, r.clone()).catch(() => null));
  return r;
}

self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  if (e.request.method !== "GET" || url.origin !== self.location.origin) return;
  if (ASSETS.includes(url.pathname)) {
    // Served from the device at once, refreshed behind (in production the names are hashed, so a
    // cached file is never stale; in development the refresh keeps it current).
    e.respondWith(caches.open(CACHE).then(async (c) => {
      const hit = await c.match(e.request, { ignoreSearch: true });
      const fresh = fetch(e.request).then((r) => { if (r.ok) c.put(e.request, r.clone()); return r; }).catch(() => hit);
      return hit || fresh;
    }));
  } else if (e.request.mode === "navigate" && SHELL.test(url.pathname)) {
    e.respondWith(shell(e));
  } else if (FILE.test(url.pathname)) {
    e.respondWith(file(e).catch(() => new Response("", { status: 503 })));
  }
});

self.addEventListener("message", (e) => {
  const d = e.data || {};
  if (d.type === "hello") {
    e.waitUntil((async () => {
      const st = await getState();
      if (String(st.uid || "") !== String(d.uid || "")) await wipe();  // another login: nothing of the last one
      await setState({ uid: d.uid || null, offline: !!d.offline });
    })());
  } else if (d.type === "clear") {
    e.waitUntil((async () => { await wipe(); await setState({}); })());
  }
});

// A pushed room's latest posts into the page's own copy (messenger.js: IndexedDB simex-chat-offline,
// kv "posts:<room>", for this login), as the page would keep them.
const KEEP = 80;
function idb() {
  return new Promise((resolve, reject) => {
    const r = indexedDB.open("simex-chat-offline", 1);
    r.onupgradeneeded = () => { r.result.createObjectStore("kv"); r.result.createObjectStore("outbox", { keyPath: "key" }); };
    r.onsuccess = () => resolve(r.result); r.onerror = () => reject(r.error);
  });
}
async function keepRoom(url) {
  const st = await getState();
  const m = url && new URL(url, self.location.origin).pathname.match(/^\/chat\/r\/(\d+)\/$/);
  if (!m || !st.uid || !st.offline) return;
  const r = await fetch(`/chat/r/${m[1]}/posts/`, { credentials: "same-origin", headers: { "X-Requested-With": "fetch" } });
  if (r.status !== 200) return;
  const j = await r.json();
  const d = await idb();
  await new Promise((resolve, reject) => {
    const t = d.transaction("kv", "readwrite");
    t.objectStore("kv").put({ uid: st.uid, val: { room: j.room, posts: j.posts.slice(-KEEP), more: j.more || j.posts.length > KEEP } }, "posts:" + m[1]);
    t.oncomplete = resolve; t.onerror = () => reject(t.error);
  });
  d.close();
}

self.addEventListener("push", (e) => {
  let d = {};
  try { d = e.data ? e.data.json() : {}; } catch (err) { d = { body: e.data && e.data.text() }; }
  e.waitUntil((async () => {
    await self.registration.showNotification(d.title || "SimexOS Messenger", {
      body: d.body || "New message", tag: d.tag || "simex-chat", renotify: true, data: { url: d.url || "/chat/" },
      icon: "{{ icon }}", badge: "{{ icon }}",
    });
    for (const c of await self.clients.matchAll({ type: "window", includeUncontrolled: ONE_APP })) c.postMessage({ type: "simex-push" });  // the launcher's counts too
    if (self.navigator.setAppBadge) {
      let n = (await self.registration.getNotifications()).length;
      if (ONE_APP) n = await fetch("/inbox/apps/counts/", { credentials: "same-origin" }).then((r) => r.json()).then((j) => j.badge).catch(() => n);
      try { await self.navigator.setAppBadge(n); } catch (err) { /* no badge support */ }
    }
    await keepRoom(d.url).catch(() => null);  // to read it even if the signal is gone when the alert is tapped
  })());
});

self.addEventListener("notificationclick", (e) => {
  e.notification.close();
  const url = new URL((e.notification.data && e.notification.data.url) || "/chat/", self.location.origin).href;
  e.waitUntil((async () => {
    const wins = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
    if (ONE_APP) {  // one installed app holds every SimexOS app: its window goes where the alert points
      const own = new Set((await self.clients.matchAll({ type: "window" })).map((c) => c.id));
      const c = wins.find((w) => new URL(w.url).origin === self.location.origin);
      if (c) {
        // A page of another app isn't this worker's to steer: it is told where to go (apps.js).
        try { await c.focus(); if (own.has(c.id)) await c.navigate(url); else c.postMessage({ type: "simex-open", url }); return; }
        catch (err) { /* gone meanwhile: open a new one */ }
      }
      return self.clients.openWindow(url);
    }
    for (const c of wins) {
      if (!new URL(c.url).pathname.startsWith("/chat/")) continue;
      try { await c.focus(); await c.navigate(url); return; } catch (err) { /* open a new one */ }
    }
    return self.clients.openWindow(url);
  })());
});
