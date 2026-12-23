// SimexOS Drive (templates/ops/mail/drive/): the New menu, row menus, the dialogs, and uploading by
// choosing files or dropping them on the page. Everything else is plain forms (views_drive.act).
(function () {
  "use strict";
  const $ = (s, el = document) => el.querySelector(s);
  const $$ = (s, el = document) => Array.from(el.querySelectorAll(s));
  const closeMenus = (except) => $$(".dr-menu").forEach((m) => { if (m !== except) m.hidden = true; });

  const newBtn = $("[data-dr-new]"), newMenu = $("[data-dr-new-menu]");
  if (newBtn) newBtn.onclick = (e) => { e.stopPropagation(); closeMenus(newMenu); newMenu.hidden = !newMenu.hidden; newBtn.setAttribute("aria-expanded", String(!newMenu.hidden)); };
  $$("[data-dr-menu]").forEach((b) => b.onclick = (e) => {
    e.stopPropagation();
    const m = b.nextElementSibling;
    closeMenus(m); m.hidden = !m.hidden; b.setAttribute("aria-expanded", String(!m.hidden));
  });
  document.addEventListener("click", (e) => { if (!e.target.closest(".dr-menu")) closeMenus(); });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeMenus(); });

  // Dialogs: a new folder, a rename (filled from the row's button).
  $$("[data-dr-dialog]").forEach((b) => b.onclick = (e) => {
    e.stopPropagation(); closeMenus();
    const d = $(`[data-dr-dlg="${b.dataset.drDialog}"]`);
    if (!d) return;
    const f = $("form", d);
    if (b.dataset.id) { f.elements.kind.value = b.dataset.kind; f.elements.id.value = b.dataset.id; f.elements.name.value = b.dataset.name || ""; }
    d.showModal();
    const input = f.elements.name; input.focus(); if (b.dataset.name) input.select();
  });
  $$("[data-dr-close]").forEach((b) => b.onclick = () => b.closest("dialog").close());

  // Uploads: the file picker, or files dropped anywhere on the list.
  const form = $("[data-dr-upload-form]"), input = $("[data-dr-files]");
  // Too large a file is said here, before it is sent (the server refuses it too).
  const maxMb = (() => { try { return JSON.parse(document.getElementById("simex-config").textContent).maxMb || 0; } catch (e) { return 0; } })();
  const fits = (files) => {
    const big = maxMb ? Array.from(files).find((f) => f.size > maxMb * 1024 * 1024) : null;
    if (big) window.alert(`“${big.name}” is over ${maxMb} MB: too large for the Drive.`);
    return !big;
  };
  const send = (files) => {
    if (!form || !files || !files.length || !fits(files)) return;
    const dt = new DataTransfer();
    for (const f of files) dt.items.add(f);
    input.files = dt.files;
    form.submit();
  };
  $$("[data-dr-upload]").forEach((b) => b.onclick = (e) => { e.stopPropagation(); closeMenus(); if (input) input.click(); });
  if (input) input.onchange = () => { if (input.files.length && fits(input.files)) form.submit(); else input.value = ""; };
  $$("[data-dr-version]").forEach((i) => i.addEventListener("change", () => { if (i.files.length && !fits(i.files)) i.value = ""; }));
  const drop = $("[data-dr-drop]"), zone = $("[data-dr-dropzone]");
  if (drop && zone) {
    let depth = 0;
    const has = (e) => e.dataTransfer && Array.from(e.dataTransfer.types || []).includes("Files");
    drop.addEventListener("dragenter", (e) => { if (!has(e)) return; e.preventDefault(); depth++; zone.hidden = false; });
    drop.addEventListener("dragover", (e) => { if (has(e)) e.preventDefault(); });
    drop.addEventListener("dragleave", () => { depth = Math.max(0, depth - 1); if (!depth) zone.hidden = true; });
    drop.addEventListener("drop", (e) => { if (!has(e)) return; e.preventDefault(); depth = 0; zone.hidden = true; send(e.dataTransfer.files); });
  }
})();
