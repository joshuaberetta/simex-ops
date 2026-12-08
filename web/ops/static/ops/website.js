// Scenario websites (/web/<key>/): the search box, the menu on phones and the sub-menus' buttons.
(function () {
  function toggle(btn, target, cls) {
    var open = btn.getAttribute("aria-expanded") !== "true";
    btn.setAttribute("aria-expanded", open ? "true" : "false");
    if (cls) target.classList.toggle(cls, open); else target.hidden = !open;
    return open;
  }
  var sBtn = document.querySelector(".kw-search-toggle"), sForm = document.getElementById("kw-search");
  if (sBtn && sForm) sBtn.addEventListener("click", function () {
    if (toggle(sBtn, sForm)) sForm.querySelector("input").focus();
  });
  var mBtn = document.querySelector(".kw-menu-toggle"), nav = document.getElementById("kw-nav");
  if (mBtn && nav) mBtn.addEventListener("click", function () { toggle(mBtn, nav, "open"); });
  document.querySelectorAll(".kw-sub-toggle").forEach(function (b) {
    b.addEventListener("click", function () { toggle(b, b.parentNode, "open"); });
  });
  document.addEventListener("keydown", function (e) {
    if (e.key === "Escape" && sForm && !sForm.hidden) { sForm.hidden = true; sBtn.setAttribute("aria-expanded", "false"); }
  });
})();
