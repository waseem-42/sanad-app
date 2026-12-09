"use strict";
/* Sanad admin page, part 5 of 14 (classic scripts loaded in order by admin.html; they share one
   global scope, so later files may use what earlier ones declare). */
/* ================================================================ prayer times */
const CITIES = { Riyadh: [24.7136, 46.6753], Jeddah: [21.5433, 39.1728], Makkah: [21.4225, 39.8262], Madinah: [24.4672, 39.6111],
  Dammam: [26.4207, 50.0888], Khobar: [26.2172, 50.1971], Taif: [21.2703, 40.4158], Buraidah: [26.326, 43.975],
  Abha: [18.2164, 42.5053], Tabuk: [28.3835, 36.5662], Hail: [27.5114, 41.7208], Jazan: [16.8892, 42.5511], Najran: [17.4924, 44.1277] };
let prD = null, prAudio = null, prExpired = 0, prLoad = 0, prRequest = 0;
let prWrite = "", prAction = "", prEditingCoords = false, prPreviewVersion = 0;

function prLeft(ms) {
  const mins = Math.ceil(ms / 60000), h = Math.floor(mins / 60), m = mins % 60;
  return h ? `${h}h ${String(m).padStart(2, "0")}m` : `${m} min`;
}
function prTick() {
  const n = prD && prD.next_prayer;
  $("pr-panel-clock").textContent = new Date().toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" });
  const event = $("pr-panel-event");
  event.textContent = prD?.settings?.show_next === false ? "Prayer hidden on panel" : n
    ? `${n.name} ${n.time} · ${n.at > Date.now() ? "in " + prLeft(n.at - Date.now()) : "Now"}`
    : prLoad || !prD && !$("pr-load-state").textContent ? "Loading prayer times…" : "No upcoming prayer time";
  if (!n) return;
  const now = Date.now(), left = n.at - now;
  const label = left > 0 ? prLeft(left) : "Now";
  $("pr-kick").textContent = left <= 0 && left >= -2000 ? "It's time" : "Next prayer";
  $("pr-cd").textContent = left < -2000 ? "—" : label;
  $("pr-left").hidden = left <= 0;
  $$("#pr-list .pr-tag.cd").forEach((t) => { t.textContent = left > 0 ? "in " + label : ""; t.hidden = left <= 0; });
  $("pr-bar").hidden = !(n.previous_at < n.at);
  if (n.previous_at < n.at) {
    const progress = (now - n.previous_at) / (n.at - n.previous_at);
    $("pr-prog").style.width = Math.max(0, Math.min(100, progress * 100)).toFixed(1) + "%";
  }
  if (left <= 0 && prExpired !== n.at && !prLoad && !prWrite) {
    prExpired = n.at;
    loadPrayer();
  }
}
function prRenderSchedule(d) {
  const n = d.next_prayer;
  $("pr-dates").hidden = !d.date;
  $("pr-greg").textContent = d.date ? new Date(d.date + "T00:00:00Z").toLocaleDateString("en-GB", {
    weekday: "long", day: "numeric", month: "long", timeZone: "UTC"
  }) : "";
  $("pr-hijri").textContent = d.hijri ? d.hijri + " هـ" : "";
  const row = (p, tag) => `<div class="pt${p.next ? " next" : ""}${p.passed ? " done" : ""}${p.name === "Sunrise" ? " sun" : ""}"${p.next ? ' aria-current="true"' : ""}>
      <span class="n">${esc(p.name)}${tag}${p.next ? '<small class="pr-tag cd"></small>' : ""}</span><span class="ar" dir="rtl" lang="ar">${esc(p.ar)}</span><span class="t">${esc(p.time)}</span></div>`;
  const rows = d.today.map((p) => row(p, p.name === "Sunrise" ? '<small class="pr-tag">No adhan</small>'
    : p.name === "Isha" ? (d.ramadan ? '<small class="pr-tag ram">Ramadan +2h</small>' : '<small class="pr-tag">+90 min</small>') : ""));
  if (n && n.tomorrow) rows.push(row({ ...n, next: true }, '<small class="pr-tag">Tomorrow</small>'));
  $("pr-list").innerHTML = rows.join("");
  $("pr-hero").hidden = !n;
  $("pr-next").hidden = !!n;
  $("pr-next").textContent = d.next || "No upcoming prayer time.";
  if (n) {
    $("pr-nname").textContent = n.name;
    $("pr-nar").textContent = n.ar;
    $("pr-nat").textContent = n.time + (n.tomorrow ? " tomorrow" : "");
  }
  prTick();
}
function prControls() {
  $$("#tab-prayer .pr-fields").forEach((group) => { group.disabled = !prD || !!prWrite; });
  $("pr-refresh").disabled = !!(prLoad || prWrite);
  $("pr-test").disabled = !prD || !!(prWrite || prAction);
  $("pr-test").textContent = prAction === "test" ? "Sending…" : "Send test alert";
  const stop = $("pr-stop"), playing = !!(prD && prD.playing);
  stop.disabled = !!prAction;
  stop.textContent = prAction === "stop" ? "Closing…" : (playing ? "Stop adhan" : "Close alert");
  stop.classList.toggle("danger", playing);
  $("pr-apply").textContent = prWrite === "coords" ? "Saving…" : "Apply coordinates";
  $("pr-upload").textContent = prWrite === "upload" ? "Uploading…" : "Upload…";
}
function prSync() {
  const s = prD.settings, files = prD.files;
  const where = s.adhan || "pc", on = s.enabled !== false;
  $("pr-on").checked = on;
  $("pr-shownext").checked = s.show_next !== false;
  seg("pr-where", where, (v) => { if (v !== where) prSave({ adhan: v }); });
  $$("#pr-where button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.v === where)));
  if (document.activeElement !== $("pr-vol")) $("pr-vol").value = s.volume ?? 100;
  $("pr-vol-val").textContent = $("pr-vol").value + "%";
  $("pr-vol-f").hidden = where !== "pc";
  $("pr-vol").disabled = where !== "pc";
  if (!prEditingCoords) {
    $("pr-city").value = Object.keys(CITIES).includes(s.city) ? s.city : "";
    $("pr-lat").value = s.lat;
    $("pr-lon").value = s.lon;
  }
  $("pr-custom").hidden = $("pr-city").value !== "";

  const file = $("pr-file"), selected = files.includes(s.file) ? s.file : (files[0] || "");
  const options = files.length ? files.map((f) => `<option value="${esc(f)}">${esc(f)}</option>`).join("")
    : '<option value="">No recordings</option>';
  if (file.value !== selected && prAudio) prAudio.pause();
  if (file.innerHTML !== options) file.innerHTML = options;
  file.value = selected;
  file.disabled = $("pr-listen").disabled = !selected;
  const output = where === "pc" ? "PC" : "phone", audible = where !== "off" && !!selected;
  const state = $("pr-adhan-state");
  state.hidden = false;
  setPill("pr-adhan-state", !on || where === "off" ? "" : (audible ? "ok" : "warn"),
    !on ? "Alerts off" : (where === "off" ? "Silent" : (audible ? "On " + output : "No recording")));
  $("pr-adhan-hint").textContent = where === "off" ? "Prayer alerts are silent. You can still preview recordings here."
    : !selected ? "Upload a recording to play the adhan with alerts."
    : where === "pc" ? "Uses the PC output selected for Jarvis. Listen previews in this browser."
    : "Uses the phone’s media volume. Listen previews in this browser.";
  $("pr-testhint").textContent = "Sends the next prayer alert to the phone now" + (audible ? ", with adhan on the " + output + "." : " (silent).")
    + (on ? "" : " Scheduled alerts are off.");
  prControls();
}
async function loadPrayer() {
  if (prLoad || prWrite) return;
  const request = ++prRequest, state = $("pr-load-state");
  prLoad = request;
  if (!prD) state.textContent = "Loading prayer times…";
  prControls();
  try {
    const d = await api("GET", "/api/admin/prayer");
    if (prLoad !== request) return;
    prD = d;
    state.textContent = "";
    prRenderSchedule(d);
    prSync();
  } catch (e) {
    if (prLoad === request) state.textContent = prD ? "Couldn’t refresh prayer times. Showing the last update."
      : "Couldn’t load prayer times. Try Refresh.";
  } finally {
    if (prLoad === request) { prLoad = 0; prControls(); }
  }
}
async function prSave(patch, message) {
  prLoad = 0;  // Ignore reads started before this write.
  prWrite = message ? "coords" : "settings";
  prControls();
  let saved = false;
  try {
    const result = await api("PUT", "/api/admin/settings", { prayer: patch });
    prD.settings = result.settings.prayer;
    if (cfg) cfg.settings.prayer = prD.settings;
    if ("city" in patch) prEditingCoords = false;
    flashSaved();
    if (message) toast(message, "ok");
    saved = true;
  } catch (e) {
    toast("Couldn’t save prayer settings: " + e.message, "err");
  } finally {
    prWrite = "";
    if ("volume" in patch) $("pr-vol").value = prD.settings.volume ?? 100;
    prSync();
  }
  if (saved && "city" in patch) loadPrayer();
}
async function prUpload(e) {
  const input = e.target, f = input.files[0];
  input.value = "";
  if (!f) return;
  if (!f.size || f.size > 30_000_000) { toast(f.size ? "Recording must be 30 MB or smaller" : "Recording is empty", "err"); return; }
  if (prAudio) prAudio.pause();
  prLoad = 0;
  prWrite = "upload";
  prControls();
  try {
    let r;
    try { r = await fetch("/api/admin/adhan?name=" + encodeURIComponent(f.name), { method: "POST", body: f }); }
    catch (e) { throw new Error(HUB_DOWN); }
    const j = await r.json().catch(() => ({}));
    if (!r.ok || !j.ok) throw new Error(j.text || "Upload failed");
    prD.settings.file = j.file;
    if (cfg) cfg.settings.prayer.file = j.file;
    prD.files = j.files;
    prPreviewVersion = Date.now();
    toast("Recording uploaded and selected", "ok");
  } catch (err) {
    toast(err.message || "Upload failed", "err");
  } finally {
    prWrite = "";
    prSync();
  }
}
function prCoordError(text, latBad = false, lonBad = false) {
  $("pr-lat").setAttribute("aria-invalid", String(latBad));
  $("pr-lon").setAttribute("aria-invalid", String(lonBad));
  $("pr-coord-error").textContent = text;
  $("pr-coord-error").hidden = !text;
}
function prApplyCoords(e) {
  e.preventDefault();
  const lat = $("pr-lat").value.trim(), lon = $("pr-lon").value.trim();
  const decimal = /^[+-]?(?:\d+(?:\.\d*)?|\.\d+)$/;
  const latBad = !decimal.test(lat) || Math.abs(Number(lat)) >= 66;
  const lonBad = !decimal.test(lon) || Math.abs(Number(lon)) > 180;
  if (latBad || lonBad) {
    prCoordError("Enter latitude between −66 and 66 (exclusive) and longitude between −180 and 180.", latBad, lonBad);
    $(latBad ? "pr-lat" : "pr-lon").focus();
    return;
  }
  prSave({ city: "Custom", lat: Number(lat), lon: Number(lon) }, "Location saved");
}
async function prAlert(action) {
  prAction = action;
  prControls();
  const test = action === "test";
  const result = await run(api("POST", test ? "/api/admin/prayer/test" : "/api/prayer/stop"), test ? undefined : "Alert closed");
  if (result && !test && prD) prD.playing = false;
  prAction = "";
  prControls();
  if (result) { prLoad = 0; loadPrayer(); }
}

$("pr-refresh").onclick = loadPrayer;
$("pr-test").onclick = () => prAlert("test");
$("pr-stop").onclick = () => prAlert("stop");
$("pr-on").onchange = (e) => prSave({ enabled: e.target.checked });
$("pr-shownext").onchange = (e) => prSave({ show_next: e.target.checked });
$("pr-file").onchange = (e) => { if (prAudio) prAudio.pause(); prSave({ file: e.target.value }); };
$("pr-vol").oninput = (e) => { $("pr-vol-val").textContent = e.target.value + "%"; };
$("pr-vol").onchange = (e) => prSave({ volume: +e.target.value });
$("pr-listen").onclick = () => {
  if (prAudio && !prAudio.paused) { prAudio.pause(); return; }
  if (!prAudio) {
    prAudio = new Audio();
    prAudio.onplay = () => { $("pr-listen").textContent = "Pause"; };
    prAudio.onpause = prAudio.onended = () => { $("pr-listen").textContent = "Listen"; };
  }
  const src = "/adhan/" + encodeURIComponent($("pr-file").value) + (prPreviewVersion ? "?v=" + prPreviewVersion : "");
  if (prAudio.getAttribute("src") !== src) prAudio.src = src;
  prAudio.play().catch((e) => { if (e.name !== "AbortError") toast("Couldn’t preview this recording", "err"); });
};
$("pr-upload").onclick = () => $("pr-filein").click();
$("pr-filein").onchange = prUpload;
$("pr-city").innerHTML = Object.keys(CITIES).map((city) => `<option>${city}</option>`).join("") + '<option value="">Custom</option>';
$("pr-city").onchange = (e) => {
  const city = e.target.value;
  prCoordError("");
  prEditingCoords = !city;
  $("pr-custom").hidden = !!city;
  if (city) prSave({ city, lat: CITIES[city][0], lon: CITIES[city][1] });
};
$("pr-custom").onsubmit = prApplyCoords;
[$("pr-lat"), $("pr-lon")].forEach((input) => { input.oninput = () => { prEditingCoords = true; prCoordError(""); }; });
setInterval(() => {
  if (tab === "phone" && !document.hidden) prTick();
  else if (prAudio && !prAudio.paused) prAudio.pause();
}, 1000);
setInterval(() => { if (tab === "phone" && !document.hidden) loadPrayer(); }, 60000);
document.addEventListener("visibilitychange", () => {
  if (document.hidden && prAudio && !prAudio.paused) prAudio.pause();
  if (!document.hidden && tab === "phone") loadPrayer();
});
