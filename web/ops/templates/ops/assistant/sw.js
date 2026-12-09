// The Assistant's service worker (scope /assistant/, views_assistant.service_worker): the app's own
// files (versioned by name in production), and, so the app opens and the chats can be read with no
// connection, the app's page and the chats' JSON as last fetched, kept per login (the page says who,
// "hello"; wiped for another login or on sign-out). Network first: the device's copy only when the
// network fails. Asking needs the network. Never for a login that isn't offline-enabled.
const CACHE = "simex-assistant-{{ version }}";
const PAGES = "simex-assistant-pages";  // + "-" + user id
const META = "simex-assistant-meta";
const ASSETS = [{% for a in assets %}"{{ a|escapejs }}"{% if not forloop.last %}, {% endif %}{% endfor %}];
const SHELL = /^\/assistant\/(c\/\d+\/)?$/;
const DATA = /^\/assistant\/(chats|chat\/\d+)\/$/;
const MAX_KEPT = 200;

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(ASSETS)).catch(() => null).then(() => self.skipWaiting()));
});
self.addEventListener("activate", (e) => e.waitUntil((async () => {
  for (const k of await caches.keys()) if (k.startsWith("simex-assistant-") && k !== CACHE && !k.startsWith(PAGES) && k !== META) await caches.delete(k);
  await self.clients.claim();
})()));

let state = null;
async function getState() {
  if (state) return state;
  try { const r = await (await caches.open(META)).match("/assistant/__offline__"); state = r ? await r.json() : {}; } catch (e) { state = {}; }
  return state;
}
async function setState(s) {
  state = s;
  await (await caches.open(META)).put("/assistant/__offline__", new Response(JSON.stringify(s), { headers: { "Content-Type": "application/json" } }));
}
async function wipe() { for (const k of await caches.keys()) if (k.startsWith(PAGES)) await caches.delete(k); }
const kept = (uid) => caches.open(`${PAGES}-${uid}`);
async function keep(uid, key, resp) {
  const c = await kept(uid);
  await c.put(key, resp);
  const keys = await c.keys();
  for (const k of keys.slice(0, Math.max(0, keys.length - MAX_KEPT))) await c.delete(k);
}

async function networkFirst(e, key, offline) {
  const st = await getState();
  if (!st.uid || !st.offline) return fetch(e.request);
  try {
    const r = await fetch(e.request);
    if (r.status === 200 && r.type === "basic") e.waitUntil(keep(st.uid, key, r.clone()).catch(() => null));
    return r;
  } catch (err) {
    const hit = await (await kept(st.uid)).match(key);
    if (hit) {
      const h = new Headers(hit.headers); h.set("X-Simex-Offline", "1");
      return new Response(await hit.blob(), { status: 200, headers: h });
    }
    return offline();
  }
}

self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  if (e.request.method !== "GET" || url.origin !== self.location.origin) return;
  if (ASSETS.includes(url.pathname)) {
    e.respondWith(caches.open(CACHE).then(async (c) => {
      const hit = await c.match(e.request, { ignoreSearch: true });
      const fresh = fetch(e.request).then((r) => { if (r.ok) c.put(e.request, r.clone()); return r; }).catch(() => hit);
      return hit || fresh;
    }));
  } else if (e.request.mode === "navigate" && SHELL.test(url.pathname)) {
    e.respondWith(networkFirst(e, "/assistant/", () => new Response(
      "<!doctype html><meta name=viewport content='width=device-width'><title>Offline</title>" +
      "<p style='font:16px system-ui;padding:24px'>You're offline, and the Assistant hasn't been opened on this device yet. Try again once you're connected.</p>",
      { status: 200, headers: { "Content-Type": "text/html; charset=utf-8" } })));
  } else if (DATA.test(url.pathname)) {
    e.respondWith(networkFirst(e, url.pathname, () => new Response(JSON.stringify({ error: "You're offline." }),
      { status: 503, headers: { "Content-Type": "application/json" } })));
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
