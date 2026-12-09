// Previews of attachments and files (ops/preview.py, PRODUCT-483): a click on an element with
// data-preview (its preview address) opens it in a window over the page; nothing loads before.
// data-preview-kind: pdf | image | text; data-preview-name: the file's name; data-preview-dl:
// where to download it (else the element's href). A click on [data-preview-skip] inside it
// (the chip's download icon) downloads as before. A PDF shows in the browser's own viewer; on a
// phone, whose browser often shows none in a page, its text, with a link to open the PDF.
(function () {
  "use strict";
  if (window.simexPreview) return;
  const phone = () => window.matchMedia && matchMedia("(pointer: coarse) and (max-width: 820px)").matches;
  let box = null, last = null;

  function el(tag, attrs, text) {
    const e = document.createElement(tag);
    for (const k in attrs || {}) e.setAttribute(k, attrs[k]);
    if (text) e.textContent = text;
    return e;
  }
  function withParam(url, value) {
    const u = new URL(url, location.href);
    u.searchParams.set("preview", value);
    return u.pathname + u.search;
  }

  function close() {
    if (!box) return;
    box.remove();
    box = null;
    document.removeEventListener("keydown", onKey, true);
    if (last && last.focus) last.focus();
  }
  function onKey(e) {
    if (e.key === "Escape") { e.preventDefault(); close(); }
  }

  function open(src, kind, name, dl) {
    close();
    last = document.activeElement;
    const asText = kind === "pdf" && phone();
    const back = el("div", { class: "pv-back", "data-pv": "" });
    const dlg = el("div", { class: "pv-box", role: "dialog", "aria-modal": "true", "aria-label": "Preview of " + name });
    const head = el("div", { class: "pv-head" });
    head.appendChild(el("span", { class: "pv-name", title: name }, name));
    const acts = el("span", { class: "pv-acts" });
    const tab = el("a", { class: "pv-btn", href: withParam(src, "1"), target: "_blank", rel: "noopener" },
      asText ? "Open the PDF" : "Open in a new tab");
    const down = el("a", { class: "pv-btn primary", href: dl, download: "" }, "Download");
    const x = el("button", { type: "button", class: "pv-x", "aria-label": "Close the preview", title: "Close (Esc)" }, "×");
    acts.append(tab, down, x);
    head.appendChild(acts);
    const body = el("div", { class: "pv-body pv-" + kind });
    const wait = el("p", { class: "pv-wait" }, "Loading the preview…");
    body.appendChild(wait);
    let view;
    if (kind === "image") {
      view = el("img", { alt: name, src: withParam(src, "1") });
      view.addEventListener("error", () => { wait.textContent = "This picture can't be shown here: download it to open it."; });
    } else {
      // Chrome shows no PDF in a sandboxed frame, so a PDF's frame has none: its answer carries a
      // sandboxing Content-Security-Policy instead. A text preview is our own page, sandboxed both ways.
      view = el("iframe", { title: "Preview of " + name, src: withParam(src, asText || kind !== "pdf" ? "text" : "1") });
      if (asText || kind !== "pdf") view.setAttribute("sandbox", "");
    }
    view.addEventListener("load", () => wait.remove());
    body.appendChild(view);
    dlg.append(head, body);
    back.appendChild(dlg);
    back.addEventListener("click", (e) => { if (e.target === back) close(); });
    x.addEventListener("click", close);
    document.addEventListener("keydown", onKey, true);
    document.body.appendChild(back);
    box = back;
    x.focus();
  }

  document.addEventListener("click", (e) => {
    const t = e.target.closest && e.target.closest("[data-preview]");
    if (!t || e.defaultPrevented || e.button || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    if (e.target.closest("[data-preview-skip]")) return;  // the download icon: download as before
    e.preventDefault();
    open(t.getAttribute("data-preview"), t.getAttribute("data-preview-kind") || "text",
      t.getAttribute("data-preview-name") || "File", t.getAttribute("data-preview-dl") || t.getAttribute("href") || "#");
  });
  window.simexPreview = { open, close };
})();
