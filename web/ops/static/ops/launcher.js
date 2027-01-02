/* The SimexOS home-screen app's launcher (ops/launcher.html, ops/launcher.py): the one step this
   device still needs (add to the home screen, turn on alerts), the alerts of every app at once, and
   the tiles' counts kept current. */
(function () {
  "use strict";
  const CFG = JSON.parse(document.getElementById("simex-launcher").textContent);
  const $ = (s) => document.querySelector(s);
  const csrf = $('meta[name="csrf-token"]').content;
  const ios = /iPad|iPhone|iPod/.test(navigator.userAgent) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
  const standalone = navigator.standalone || matchMedia("(display-mode: standalone)").matches;
  const canNotify = "Notification" in window;
  const SW = "serviceWorker" in navigator;
  const pushable = !!CFG.vapid && SW && "PushManager" in window && canNotify;
  // Opened as the installed app: from here on the grid button in every app comes back here (apps.js).
  if (standalone) localStorage.setItem("simex-one-app", "1");

  // --- alerts: Mail's service worker and Messenger's, each with a subscription of its own ---------
  const b64 = (s) => Uint8Array.from(atob(s.replace(/-/g, "+").replace(/_/g, "/") + "===".slice((s.length + 3) % 4)), (c) => c.charCodeAt(0));
  const register = (url, scope) => (SW ? navigator.serviceWorker.register(url, { scope }).catch(() => null) : Promise.resolve(null));
  const mailSw = register("/inbox/sw.js", "/inbox/");
  const chatSw = CFG.chat ? register("/chat/sw.js", "/chat/") : Promise.resolve(null);
  // A subscription needs an active worker; ready() waits only for the one of this page's scope.
  const active = (reg) => new Promise((resolve) => {
    if (reg.active) { resolve(reg); return; }
    const w = reg.installing || reg.waiting;
    if (!w) { resolve(reg); return; }
    w.addEventListener("statechange", () => { if (w.state === "activated" || w.state === "redundant") resolve(reg); });
  });
  async function subscribe(ready, app) {
    const reg = await ready;
    if (!reg) return false;
    try {
      await active(reg);
      const key = b64(CFG.vapid);
      let sub = await reg.pushManager.getSubscription();
      const k = sub && sub.options && sub.options.applicationServerKey;
      if (sub && k && new Uint8Array(k).join() !== key.join()) { await sub.unsubscribe(); sub = null; }  // the server key changed
      sub = sub || await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: key });
      const j = sub.toJSON();
      const r = await fetch("/inbox/apps/push/", { method: "POST", credentials: "same-origin",
        headers: { "X-CSRFToken": csrf, "X-Requested-With": "fetch" },
        body: new URLSearchParams({ app, endpoint: j.endpoint, p256dh: j.keys.p256dh, auth: j.keys.auth }) });
      if (r.ok && app === "mail") localStorage.setItem("simex-push", "1");  // mail.js: the worker notifies, not the page
      return r.ok;
    } catch (e) { return false; }
  }
  const muted = () => localStorage.getItem("simex-sound") === "0";  // Mail's bell switched off on this device
  async function alertsOn() {
    if (!pushable || Notification.permission !== "granted") return false;
    const all = await Promise.all([muted() ? true : subscribe(mailSw, "mail"), CFG.chat ? subscribe(chatSw, "chat") : true]);
    return all.every(Boolean);
  }

  // --- the one step this device still needs --------------------------------------------------------
  let prompt = null;
  function paint() {
    const p = canNotify ? Notification.permission : "unsupported";
    const step = ios && !standalone ? "install" : prompt && !standalone && localStorage.getItem("simex-one-later") !== "1" ? "prompt"
      : pushable && p === "default" ? "alerts" : pushable && p === "denied" ? "blocked" : "";
    for (const el of document.querySelectorAll("[data-step]")) el.hidden = el.dataset.step !== step;
    // An iPhone's app may start at the page it was added from: this person's own start link.
    if (step === "install") history.replaceState(null, "", CFG.start);
  }
  window.addEventListener("beforeinstallprompt", (e) => { e.preventDefault(); prompt = e; paint(); });
  window.addEventListener("appinstalled", () => { prompt = null; paint(); });
  $("[data-install]").onclick = async () => { const e = prompt; if (!e) return; prompt = null; e.prompt(); await e.userChoice.catch(() => null); paint(); };
  $("[data-install-later]").onclick = () => { localStorage.setItem("simex-one-later", "1"); paint(); };
  $("[data-alerts-on]").onclick = async () => {
    const p = await Notification.requestPermission();
    if (p === "granted") {
      localStorage.setItem("simex-sound", "1");
      localStorage.setItem("simex-alerts-asked", "1");
      const ok = await alertsOn(), done = $("[data-alerts-done]");
      done.textContent = ok ? "Alerts are on for this device." : "Alerts couldn't be turned on. Check your connection and open SimexOS again.";
      done.hidden = false;
    }
    paint();
  };
  paint();
  alertsOn();  // keeps the server's copy current (another login on this device, a new key)

  // --- the tiles' counts -----------------------------------------------------------------------------
  async function counts() {
    if (document.hidden) return;
    let j;
    try {
      const r = await fetch("/inbox/apps/counts/", { credentials: "same-origin", headers: { "X-Requested-With": "fetch" } });
      if (!r.ok) return;
      j = await r.json();
    } catch (e) { return; }
    for (const [key, n] of Object.entries(j.tiles)) {
      const ic = document.querySelector(`[data-app="${CSS.escape(key)}"] .sx-app-ic`);
      if (!ic) continue;
      let b = ic.querySelector(".sx-app-n");
      if (!n) { if (b) b.remove(); continue; }
      if (!b) { b = document.createElement("span"); b.className = "sx-app-n"; ic.appendChild(b); }
      b.textContent = n; b.setAttribute("aria-label", `${n} unread`);
    }
    if (navigator.setAppBadge) (j.badge ? navigator.setAppBadge(j.badge) : navigator.clearAppBadge()).catch(() => {});
  }
  counts();
  setInterval(counts, 60000);
  document.addEventListener("visibilitychange", counts);
  window.addEventListener("pageshow", (e) => { if (e.persisted) counts(); });
  if (SW) navigator.serviceWorker.addEventListener("message", (e) => { if (e.data && e.data.type === "simex-push") counts(); });

  // --- offline -----------------------------------------------------------------------------------------
  const offline = $("[data-offline]");
  const net = () => { offline.hidden = navigator.onLine !== false && document.documentElement.dataset.offlineCopy === undefined; };
  window.addEventListener("online", net); window.addEventListener("offline", net); net();
  mailSw.then(async (reg) => {
    if (!reg) return;
    await active(reg);
    if (reg.active) reg.active.postMessage({ type: "hello", uid: CFG.uid, offline: !!CFG.offline });
  }).catch(() => null);

  // Messages written offline that still wait in Mail's Outbox or Messenger's.
  const waitingIn = (name) => new Promise((resolve) => {
    if (!window.indexedDB || !indexedDB.databases) { resolve(0); return; }
    indexedDB.databases().then((list) => {
      if (!list.some((d) => d.name === name)) { resolve(0); return; }
      const r = indexedDB.open(name);
      r.onerror = () => resolve(0);
      r.onsuccess = () => {
        const d = r.result;
        if (!d.objectStoreNames.contains("outbox")) { d.close(); resolve(0); return; }
        const q = d.transaction("outbox").objectStore("outbox").getAll();
        q.onsuccess = () => { d.close(); resolve(q.result.filter((i) => !i.kind || i.kind === "send" || i.kind === "draft").length); };
        q.onerror = () => { d.close(); resolve(0); };
      };
    }).catch(() => resolve(0));
  });
  // Signing out or switching login wipes every app's copies on this device; signing out its alerts too
  // (switching takes them along: accounts.js, on the server).
  document.addEventListener("submit", async (e) => {
    const out = e.target;
    if (!out.matches('form[action="/logout/"], form[data-switch]') || out.dataset.done) return;
    e.preventDefault(); e.stopImmediatePropagation();
    const leaving = out.dataset.switch === undefined;
    const n = await waitingIn("simex-mail-offline") + await waitingIn("simex-chat-offline");
    if (n && !confirm(`${n} message${n === 1 ? "" : "s"} on this device ${n === 1 ? "hasn't" : "haven't"} been sent yet. ${leaving ? "Sign out" : "Switch login"} anyway? ${n === 1 ? "It" : "They"} will be deleted from this device.`)) return;
    await Promise.race([(async () => {
      for (const reg of SW ? await navigator.serviceWorker.getRegistrations() : []) {
        if (reg.active) reg.active.postMessage({ type: "clear" });
        const sub = leaving && reg.pushManager ? await reg.pushManager.getSubscription().catch(() => null) : null;
        if (sub) await sub.unsubscribe().catch(() => {});
      }
      if (leaving) localStorage.removeItem("simex-push");
      Object.keys(localStorage).filter((k) => k.startsWith("simex-chat-draft:")).forEach((k) => localStorage.removeItem(k));
      for (const k of Object.keys(sessionStorage)) if (k.startsWith("simex-compose:")) sessionStorage.removeItem(k);
      for (const k of await caches.keys()) if (/^simex-(assistant|mail|chat)-pages/.test(k)) await caches.delete(k);
      for (const name of ["simex-mail-offline", "simex-chat-offline", "simex-compose-keep"]) await new Promise((r) => { const d = indexedDB.deleteDatabase(name); d.onsuccess = d.onerror = d.onblocked = r; });
    })().catch(() => null), new Promise((r) => setTimeout(r, 2500))]);
    out.dataset.done = "1";
    out.requestSubmit ? out.requestSubmit() : out.submit();
  }, true);
})();
