/* SimexOS Mail's search (ops/mail_search.py, PRODUCT-482): the searched words marked in the list's
   rows and in the opened conversation (whose messages holding one are opened). The words come
   from the page (#simex-hl, json_script); only text is marked, never inside links' addresses. */
(function () {
  "use strict";
  function words() {
    const el = document.getElementById("simex-hl");
    if (!el) return [];
    try { return (JSON.parse(el.textContent) || []).filter((w) => w && w.length > 0); } catch (e) { return []; }
  }
  function esc(s) { return s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"); }

  function mark(root, re) {
    let found = 0;
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, {
      acceptNode(n) {
        const p = n.parentNode;
        if (!p || /^(SCRIPT|STYLE|TEXTAREA|MARK|svg|use)$/i.test(p.nodeName) || p.closest("[contenteditable]")) return NodeFilter.FILTER_REJECT;
        re.lastIndex = 0;
        return re.test(n.nodeValue) ? NodeFilter.FILTER_ACCEPT : NodeFilter.FILTER_SKIP;
      },
    });
    const nodes = [];
    while (walker.nextNode()) nodes.push(walker.currentNode);
    nodes.forEach((n) => {
      const text = n.nodeValue, frag = document.createDocumentFragment();
      let last = 0, m;
      re.lastIndex = 0;
      while ((m = re.exec(text))) {
        if (!m[0]) { re.lastIndex++; continue; }
        frag.appendChild(document.createTextNode(text.slice(last, m.index)));
        const mk = document.createElement("mark");
        mk.className = "gm-hl";
        mk.textContent = m[0];
        frag.appendChild(mk);
        last = m.index + m[0].length;
        found++;
      }
      frag.appendChild(document.createTextNode(text.slice(last)));
      n.parentNode.replaceChild(frag, n);
    });
    return found;
  }

  function run() {
    const ws = words();
    if (!ws.length) return;
    const re = new RegExp(ws.map(esc).join("|"), "gi");
    // The list: each row's subject and snippet.
    document.querySelectorAll(".gm-row .gm-s, .gm-row .gm-snip").forEach((el) => mark(el, re));
    // The conversation: subject, bodies and file names; a closed message with a match is opened.
    const subj = document.querySelector(".gm-thread-subject");
    if (subj) mark(subj, re);
    let first = null;
    document.querySelectorAll("article.gm-msg").forEach((art) => {
      let n = 0;
      art.querySelectorAll(".gm-text, .gm-file-name, .gm-msg-snip").forEach((el) => { n += mark(el, re); });
      if (n && art.classList.contains("closed")) { art.classList.remove("closed"); art.classList.add("open"); }
      if (n && !first) first = art.querySelector("mark.gm-hl");
    });
    if (first && !location.hash) first.scrollIntoView({ block: "center" });
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", run); else run();
})();
