// The websites' start page and results (views_website.start / engine): the account menu at the
// top right (the app drawer is apps.js). A click outside or Escape closes it.
(function () {
  "use strict";
  const root = document.querySelector("[data-me]");
  if (!root) return;
  const btn = root.querySelector("[data-me-toggle]"), panel = root.querySelector("[data-me-panel]");
  function open(on) {
    panel.hidden = !on;
    btn.setAttribute("aria-expanded", on ? "true" : "false");
    if (on) (panel.querySelector("a, button") || panel).focus();
  }
  btn.addEventListener("click", (e) => { e.stopPropagation(); open(panel.hidden); });
  document.addEventListener("click", (e) => { if (!panel.hidden && !root.contains(e.target)) open(false); });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !panel.hidden) { open(false); btn.focus(); } });
})();
