// Small progressive enhancements; every page works without them.
document.addEventListener("click", (e) => {
  const el = e.target.closest("[data-confirm]");
  if (el && !confirm(el.dataset.confirm)) e.preventDefault();
});

document.querySelectorAll("[data-select-all]").forEach((box) => {
  box.addEventListener("change", () => {
    // Only rows you can see: a collapsed day stays out of a bulk action.
    box.closest("form").querySelectorAll('input[name="ids"]').forEach((c) => {
      const day = c.closest("details");
      c.checked = box.checked && (!day || day.open);
    });
  });
});

// Injects: collapsible days, remembered in this browser.
const dayGroups = document.querySelectorAll("details.day[data-day]");
if (dayGroups.length) {
  const KEY = dayGroups[0].dataset.store || "simex.injects.closed";  // People: the teams folded
  const closed = new Set(JSON.parse(localStorage.getItem(KEY) || "[]"));
  const save = () => localStorage.setItem(KEY, JSON.stringify([...closed]));
  dayGroups.forEach((d) => {
    if (dayGroups.length > 1 && closed.has(d.dataset.day)) d.open = false;
    d.addEventListener("toggle", () => {
      if (d.open) closed.delete(d.dataset.day); else closed.add(d.dataset.day);
      save();
    });
  });
  document.querySelectorAll("[data-days]").forEach((b) => b.addEventListener("click", () => {
    dayGroups.forEach((d) => { d.open = b.dataset.days === "open"; });
  }));
}

const check = document.querySelector("[data-domain-check]");
if (check) {
  check.addEventListener("click", async () => {
    const out = document.querySelector("pre.domain");
    out.hidden = false;
    out.textContent = "Checking…";
    try {
      const r = await fetch("/settings/domain/");
      const d = await r.json();
      if (d.error) { out.textContent = d.error; return; }
      const lines = [`${d.name}: ${d.status}`];
      (d.records || []).forEach((x) => lines.push(`${x.status.padEnd(9)} ${x.type.padEnd(5)} ${x.name}  ${x.value}`));
      out.textContent = lines.join("\n");
    } catch (err) { out.textContent = String(err); }
  });
}

// Live clock in the exercise timezone.
const clock = document.querySelector(".clock");
if (clock) {
  const f = new Intl.DateTimeFormat("en-GB", { timeZone: clock.dataset.tz, weekday: "short", day: "2-digit",
    month: "short", hour: "2-digit", minute: "2-digit", second: "2-digit" });
  const tick = () => { clock.textContent = f.format(new Date()); };
  tick();
  setInterval(tick, 1000);
}

// The simulation clock (Settings → Simulation clock): ticks from the time the page was given at
// its speed; ExCon's poll brings it back in line (window.exconSim), e.g. after following an inject.
const simBox = document.querySelector("[data-excon-sim-box]");
if (simBox) {
  const cfgEl = document.getElementById("excon-sim");
  let sim = cfgEl ? JSON.parse(cfgEl.textContent) : null, t0 = Date.now();
  const q = (s) => simBox.querySelector(s);
  const tick = () => {
    if (!sim) return;
    const at = new Date(sim.sim + (Date.now() - t0) * sim.rate);
    const part = (o) => new Intl.DateTimeFormat("en-GB", { timeZone: sim.tz, ...o }).format(at).replace(/,/g, "");
    q("[data-xsim-mon]").textContent = part({ month: "short" });
    q("[data-xsim-day]").textContent = part({ day: "numeric" });
    q("[data-xsim-time]").textContent = part({ hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23" });
    q("[data-xsim-date]").textContent = part({ weekday: "short", day: "numeric", month: "short", year: "numeric" });
    q("[data-xsim-rate]").textContent = sim.rate === 1 ? "" : `×${sim.rate}`;
  };
  window.exconSim = (c) => {
    simBox.hidden = !c;
    const off = document.querySelector("[data-excon-sim-off]");
    if (off) off.hidden = !!c;
    if (c) { sim = c; t0 = Date.now(); tick(); }
  };
  tick();
  setInterval(tick, 1000);
}

// Grade page: copy the AI's suggested points into the radios (the grader still saves).
const fill = document.querySelector("[data-ai-fill]");
if (fill) {
  fill.addEventListener("click", () => {
    document.querySelectorAll("[data-ai-score]").forEach((tag) => {
      const radio = document.querySelector(`input[name="${tag.dataset.aiScore}"][value="${tag.dataset.value}"]`);
      if (radio) radio.checked = true;
    });
  });
}

// ExCon's Notifications panel, kept up to date without reloading: new replies, AI flags that
// need attention, failed and overdue injects, finished background jobs. Read and dismissed on
// the server, per ExCon user. Something new also gets a short toast (panel closed), a chime,
// a desktop notification and the tab title / icon.
const panel = document.getElementById("notices");
if (window.simexNotify && panel) {
  const N = window.simexNotify;
  const box = document.getElementById("toasts");
  const btn = document.querySelector("[data-alerts]");
  const toggle = document.querySelector("[data-nt-toggle]");
  const list = panel.querySelector("[data-nt-list]"), empty = panel.querySelector("[data-nt-empty]");
  const pin = panel.querySelector("[data-nt-pin]");
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const csrf = () => (document.querySelector('[name="csrfmiddlewaretoken"]') || {}).value || "";
  const post = (url, data) => fetch(url, { method: "POST", body: new URLSearchParams(data || {}), credentials: "same-origin",
                                           headers: { "X-CSRFToken": csrf() } });
  const paint = () => {
    if (!btn) return;
    const on = N.enabled(), denied = N.permission() === "denied";
    btn.textContent = on ? "Alerts on" : "Alerts off";
    btn.classList.toggle("primary", on && N.permission() === "granted");
    btn.title = !on ? "Click to turn on sound and desktop notifications for new replies"
      : denied ? "Sound on; desktop notifications are blocked in this browser's site settings"
      : N.permission() === "granted" ? "Sound and desktop notifications on (click to mute)" : "Sound on; click to allow desktop notifications";
  };
  if (btn) btn.onclick = async () => {
    if (N.enabled() && N.permission() === "default") { await N.ask(); N.beep(); }
    else { N.setEnabled(!N.enabled()); if (N.enabled()) { await N.ask(); N.beep(); } }
    paint();
  };
  paint();

  // --- the panel ---
  const ICON = { reply: "✉", flag: "⚑", delivery: "⚠", system: "⚙" };
  let items = [], version = "", kind = localStorage.getItem("excon-notices-kind") || "";
  const pinned = () => document.body.classList.contains("nt-pinned");
  const isOpen = () => !panel.hidden;
  function show(on) {
    panel.hidden = !on;
    toggle.setAttribute("aria-expanded", String(on));
    toggle.classList.toggle("on", on);
    if (on) box.replaceChildren();
  }
  function setPinned(on) {
    document.body.classList.toggle("nt-pinned", on);
    localStorage.setItem("excon-notices-pinned", on ? "1" : "0");
    pin.setAttribute("aria-pressed", String(on));
    pin.title = on ? "Unpin (close it when you click elsewhere)" : "Keep open beside the page";
    if (on) show(true);
  }
  const ago = (iso) => {
    const s = Math.max(0, (Date.now() - new Date(iso)) / 1000);
    if (s < 60) return "just now";
    if (s < 3600) return `${Math.floor(s / 60)} min ago`;
    if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
    return new Date(iso).toLocaleDateString("en-GB", { day: "2-digit", month: "short" });
  };
  function render() {
    const shown = items.filter((n) => !kind || n.kind === kind);
    panel.querySelectorAll("[data-nt-kind]").forEach((b) => b.classList.toggle("on", b.dataset.ntKind === kind));
    list.innerHTML = shown.map((n) => `
      <li class="nt-item ${n.kind}${n.read ? "" : " unread"}" data-id="${n.id}">
        <a href="${esc(n.url || "#")}" title="${new Date(n.at).toLocaleString("en-GB")}">
          <span class="nt-ic" aria-hidden="true">${ICON[n.kind] || "•"}</span>
          <span class="nt-text"><span class="nt-title">${esc(n.title)}</span>
            ${n.body ? `<span class="nt-body">${esc(n.body)}</span>` : ""}
            ${n.note ? `<span class="nt-note">${esc(n.note)}</span>` : ""}
            <span class="nt-time">${ago(n.at)}</span></span>
        </a>
        <button type="button" class="x" data-nt-dismiss="${n.id}" aria-label="Dismiss" title="Dismiss">✕</button>
      </li>`).join("");
    empty.hidden = shown.length > 0;
  }
  function count(n) {
    const b = toggle.querySelector("[data-nt-count]");
    b.textContent = n > 99 ? "99+" : n;
    b.hidden = !n;
  }

  toggle.onclick = (e) => { e.stopPropagation(); show(!isOpen()); };
  pin.onclick = () => setPinned(!pinned());
  panel.querySelector("[data-nt-close]").onclick = () => { if (pinned()) setPinned(false); show(false); };
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && isOpen() && !pinned()) show(false); });
  document.addEventListener("click", (e) => {
    // (a dismissed row is already gone from the page when this runs)
    if (isOpen() && !pinned() && e.target.isConnected && !panel.contains(e.target) && !e.target.closest("#toasts")) show(false);
  });
  panel.querySelectorAll("[data-nt-kind]").forEach((b) => b.onclick = () => {
    kind = b.dataset.ntKind;
    localStorage.setItem("excon-notices-kind", kind);
    render();
  });
  list.addEventListener("click", async (e) => {
    const x = e.target.closest("[data-nt-dismiss]");
    if (x) {
      e.preventDefault();
      items = items.filter((n) => String(n.id) !== x.dataset.ntDismiss);
      render();
      await post(`/excon/notices/${x.dataset.ntDismiss}/dismiss/`);
      poll();
      return;
    }
    const a = e.target.closest("a");
    if (a && a.getAttribute("href") === "#") e.preventDefault();
  });
  const all = (url, label) => async () => {
    const what = kind ? panel.querySelector(`[data-nt-kind="${kind}"]`).textContent.toLowerCase() : "notifications";
    if (label && !confirm(`${label} ${what}?`)) return;
    await post(url, { kind });
    poll();
  };
  panel.querySelector("[data-nt-readall]").onclick = all("/excon/notices/read-all/");
  panel.querySelector("[data-nt-clear]").onclick = all("/excon/notices/clear/", "Clear all");
  if (pinned()) setPinned(true);
  setInterval(render, 30000);  // "3 min ago"

  function toast(n, more) {
    if (isOpen()) return;
    const el = document.createElement(n.url ? "a" : "div");
    el.className = "toast " + n.kind;
    if (n.url) el.href = n.url;
    el.innerHTML = `<b>${esc(n.title)}</b>${n.body ? `<div>${esc(n.body)}</div>` : ""}${n.note ? `<div class="muted">${esc(n.note)}</div>` : ""}`
      + (more ? `<div class="muted more">and ${more} more in Notifications</div>` : "")
      + '<button type="button" class="x" aria-label="Close">✕</button>';
    el.querySelector(".x").onclick = (e) => { e.preventDefault(); e.stopPropagation(); el.remove(); };
    box.prepend(el);
    while (box.children.length > 2) box.lastChild.remove();
    setTimeout(() => el.remove(), 6000);
  }

  // Which notices this browser has already alerted about, shared by every ExCon tab
  // (localStorage), so moving between pages neither repeats nor misses an alert.
  const SEEN = "excon-notice-seen";
  function alertNew() {
    const max = Math.max(0, ...items.map((n) => n.id));
    const seen = localStorage.getItem(SEEN);
    if (seen === null || max < Number(seen)) { localStorage.setItem(SEEN, max); return; }  // first visit, or data restored
    const fresh = items.filter((n) => n.id > Number(seen) && !n.read);
    if (max > Number(seen)) localStorage.setItem(SEEN, max);
    if (!fresh.length) return;
    toast(fresh[0], fresh.length - 1);  // one card for the newest, with a count: never a stack over the page
    const loud = fresh.filter((n) => n.kind !== "system" || n.title.startsWith("The scheduler"));
    const first = ["flag", "delivery", "reply", "system"].map((k) => loud.find((n) => n.kind === k)).find(Boolean);
    if (first) N.alert({ title: first.title + (loud.length > 1 ? ` (+${loud.length - 1})` : ""), body: first.body,
                         url: first.url ? location.origin + first.url : "", tag: `notice-${first.id}`, flashText: first.title });
  }

  async function poll() {
    try {
      const r = await fetch(`/excon/poll/?v=${encodeURIComponent(version)}`, { credentials: "same-origin" });
      if (!r.ok) return;
      const j = await r.json();
      if (j.notices) { items = j.notices; version = j.v; render(); alertNew(); }
      count(j.unread);
      if ("clock" in j && window.exconSim) window.exconSim(j.clock);
      // the Replies tab badge and the tab title / icon
      const tab = document.querySelector('.tabs a[href="/replies/"]');
      if (tab) {
        let b = tab.querySelector(".badge");
        if (j.new && !b) { b = document.createElement("span"); b.className = "badge"; tab.append(" ", b); }
        if (b) { b.textContent = j.new; b.hidden = !j.new; }
      }
      N.title(j.unread);
      N.favicon(j.unread, "#17202c");
    } catch (e) { /* offline: next time */ }
  }
  poll();
  setInterval(poll, 10000);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) poll(); });
}

// ExCon's side menu (_sidenav.html): which groups are open is remembered in this browser; the
// page's own group stays open. Under 900px the menu button slides it in.
const sideNav = document.getElementById("sidenav");
if (sideNav) {
  const groups = [...sideNav.querySelectorAll("details[data-sn]")];
  const save = () => localStorage.setItem("simex.nav.open", groups.filter((d) => d.open).map((d) => d.dataset.sn).join(","));
  groups.forEach((d) => d.addEventListener("toggle", save));
  sideNav.querySelectorAll("[data-sn-all]").forEach((b) => b.addEventListener("click", () => {
    groups.forEach((d) => { d.open = b.dataset.snAll === "open" || d.hasAttribute("data-here"); });
    save();
  }));
  const toggle = document.querySelector("[data-sn-toggle]");
  const show = (on) => { document.body.classList.toggle("sn-open", on); if (toggle) toggle.setAttribute("aria-expanded", on ? "true" : "false"); };
  if (toggle) toggle.addEventListener("click", (e) => { e.stopPropagation(); show(!document.body.classList.contains("sn-open")); });
  document.addEventListener("click", (e) => {
    if (document.body.classList.contains("sn-open") && !sideNav.contains(e.target)) show(false);
  });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") show(false); });
  const here = sideNav.querySelector("a.on");
  // The menu's own scroll only: scrollIntoView would move the page as well and cut its top.
  if (here) {
    const box = sideNav.getBoundingClientRect(), at = here.getBoundingClientRect();
    if (at.bottom > box.bottom || at.top < box.top) sideNav.scrollTop += at.top - box.top - box.height / 2 + at.height / 2;
  }
}

// One way to give typed text back (every ExCon form that posts): what a form held when it was sent
// is kept in this tab; if the page that comes back says it was refused (a red or yellow notice),
// the form is filled again as it was (files can't be), the reason is repeated beside its button
// and the form is brought on screen. A page that comes back without a refusal forgets it.
(() => {
  const KEY = "simex-typed", SKIP = /^(csrfmiddlewaretoken|confirm)$|pass|secret|token/i;
  const fields = (f) => [...f.elements].filter((el) => el.name && !SKIP.test(el.name)
    && !["file", "hidden", "password", "submit", "button"].includes(el.type));
  const idOf = (f) => (f.getAttribute("action") || location.pathname).split("#")[0];
  let was = null;
  try { was = JSON.parse(sessionStorage.getItem(KEY) || "null"); sessionStorage.removeItem(KEY); } catch (e) { /* no storage */ }
  const refused = [...document.querySelectorAll(".flash.error, .flash.warn")];
  const form = was && Date.now() - was.at < 120000 && [...document.forms].find((f) => idOf(f) === was.action && (f.method || "").toLowerCase() === "post");
  if (form && (refused.length || form.hasAttribute("data-dirty"))) {
    fields(form).forEach((el) => {
      const v = was.values[el.name];
      if (v === undefined) { if (el.type === "checkbox" || el.type === "radio") el.checked = false; return; }
      if (el.type === "checkbox" || el.type === "radio") el.checked = v.includes(el.value);
      else if (el.multiple) [...el.options].forEach((o) => { o.selected = v.includes(o.value); });
      else el.value = v[0];
    });
    const btn = form.querySelector("button:not([type=button]), input[type=submit]");
    if (refused.length && btn) {
      const why = document.createElement("div");
      why.className = "flash error given-back";
      why.setAttribute("role", "alert");
      const said = refused.map((x) => x.textContent.trim()).join(" ");
      why.textContent = said + (/What you typed/.test(said) ? "" : form.querySelector("input[type=file]") ? " What you typed is back; choose any files again." : " What you typed is back.");
      btn.before(why);
    }
    const open = form.closest("details"); if (open) open.open = true;
    form.dispatchEvent(new CustomEvent("simex-given-back", { bubbles: true }));
    setTimeout(() => (form.querySelector(".given-back") || form).scrollIntoView({ block: "center" }), 0);
  }
  // Accepted, and the page came back at a form far down it (a follow-up, an invitation): the green
  // line is at the top, off screen, so it is repeated beside the form's button.
  const done = [...document.querySelectorAll(".flash.ok")];
  if (form && !refused.length && done.length && !form.hasAttribute("data-dirty")) {
    const btn = form.querySelector("button:not([type=button]), input[type=submit]");
    const far = form.getBoundingClientRect().top + window.scrollY > window.innerHeight;
    if (btn && (far || (location.hash && form.id === location.hash.slice(1)))) {
      const ok = document.createElement("div");
      ok.className = "flash ok given-back";
      ok.setAttribute("role", "status");
      ok.textContent = done.map((x) => x.textContent.trim()).join(" ");
      btn.before(ok);
      setTimeout(() => ok.scrollIntoView({ block: "center" }), 0);
    }
  }
  document.addEventListener("submit", (e) => {
    const f = e.target;
    if (!f || (f.method || "").toLowerCase() !== "post" || f.hasAttribute("data-no-giveback")) return;
    const values = {};
    fields(f).forEach((el) => {
      if ((el.type === "checkbox" || el.type === "radio") && !el.checked) { values[el.name] = values[el.name] || []; return; }
      if (el.multiple) { values[el.name] = [...el.selectedOptions].map((o) => o.value); return; }
      (values[el.name] = values[el.name] || []).push(el.value);
    });
    try { sessionStorage.setItem(KEY, JSON.stringify({ action: idOf(f), at: Date.now(), values })); } catch (err) { /* too large or no storage: nothing kept */ }
  }, true);
})();

// Text typed into a form marked data-keep isn't lost by another button on the page: a form marked
// data-saves-first (Schedule, Send, Send test) saves it first and then acts on what was saved; any
// other form asks; leaving the page asks too.
(() => {
  const keep = [...document.querySelectorAll("form[data-keep]")];
  if (!keep.length) return;
  const dirty = new Set();
  let leaving = false;
  keep.forEach((f) => ["input", "change"].forEach((ev) => f.addEventListener(ev, () => dirty.add(f))));
  // Text given back after a refused save (the server's data-dirty, or simexGiveBack below) is
  // typed text too: it was never saved.
  keep.forEach((f) => { if (f.hasAttribute("data-dirty")) dirty.add(f); });
  document.addEventListener("simex-given-back", (e) => { if (keep.includes(e.target)) dirty.add(e.target); });
  document.addEventListener("submit", (e) => {
    const f = e.target;
    if (e.defaultPrevented) return;
    const others = [...dirty].filter((x) => x !== f);
    if (!others.length) { leaving = true; return; }
    if (f.hasAttribute("data-saves-first")) {
      e.preventDefault();
      const by = e.submitter;
      Promise.all(others.map((o) => fetch(o.action, { method: "POST", body: new FormData(o), credentials: "same-origin",
                                                      headers: { "X-Requested-With": "fetch" } })
        .then(async (r) => { if (r.status === 409) throw new Error(await r.text()); if (!r.ok) throw new Error(""); })))
        .then(() => {
          dirty.clear(); leaving = true;
          if (by && by.name) { const h = document.createElement("input"); h.type = "hidden"; h.name = by.name; h.value = by.value; f.append(h); }
          f.submit();
        })
        .catch((err) => alert((err && err.message ? err.message + "\n\n" : "")
          + "Your changes couldn't be saved, so nothing was sent or scheduled. What you typed is still here."));
      return;
    }
    if (!confirm("You have changes on this page that aren't saved. Go on without saving them?")) { e.preventDefault(); return; }
    leaving = true;
  });
  window.addEventListener("beforeunload", (e) => { if (dirty.size && !leaving) { e.preventDefault(); e.returnValue = ""; } });
})();

// The Injects list opens at the next inject to send, when it is further down than the screen shows.
(function () {
  var next = document.querySelector("tr#next");
  if (!next || location.hash) return;
  var day = next.closest("details");
  if (day) day.open = true;
  var r = next.getBoundingClientRect();
  if (r.bottom > window.innerHeight) window.scrollTo(0, window.scrollY + r.top - window.innerHeight / 3);
})();

// A table wider than its place gets a scroll of its own (.scroll), so the page never scrolls
// sideways: checked on load and when the window changes.
(function () {
  function fit() {
    document.querySelectorAll("main table").forEach(function (t) {
      if (t.closest(".scroll") || t.closest("table") !== t) return;
      var box = t.parentElement;
      if (t.scrollWidth <= box.clientWidth + 1 && t.getBoundingClientRect().right <= document.documentElement.clientWidth) return;
      var w = document.createElement("div");
      w.className = "scroll auto";
      t.before(w); w.append(t);
    });
  }
  fit();
  window.addEventListener("resize", fit);
  window.addEventListener("load", fit);
})();

// A box marked data-ask-empty asks before its form is sent with it empty (Compose's subject).
document.addEventListener("submit", function (e) {
  var el = e.target.querySelector && e.target.querySelector("[data-ask-empty]");
  if (el && !el.value.trim() && !confirm(el.getAttribute("data-ask-empty"))) { e.preventDefault(); e.stopImmediatePropagation(); el.focus(); }
}, true);

// The inject page's sender: the list (by name) and the username box always say the same, whichever
// was changed and whatever a refused save gave back; the grey Sender name and the SimexOS Mail
// address follow at once.
(() => {
  const pick = document.querySelector("[data-sender-pick]");
  if (!pick) return;
  const box = pick.form.elements.sender_local, name = pick.form.querySelector("[data-sender-name]"),
    inapp = pick.form.querySelector("[data-sender-inapp]");
  const sync = () => {
    const v = box.value.trim().toLowerCase();
    const o = [...pick.options].find((x) => x.value && x.value.toLowerCase() === v);
    pick.value = o ? o.value : "";
    if (name) name.placeholder = o ? o.dataset.name || o.value : "from the Senders list";
    if (inapp) {
      inapp.hidden = !o || !o.dataset.inapp || inapp.hasAttribute("data-off");
      inapp.querySelector("span").textContent = o ? o.dataset.inapp || "" : "";
    }
  };
  pick.addEventListener("change", () => {
    if (!pick.value) return;
    box.value = pick.value;
    box.dispatchEvent(new Event("input", { bubbles: true }));
  });
  box.addEventListener("input", sync);
  box.addEventListener("change", sync);
  document.addEventListener("simex-given-back", sync);
  sync(); setTimeout(sync, 0);  // also after the browser's own refill of the form
})();
