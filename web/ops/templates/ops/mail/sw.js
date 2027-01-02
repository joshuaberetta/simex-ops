// SimexOS Mail service worker (scope /inbox/): shows the push notification for new mail and opens
// the conversation when it is tapped, and keeps SimexOS Mail working offline (views_inbox.service_worker):
//  - the app's own files (versioned by name in production: a new release, a new cache);
//  - the pages of the signed-in login's mailboxes as they are opened, and those the page asks to
//    save ahead (prefetch: the newest conversations of a list, only those changed since, with the
//    X-Simex-Prefetch header so the server marks nothing read and records nothing), kept per login
//    and wiped when another login uses this browser or on sign-out (mail_offline.js);
//  - a page is always asked of the network first; the device's copy is shown when the network
//    fails, or after NAV_WAIT on a slow one (marked data-offline-copy on <html>, for the page).
// Never ExCon's read-only views (/inbox/as/), never what ExCon or anyone not offline-enabled opens.
const VERSION = "{{ version }}";
const STATIC = `simex-mail-static-${VERSION}`;
const PAGES = "simex-mail-pages";   // + "-" + user id
const META = "simex-mail-meta";
const ONE_APP = {{ one_app|yesno:'true,false' }};  // Settings one_app (ops/launcher.py)
const ASSETS = [{% for a in assets %}"{{ a|escapejs }}"{% if not forloop.last %}, {% endif %}{% endfor %}];
const NAV_WAIT = 4000;              // ms before a slow network gives way to the copy on the device
const MAX_PAGES = 400;              // pages and files kept per login, oldest out first
const MAX_FILE = 8 * 1024 * 1024;   // larger files are not kept
const NEVER = /^\/inbox\/(as\/|go\/|sw\.js|manifest|whatsnew\/|rp\/|desk\/(notices|presence|suggest|chat|network|assign\/board))/;
const FILE = /\/file\/\d+\/$/;      // a mailbox's attachment or picture (mail_file)
const DRAFT = /\/draft\/\d+\/$/;    // a draft, opened into the compose window

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(STATIC).then((c) => c.addAll(ASSETS)).catch(() => null).then(() => self.skipWaiting()));
});
self.addEventListener("activate", (e) => e.waitUntil((async () => {
  for (const k of await caches.keys()) if (k.startsWith("simex-mail-static-") && k !== STATIC) await caches.delete(k);
  await self.clients.claim();
})()));

// --- who this device keeps pages for (a page says, mail_offline.js "hello") ----------------------
let state = null;
async function getState() {
  if (state) return state;
  try { const r = await (await caches.open(META)).match("/inbox/__offline__"); state = r ? await r.json() : {}; }
  catch (e) { state = {}; }
  return state;
}
async function setState(s) {
  state = s;
  await (await caches.open(META)).put("/inbox/__offline__", new Response(JSON.stringify(s), { headers: { "Content-Type": "application/json" } }));
}
async function wipe() {
  for (const k of await caches.keys()) if (k.startsWith(PAGES)) await caches.delete(k);
}
const pagesOf = (uid) => caches.open(`${PAGES}-${uid}`);
const keeping = (st, url) => !!(st.offline && st.uid) && !NEVER.test(url.pathname);

async function store(uid, url, resp, ver) {
  const h = new Headers(resp.headers);
  h.set("X-Saved-At", String(Date.now()));
  if (ver) h.set("X-Ver", ver);
  const body = await resp.blob();
  if (body.size > MAX_FILE) return;
  const c = await pagesOf(uid);
  await c.put(url, new Response(body, { status: resp.status, statusText: resp.statusText, headers: h }));
  const keys = await c.keys();
  for (const k of keys.slice(0, Math.max(0, keys.length - MAX_PAGES))) await c.delete(k);  // oldest first
}

// Only ever a page: a file or picture kept at that address is never shown as one (asCopy makes HTML of it).
const isPage = (r) => !!r && (r.headers.get("Content-Type") || "").includes("text/html");
async function saved(uid, url, home) {
  const c = await pagesOf(uid);
  const u = new URL(url);
  const start = u.pathname === "/inbox/" || u.pathname.startsWith("/inbox/go/");
  // The SimexOS app's start link: its launcher, as last seen.
  if (u.pathname.startsWith("/inbox/go/") && u.searchParams.get("app") === "simexos") {
    const la = await c.match(new URL("/inbox/apps/", u).href);
    if (isPage(la)) return la;
  }
  const hit = (await c.match(url)) ||
    // a conversation saved from another folder's list, or the home-screen app's sign-in link
    (u.pathname.includes("/t/") ? await c.match(url, { ignoreSearch: true }) : null) ||
    (u.pathname.startsWith("/inbox/go/") ? await c.match(new URL("/inbox/", u).href) : null) ||
    // /inbox/ only redirects for some logins (a member's own mailbox in single-mailbox mode, the
    // desk): their mailbox's first page, as the page said (hello's home)
    (start && home ? await c.match(new URL(home, u).href) : null);
  return isPage(hit) ? hit : null;
}

// The copy on the device, as a page: marked so the page says it is a saved copy and how old.
async function asCopy(resp, why) {
  const text = await resp.text();
  const at = resp.headers.get("X-Saved-At") || "";
  return new Response(text.replace("<html", `<html data-offline-copy="${at}" data-offline-why="${why}"`), {
    status: 200, headers: { "Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-store" } });
}

function offlinePage(url) {
  const html = `<!doctype html><html lang="en" data-offline-copy="" data-offline-why="none"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Offline - SimexOS Mail</title>
<style>body{font:16px/1.5 system-ui,sans-serif;margin:0;display:grid;place-items:center;min-height:100vh;background:#f6f8fc;color:#1f1f1f}
main{max-width:420px;padding:32px;text-align:center}h1{font-size:22px;font-weight:500}a{color:#0b57d0}</style></head>
<body><main><h1>You're offline</h1><p>This page isn't saved on this device yet. Pages you have opened in SimexOS Mail are, and you can read them without a connection.</p>
<p><a href="/inbox/">Open your inbox</a> · <a href="${url.pathname}${url.search}">Try again</a></p></main></body></html>`;
  return new Response(html, { status: 200, headers: { "Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-store" } });
}

async function page(e) {
  const req = e.request, url = new URL(req.url);
  const st = await getState();
  const keep = keeping(st, url);
  const net = fetch(req).then(async (r) => {
    const html = (r.headers.get("Content-Type") || "").includes("text/html");
    if (keep && r.status === 200 && r.type === "basic" && html) await store(st.uid, req.url, r.clone());
    return r;
  });
  if (!st.uid || !st.offline) return net;  // nothing kept for this browser: the network as ever
  const copy = () => saved(st.uid, req.url, st.home);
  let timer;
  const slow = new Promise((resolve) => { timer = setTimeout(resolve, NAV_WAIT); });
  try {
    const first = await Promise.race([net, slow.then(() => "slow")]);
    if (first !== "slow") return first;
    const hit = await copy();
    if (hit) { e.waitUntil(net.catch(() => null)); return asCopy(hit, "slow"); }  // the fresh one is still kept
    return await net;
  } catch (err) {
    const hit = await copy();
    return hit ? asCopy(hit, "offline") : offlinePage(url);
  } finally { clearTimeout(timer); }
}

async function data(e) {  // a file or a draft: the network, else the copy kept (opened or saved ahead)
  const req = e.request, url = new URL(req.url);
  const st = await getState();
  if (!keeping(st, url)) return fetch(req);
  try {
    const r = await fetch(req);
    if (r.status === 200) e.waitUntil(store(st.uid, req.url, r.clone()).catch(() => null));
    return r;
  } catch (err) {
    const hit = await (await pagesOf(st.uid)).match(req.url);
    if (hit) return hit;
    if (req.mode === "navigate") return offlinePage(url);  // opened in a tab of its own: a page, not JSON
    return new Response(JSON.stringify({ error: "You're offline, and this isn't saved on this device." }),
      { status: 503, headers: { "Content-Type": "application/json" } });
  }
}

async function staticFile(req) {
  const c = await caches.open(STATIC);
  const hit = await c.match(req, { ignoreSearch: true });
  const fresh = fetch(req).then((r) => { if (r.ok) c.put(req, r.clone()); return r; });
  if (hit) { fresh.catch(() => null); return hit; }
  return fresh;
}

self.addEventListener("fetch", (e) => {
  const req = e.request, url = new URL(req.url);
  if (req.method !== "GET" || url.origin !== self.location.origin) return;
  if (url.pathname.startsWith("/static/")) { e.respondWith(staticFile(req)); return; }
  if (!url.pathname.startsWith("/inbox/")) return;
  // A file (an attachment, a picture in the text, its preview, ops/preview.py) or a draft is never a
  // page, however it is asked for (opened in a new tab, say): it goes out as it was kept, with its
  // own headers (download only, nosniff, its sandbox), never as HTML.
  if (FILE.test(url.pathname) || DRAFT.test(url.pathname)) {
    if (!req.headers.get("X-Simex-Prefetch")) e.respondWith(data(e));
    return;
  }
  if (req.mode === "navigate" && !url.searchParams.has("preview")) e.respondWith(page(e));
});

// --- saving ahead: the newest conversations of a list, and their pictures and files -------------
const queue = [];
let pumping = null;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
async function ahead(url, opts = {}) {
  const st = await getState();
  const u = new URL(url, self.location.origin);
  if (u.origin !== self.location.origin || !keeping(st, u)) return;
  const c = await pagesOf(st.uid);
  const hit = await c.match(u.href);
  if (hit && !opts.force && (opts.ver ? hit.headers.get("X-Ver") === opts.ver
    : opts.file || Date.now() - Number(hit.headers.get("X-Saved-At") || 0) < 10 * 60 * 1000)) return;  // still current
  let r;
  try { r = await fetch(u.href, { credentials: "same-origin", redirect: "manual", headers: { "X-Simex-Prefetch": "1" } }); }
  catch (err) { queue.length = 0; return; }  // offline again: stop
  if (r.status !== 200 || r.type !== "basic") return;
  const html = (r.headers.get("Content-Type") || "").includes("text/html");
  if (html && opts.files !== undefined) {
    const text = await r.clone().text();
    // its pictures (always) and its attachments (when the page says the connection is good)
    const re = /(?:src|href)="([^"]*\/file\/\d+\/)(\?inline=1)?"/g;
    let m;
    while ((m = re.exec(text))) if (m[2] || opts.files) queue.push({ url: new URL(m[1] + (m[2] || ""), u).href, file: true });
  }
  await store(st.uid, u.href, r, opts.ver);
}
function pump() {
  if (!pumping) pumping = (async () => {
    try { while (queue.length) { const it = queue.shift(); await ahead(it.url, it).catch(() => null); await sleep(it.file ? 100 : 300); } }
    finally { pumping = null; }
  })();
  return pumping;
}

self.addEventListener("message", (e) => {
  const d = e.data || {};
  if (d.type === "hello") {
    e.waitUntil((async () => {
      const st = await getState();
      if (String(st.uid || "") !== String(d.uid || "")) { queue.length = 0; await wipe(); }  // another login: nothing of the last one
      const same = String(st.uid || "") === String(d.uid || "");
      const home = typeof d.home === "string" && /^\/inbox\/[\w/-]*$/.test(d.home) ? d.home : "";
      await setState({ uid: d.uid || null, offline: !!d.offline, home: home || (same ? st.home || "" : "") });
    })());
  } else if (d.type === "prefetch") {
    for (const it of d.items || []) if (it && it.url) queue.push({ url: it.url, ver: it.ver || "", file: !!it.file, files: it.thread ? !!d.files : undefined });
    e.waitUntil(pump());
  } else if (d.type === "clear") {  // signing out
    queue.length = 0;
    e.waitUntil((async () => { await wipe(); await setState({}); })());
  }
});

// --- pushes -------------------------------------------------------------------------------------
self.addEventListener("push", (e) => {
  let d = {};
  try { d = e.data ? e.data.json() : {}; } catch (err) { d = { body: e.data && e.data.text() }; }
  e.waitUntil((async () => {
    await self.registration.showNotification(d.title || "SimexOS Mail", {
      body: d.body || "New message", tag: d.tag || "simex-mail", renotify: true, data: { url: d.url || "/inbox/" },
      icon: "{{ icon }}", badge: "{{ icon }}",
    });
    // Open windows refresh their count and chime straight away instead of at the next poll.
    for (const c of await self.clients.matchAll({ type: "window" })) c.postMessage({ type: "simex-push" });
    if (self.navigator.setAppBadge) {
      let n = (await self.registration.getNotifications()).length;
      if (ONE_APP) n = await fetch("/inbox/apps/counts/", { credentials: "same-origin" }).then((r) => r.json()).then((j) => j.badge).catch(() => n);
      try { await self.navigator.setAppBadge(n); } catch (err) { /* no badge support */ }
    }
    // The new mail is saved on the device at once, to read even if the signal is gone by then.
    const st = await getState();
    if (d.url && keeping(st, new URL(d.url, self.location.origin))) { queue.push({ url: new URL(d.url, self.location.origin).href, force: true, files: false }); await pump(); }
  })());
});

self.addEventListener("notificationclick", (e) => {
  e.notification.close();
  const url = new URL((e.notification.data && e.notification.data.url) || "/inbox/", self.location.origin).href;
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
      if (new URL(c.url).origin !== self.location.origin) continue;
      try { await c.focus(); await c.navigate(url); return; } catch (err) { /* not ours to steer: open a new one */ }
    }
    return self.clients.openWindow(url);
  })());
});
