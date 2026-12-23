// The recorder (templates/ops/recordings/record.html, ops/recordings.py): a role player or a team
// trainer records a call, VTC or meeting from the phone's microphone (MediaRecorder; the screen
// kept awake), or picks a recording, and it is uploaded with progress, tried again on failure, and
// offered to save on the device if it still can't go.
(() => {
  const form = document.querySelector("[data-rec]");
  if (!form) return;
  const $ = (s) => form.querySelector(s);
  const consent = $("[data-rec-consent]"), start = $("[data-rec-start]"), stop = $("[data-rec-stop]");
  const time = $("[data-rec-time]"), level = $("[data-rec-level]"), status = $("[data-rec-status]"), pick = $("[data-rec-file]");
  let rec = null, chunks = [], began = null, timer = null, lock = null, stream = null, audioCtx = null;

  const say = (html, kind) => { status.hidden = false; status.className = "rec-status" + (kind ? " " + kind : ""); status.innerHTML = html; };
  const fmt = (s) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`;
  consent.addEventListener("change", () => { start.disabled = !consent.checked; });
  start.disabled = !consent.checked;

  const type = () => ["audio/webm;codecs=opus", "audio/webm", "audio/mp4", "audio/ogg;codecs=opus"]
    .find((t) => window.MediaRecorder && MediaRecorder.isTypeSupported && MediaRecorder.isTypeSupported(t)) || "";

  function meter(s) {  // how loud it is: so the recorder sees the phone hears the room
    try {
      audioCtx = new (window.AudioContext || window.webkitAudioContext)();
      const an = audioCtx.createAnalyser(); an.fftSize = 512;
      audioCtx.createMediaStreamSource(s).connect(an);
      const buf = new Uint8Array(an.fftSize);
      const tick = () => {
        if (!rec) return;
        an.getByteTimeDomainData(buf);
        let peak = 0; for (const v of buf) peak = Math.max(peak, Math.abs(v - 128));
        level.style.width = `${Math.min(100, peak * 1.6)}%`;
        requestAnimationFrame(tick);
      };
      tick();
    } catch (e) { /* no meter: recording still works */ }
  }

  start.addEventListener("click", async () => {
    if (!consent.checked) return;
    if (!navigator.mediaDevices || !window.MediaRecorder) { say("This browser can't record. Use <b>upload a recording</b> with the phone's own recorder app instead.", "err"); return; }
    try { stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } }); }
    catch (e) { say("The microphone wasn't allowed. Allow it for this site in the browser's settings, then try again.", "err"); return; }
    const t = type();
    rec = new MediaRecorder(stream, t ? { mimeType: t, audioBitsPerSecond: 32000 } : { audioBitsPerSecond: 32000 });
    chunks = [];
    rec.ondataavailable = (e) => { if (e.data && e.data.size) chunks.push(e.data); };
    rec.onstop = () => finish(t);
    rec.start(5000);
    began = new Date();
    form.classList.add("on");
    start.hidden = true; stop.hidden = false; status.hidden = true;
    timer = setInterval(() => { time.textContent = fmt((Date.now() - began) / 1000); }, 500);
    meter(stream);
    awake();
  });
  // The screen kept on while recording. The browser drops the lock whenever the page is hidden (a
  // call coming in, another app for a moment): asked for again when it is back.
  async function awake() {
    try { if (navigator.wakeLock && rec && rec.state === "recording") lock = await navigator.wakeLock.request("screen"); } catch (e) { lock = null; }
  }
  document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible") awake(); });
  const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  stop.addEventListener("click", () => { if (rec && rec.state !== "inactive") rec.stop(); });

  // Leaving the page while recording loses it: ask first.
  window.addEventListener("beforeunload", (e) => { if (rec && rec.state === "recording") { e.preventDefault(); e.returnValue = ""; } });

  function finish(t) {
    clearInterval(timer);
    form.classList.remove("on");
    stream && stream.getTracks().forEach((x) => x.stop());
    if (audioCtx) audioCtx.close();
    if (lock) { lock.release().catch(() => {}); lock = null; }
    const seconds = Math.round((Date.now() - began) / 1000);
    const mime = (t || (chunks[0] && chunks[0].type) || "audio/webm").split(";")[0];
    const ext = mime.includes("mp4") ? "m4a" : mime.includes("ogg") ? "ogg" : "webm";
    const blob = new Blob(chunks, { type: mime });
    rec = null; level.style.width = "0";
    start.hidden = false; stop.hidden = true;
    const stamp = began.toISOString().slice(0, 16).replace(/[:T]/g, "-");
    send(new File([blob], `recording-${stamp}.${ext}`, { type: mime }), seconds, began);
  }

  pick.addEventListener("change", () => {
    const f = pick.files[0]; pick.value = "";
    if (!f) return;
    if (!consent.checked) { say("Tick <b>I told the team</b> first.", "err"); return; }
    send(f, 0, new Date(f.lastModified || Date.now()));
  });

  function send(file, seconds, at, tries = 0) {
    const fd = new FormData(form);
    fd.set("consent", consent.checked ? "1" : "0");
    fd.append("audio", file, file.name);
    fd.append("seconds", String(seconds || 0));
    fd.append("started_at", at.toISOString());
    const x = new XMLHttpRequest();
    x.open("POST", location.pathname + location.search);
    say(`Sending ${esc(file.name)} (${Math.max(1, Math.round(file.size / 1024))} KB)… <progress max="100" value="0"></progress>`);
    x.upload.onprogress = (e) => { const p = status.querySelector("progress"); if (p && e.lengthComputable) p.value = Math.round(100 * e.loaded / e.total); };
    x.onload = () => {
      let j = {}; try { j = JSON.parse(x.responseText); } catch (e) { /* not JSON */ }
      if (x.status === 200 && j.ok) {
        say(`Sent to Exercise Control${seconds ? ` (${fmt(seconds)})` : ""}.${j.status === "queued" ? " It will be transcribed in a few minutes." : ""}`, "ok");
        consent.checked = false; start.disabled = true;  // the next conversation: tell the team again
      } else if (x.status >= 500 && tries < 2) setTimeout(() => send(file, seconds, at, tries + 1), 3000);
      else failed(file, j.error || `The server said ${x.status}.`, seconds, at);
    };
    x.onerror = () => { if (tries < 2) setTimeout(() => send(file, seconds, at, tries + 1), 4000); else failed(file, "No connection.", seconds, at); };
    x.send(fd);
  }

  function failed(file, why, seconds, at) {
    const url = URL.createObjectURL(file);
    say(`It couldn't be sent: ${esc(why)} <button type="button" class="rp-btn" data-again>Try again</button> <a class="rp-link" href="${url}" download="${esc(file.name)}">Save it on this phone</a> and give it to Exercise Control.`, "err");
    // the same recording again, with its own length and start (not "now, 0 seconds")
    status.querySelector("[data-again]").onclick = () => { URL.revokeObjectURL(url); send(file, seconds, at); };
  }
})();
