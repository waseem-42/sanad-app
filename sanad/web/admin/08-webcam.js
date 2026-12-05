"use strict";
/* Sanad admin page, part 8 of 14 (classic scripts loaded in order by admin.html; they share one
   global scope, so later files may use what earlier ones declare). */
/* ================================================================ webcam */
function fillCam() {
  const settings = cfg.settings.webcam;
  function bind(id, key, convert = String) {
    const buttons = $$("button", $(id));
    const syncPressed = () => buttons.forEach((b) => b.setAttribute("aria-pressed", b.classList.contains("on")));
    seg(id, settings[key], (value) => {
      syncPressed();
      saveSettings({ webcam: { [key]: convert(value) } }, true);
    });
    syncPressed();
  }
  bind("c-camera", "camera");
  bind("c-res", "resolution");
  bind("c-fps", "fps", Number);
  bind("c-bitrate", "bitrate", Number);
}

const camM = {
  ref: null, frames: 0, sampleFrames: 0, sampleAt: 0, lastFrameAt: 0, fps: 0, stale: false,
  url: "", note: "", request: null, timer: null, action: "",
};

/* Measure time since the counter last advanced, even when other panels refresh status between polls. */
function camMeasure(c) {
  if (!c.on) {
    camM.ref = null;
    camM.stale = false;
    camM.fps = 0;
    camClearPreview();
    return;
  }
  if (status === camM.ref) return;
  const now = performance.now(), frames = c.frames || 0;
  if (!camM.ref || frames < camM.frames) {
    camM.sampleAt = camM.lastFrameAt = now;
    camM.sampleFrames = frames;
    camM.fps = 0;
    camClearPreview();
  } else {
    if (frames > camM.frames) camM.lastFrameAt = now;
    if (now - camM.sampleAt >= 800) {
      camM.fps = (frames - camM.sampleFrames) * 1000 / (now - camM.sampleAt);
      camM.sampleAt = now;
      camM.sampleFrames = frames;
    }
  }
  camM.stale = frames > 0 && now - camM.lastFrameAt >= 3000;
  camM.frames = frames;
  camM.ref = status;
}

function camText(id, text) {
  const el = $(id);
  if (el.textContent !== text) el.textContent = text;
}
function camDot(id, cls, text) {
  $(id + "-dot").className = "dotc " + cls;
  camText(id + "-txt", text);
}
function camOutputError(c) {
  return (c.status || "").startsWith("error");
}
function renderCamTab() {
  if (!status || !cfg) return;
  const c = status.webcam, s = cfg.settings.webcam;
  camMeasure(c);
  const err = c.on && camOutputError(c), pageOpen = status.pages > 0;
  const stale = c.on && camM.stale;
  const outputReady = c.status === "live" || c.status === "waiting for phone";
  const live = c.on && pageOpen && c.status === "live" && c.frames > 0 && !stale;
  const [state, cls] = camM.action ? [camM.action, "busy"] : !c.on ? ["Off", ""]
    : err ? ["Failed", "bad"] : stale ? ["On · frames stopped", "warn"] : live ? ["On", "ok"]
    : !pageOpen || outputReady ? ["Starting · waiting for phone", "warn"] : ["Starting", "busy"];
  if ($("c-state").lastChild.textContent !== state) setPill("c-state", cls, state);

  const fps = live && camM.fps > 0 ? camM.fps.toFixed(1) + " fps" : "";
  if (!pageOpen) camDot("c-ph", c.on ? "warn" : "", status.phone_linked ? "Sanad page closed" : "Phone disconnected");
  else if (!c.on) camDot("c-ph", "ok", "Ready");
  else if (stale) camDot("c-ph", "warn", "Frames stopped");
  else if (c.frames > 0) camDot("c-ph", "ok", fps ? "Sending · " + fps : "Sending");
  else camDot("c-ph", "warn", "Waiting for frames");

  const size = ({ "480p": "640×480", "720p": "1280×720", "1080p": "1920×1080" })[s.resolution] || s.resolution;
  if (!c.on) camDot("c-vc", "", "Off");
  else if (err) camDot("c-vc", "bad", "Output failed");
  else if (live) camDot("c-vc", "ok", `${size} · ${s.fps} fps output`);
  else if (c.status === "live" && c.frames > 0) camDot("c-vc", "warn", "Holding last frame");
  else if (outputReady) camDot("c-vc", "ok", "Ready for frames");
  else camDot("c-vc", "busy", "Starting");

  const apps = (status.onair || {}).cam || [];
  camDot("c-use", apps.length ? "ok" : "", apps.length ? apps.join(", ") : "None detected");

  const button = $("c-toggle"), retry = $("c-retry"), save = $("c-save");
  button.disabled = retry.disabled = !!camM.action;
  button.className = "b " + (c.on ? "danger" : "primary");
  camText("c-toggle", camM.action ? camM.action + "…" : c.on ? "Stop webcam" : "Start webcam");
  retry.hidden = !err;
  const hasImage = c.on && !!camM.url;
  const lastFrame = hasImage && (!live || !!camM.note);
  save.hidden = !hasImage || !!camM.action;
  camText("c-save", lastFrame ? "Save last frame" : "Save picture");
  camText("c-frames", c.on && c.frames ? `${c.frames.toLocaleString()} frames received` : "");
  $("c-shot").classList.toggle("r43", s.resolution === "480p");
  $("c-shot").classList.toggle("stale", lastFrame);
  $("c-img").hidden = !hasImage;
  $("c-ph").hidden = hasImage;
  const phoneHint = status.phone_linked ? "Open the Sanad page on the phone." : "Connect the phone and open Sanad.";
  camText("c-ph", camM.action ? camM.action + " webcam…" : !c.on ? "Start the webcam to see the phone camera here."
    : err ? "Webcam output failed." : !pageOpen ? phoneHint : stale ? "The phone stopped sending frames."
    : camM.note || (outputReady ? "Waiting for the first frame…" : "Starting OBS Virtual Camera…"));
  $("c-badges").hidden = !hasImage || lastFrame;
  camText("c-lens", s.camera === "front" ? "Front camera" : "Back camera");

  let alert = "";
  if (err) alert = /busy/i.test(c.status) ? "OBS Virtual Camera is busy. If it’s running in OBS Studio, stop it there and retry."
    : c.status.replace(/^error:?\s*/, "") || "OBS Virtual Camera failed. Check that OBS Studio is installed and retry.";
  else if (hasImage && !pageOpen) alert = phoneHint;
  else if (stale) alert = "The phone stopped sending frames. Check the camera on the phone.";
  else if (hasImage) alert = camM.note;
  $("c-alert").hidden = !alert;
  camText("c-alert", alert);
  camPreviewLoop();
}

async function camSetWebcam(on) {
  if (!status || camM.action) return;
  camM.action = on ? "Starting" : "Stopping";
  if (on) camClearPreview();
  renderCamTab();
  try {
    const result = await api("POST", "/api/admin/webcam/" + (on ? "on" : "off"));
    status.webcam.on = result.on;
    renderCam();
    if (!result.on) toast("Webcam stopped", "ok");
    await refreshStatus();
  } catch (e) {
    toast(`Couldn’t ${on ? "start" : "stop"} the webcam. ${e.message}`, "err");
  } finally {
    camM.action = "";
    renderCamTab();
  }
}
$("c-toggle").onclick = () => { if (status) return camSetWebcam(!status.webcam.on); };
$("c-retry").onclick = () => camSetWebcam(true);

function camClearPreview() {
  if (camM.request) camM.request.abort();
  if (camM.url) {
    $("c-img").removeAttribute("src");
    $("c-save").removeAttribute("href");
    URL.revokeObjectURL(camM.url);
    camM.url = "";
  }
  camM.note = "";
}
function camCanPreview() {
  return tab === "cam" && !document.hidden && !camM.action && !camM.stale
    && status && status.pages > 0 && status.webcam.on && status.webcam.frames > 0 && !camOutputError(status.webcam);
}
function camPreviewLoop() {
  if (camM.request || camM.timer !== null || !camCanPreview()) return;
  camReadPreview();
}
/* Decode off screen before swapping. Keep one request in flight and back off when previewing fails. */
async function camReadPreview() {
  const started = performance.now(), ctl = new AbortController();
  camM.request = ctl;
  let timedOut = false, wait = 250, url = "";
  const timeout = setTimeout(() => { timedOut = true; ctl.abort(); }, 5000);
  try {
    const response = await fetch("/api/admin/webcam/snapshot", { cache: "no-store", signal: ctl.signal });
    if (ctl.signal.aborted || !camCanPreview()) return;
    if (response.status === 404) {
      wait = 1000;
      camM.note = "Waiting for a new preview frame…";
      renderCamTab();
      return;
    }
    if (!response.ok) throw new Error("Snapshot failed");
    url = URL.createObjectURL(await response.blob());
    const image = new Image();
    image.src = url;
    await image.decode();
    if (ctl.signal.aborted || !camCanPreview()) return;

    const previous = camM.url, needsRender = !previous || !!camM.note;
    camM.url = url;
    url = "";
    camM.note = "";
    $("c-img").src = camM.url;
    $("c-save").href = camM.url;
    $("c-save").download = "sanad-webcam-" + new Date().toISOString().slice(0, 19).replace(/:/g, "-") + "Z.png";
    if (previous) URL.revokeObjectURL(previous);
    if (needsRender) renderCamTab();
  } catch (e) {
    if (!camCanPreview() || (ctl.signal.aborted && !timedOut)) return;
    wait = 1500;
    camM.note = "Preview unavailable. Retrying…";
    renderCamTab();
  } finally {
    clearTimeout(timeout);
    if (url) URL.revokeObjectURL(url);
    camM.request = null;
    if (camCanPreview()) camM.timer = setTimeout(() => {
      camM.timer = null;
      camPreviewLoop();
    }, Math.max(0, wait - (performance.now() - started)));
  }
}

setInterval(() => {
  if (tab === "cam" && status && status.webcam.on && !document.hidden) refreshStatus();
}, 2000);
document.addEventListener("visibilitychange", () => {
  if (document.hidden) {
    if (camM.request) camM.request.abort();
  } else if (tab === "cam") {
    camPreviewLoop();
  }
});
