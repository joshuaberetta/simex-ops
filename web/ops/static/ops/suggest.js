// Suggest a reply (ops/suggest.py): the persona desk's conversation page and ExCon's reply page;
// and a team leader's own mailbox (ops/suggest_leader.py: the answer, sources and questions only).
// The panel asks for Claude's suggested answer, polls until it is written, and shows the answer
// (to use as the reply) with the notes for the desk: sources, what not to get ahead of.
(() => {
  const panel = document.querySelector("[data-suggest]");
  if (!panel) return;
  const url = panel.dataset.url, out = panel.querySelector("[data-sg-out]"), go = panel.querySelector("[data-sg-go]");
  const promptEl = panel.querySelector("[data-sg-prompt]");
  const target = panel.dataset.thread ? { thread: panel.dataset.thread } : { response: panel.dataset.response };
  const csrf = () => (document.querySelector("[name=csrfmiddlewaretoken]") || {}).value || "";
  let timer = null;
  // Dismissed (or used) suggestions stay hidden in this browser until asked for again.
  const KEY = `simex-sg-hidden:${panel.dataset.mode}`;
  const hidden = () => { try { return JSON.parse(localStorage.getItem(KEY) || "[]"); } catch (e) { return []; } };
  const hide = (id) => { try { localStorage.setItem(KEY, JSON.stringify([id, ...hidden().filter((x) => x !== id)].slice(0, 200))); } catch (e) { /* private mode */ } };
  const unhide = (id) => { try { localStorage.setItem(KEY, JSON.stringify(hidden().filter((x) => x !== id))); } catch (e) { /* private mode */ } };
  const dismiss = (s) => { hide(s.id); render(s); };

  const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
  // The model cites its sources by code ("mail:253", "inject:D1-29"): for people, the source's title, else plain words.
  const REF = /\b(doc|inject|rp|mail|thread|persona):([\w.@+-]*[\w@])/g;
  const WORDS = { mail: "an earlier message", thread: "this conversation", doc: "a Library document" };
  let titles = {};
  const plain = (text) => String(text == null ? "" : text).replace(REF, (m, kind, key) =>
    titles[m] ? `“${titles[m]}”` : WORDS[kind] || `${kind === "rp" ? "role play" : kind} ${key}`);
  const list = (title, items, fmt) => {
    if (!items || !items.length) return null;
    const box = el("div", "sg-sec"); box.append(el("h4", null, title));
    const ul = el("ul"); items.forEach((x) => { const li = el("li"); fmt ? fmt(li, x) : (li.textContent = plain(x)); ul.append(li); });
    box.append(ul); return box;
  };

  const useIt = (s) => {
    const body = s.body.body || "";
    dismiss(s);  // it is in the reply now: out of the way
    if (panel.dataset.mode !== "excon" && window.simexReplyWith) { window.simexReplyWith(String(s.mail || ""), body); return; }
    const ta = document.querySelector("#answer textarea[name=body]");
    if (ta) {
      ta.value = body; ta.focus(); ta.scrollIntoView({ block: "center", behavior: "smooth" });
    }
  };

  const render = (s) => {
    out.replaceChildren();
    go.disabled = false;
    if (!s) return;
    if (s.status !== "running" && hidden().includes(s.id)) {
      const again = el("button", "sg-link", "Show the last suggestion"); again.type = "button";
      again.onclick = () => { unhide(s.id); render(s); };
      out.append(again);
      return;
    }
    if (s.status === "running") {
      go.disabled = true;
      out.append(el("p", "sg-wait", "SimexOS AI is looking things up and writing a suggestion… (usually under a minute)"));
      clearTimeout(timer); timer = setTimeout(load, 3000, s.id);
      return;
    }
    const x = el("button", "sg-x", "×"); x.type = "button"; x.title = "Dismiss this suggestion"; x.setAttribute("aria-label", "Dismiss this suggestion");
    x.onclick = () => dismiss(s);
    out.append(x);
    if (s.status === "failed") { out.append(el("p", "sg-err", `The suggestion failed: ${s.error}`)); return; }
    const b = s.body || {};
    titles = {};
    [...(b.facts || []), ...(b.hold_back || [])].forEach((f) => { if (f.source && f.title) titles[f.source] = f.title; });
    out.append(el("p", "sg-meta", `Suggested ${s.at}${s.user ? ` for ${s.user}` : ""}${s.prompt ? ` · asked: “${s.prompt}”` : ""}. Read it before you send it.`));
    if (b.warnings && b.warnings.length) out.append(list("Check before sending", b.warnings));
    if (b.asks) out.append(el("p", "sg-asks", `What the team asks for: ${plain(b.asks)}`));
    const ans = el("div", "sg-answer");
    ans.append(el("pre", "sg-body", b.body || ""));
    const acts = el("div", "sg-acts");
    const use = el("button", "sg-btn primary", panel.dataset.mode === "excon" ? "Put it in the answer" : "Reply with this");
    use.type = "button"; use.onclick = () => useIt(s);
    const copy = el("button", "sg-btn", "Copy"); copy.type = "button";
    copy.onclick = async () => { try { await navigator.clipboard.writeText(b.body || ""); copy.textContent = "Copied"; } catch (e) { copy.textContent = "Copy failed"; } };
    acts.append(use, copy); ans.append(acts); out.append(ans);
    const hb = list("Don't get ahead of (still to come for this team)", b.hold_back, (li, h) => {
      li.append(el("b", null, h.what)); li.append(document.createTextNode(` · ${h.when || ""} `)); li.append(el("small", "sg-src", `${h.title || plain(h.source)}${h.label ? `: ${h.label}` : ""}`));
    });
    [list("Corrections", b.corrections), list("Not found in the exercise's material", b.not_available), hb].forEach((x) => x && out.append(x));
    if (b.notes) { const n = el("div", "sg-sec"); n.append(el("h4", null, "Notes")); n.append(el("p", null, plain(b.notes))); out.append(n); }
    const q = list("To decide", b.questions); if (q) out.append(q);
    const facts = list("What the answer rests on", b.facts, (li, f) => {
      li.className = `sg-fact ${f.state}`; li.append(document.createTextNode(`${f.fact} `)); li.append(el("small", "sg-src", `${f.title || plain(f.source)}: ${f.label}`));
    });
    if (facts) { const d = el("details", "sg-sec"); d.append(el("summary", null, `What the answer rests on (${b.facts.length})`)); d.append(facts.querySelector("ul")); out.append(d); }
  };

  async function load(id) {
    const q = id ? `${url}${id}/` : `${url}?${new URLSearchParams(target)}`;
    try {
      const r = await fetch(q, { headers: { "x-requested-with": "fetch" }, credentials: "same-origin" });
      if (!r.ok) return;
      const j = await r.json();
      if (!j.ai) { go.disabled = true; go.title = "AI analysis is off (Settings → AI analysis)"; }
      render(j.suggestion);
    } catch (e) { /* offline: try again on the next click */ }
  }

  go.addEventListener("click", async () => {
    go.disabled = true;
    const fd = new FormData();
    Object.entries(target).forEach(([k, v]) => fd.append(k, v));
    fd.append("prompt", promptEl ? promptEl.value : "");
    fd.append("csrfmiddlewaretoken", csrf());
    const r = await fetch(url, { method: "POST", body: fd, headers: { "x-requested-with": "fetch", "X-CSRFToken": csrf() }, credentials: "same-origin" });
    const j = await r.json().catch(() => ({}));
    if (!r.ok) { go.disabled = false; out.replaceChildren(el("p", "sg-err", j.error || "Could not ask for a suggestion.")); return; }
    if (j.suggestion) unhide(j.suggestion.id);  // asked for just now: never behind "Show the last suggestion"
    render(j.suggestion);
  });
  load();
})();
