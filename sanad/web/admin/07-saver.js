"use strict";
/* Sanad admin page, part 7 of 14 (classic scripts loaded in order by admin.html; they share one
   global scope, so later files may use what earlier ones declare). */
/* ================================================================ screensaver */
const SV = {
  settings: null, changes: {}, saveTimer: null, saving: null,
  sel: "", mediaKey: "", revisions: new Map(), previewUrl: "", previewState: "",
  prayer: null, nextPrayer: "", prayerAt: 0, drag: 0, uploads: null
};
const SV_IMG = /\.(gif|webp|png|jpe?g)$/i, SV_VID = /\.(mp4|webm|mov|m4v|mkv|avi)$/i;
const SV_DAYS = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];
const SV_MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
const SV_FIT = { fill: "Covers the whole screen; edges may be cropped.",
                 fit: "Shows the whole picture, with black bars if the shape differs.",
                 drift: "Smaller, and moves to a new spot every 20 s. Kindest to the AMOLED." };
const isVid = (n) => /\.(mp4|webm)$/i.test(n);
const svMB = (b) => b >= 1e6 ? (b / 1e6).toFixed(1) + " MB" : Math.max(1, Math.round(b / 1e3)) + " KB";
const svPlural = (n, w) => `${n} ${w}${n === 1 ? "" : "s"}`;
const svUrl = (n) => "/gifs/" + encodeURIComponent(n) + (SV.revisions.has(n) ? "?v=" + SV.revisions.get(n) : "");
const svClockOn = (s) => s.clock === "small" || s.clock === "big";

function svSet(patch, now) {
  Object.assign(SV.settings, patch);
  Object.assign(SV.changes, patch);
  clearTimeout(SV.saveTimer);
  SV.saveTimer = setTimeout(svSave, now ? 0 : 450);
  svSync();
}
/* Test on phone waits for the same save queue used by the preview controls. */
function svSave() {
  clearTimeout(SV.saveTimer);
  if (SV.saving) return SV.saving;
  const state = $("s-save-state");
  SV.saving = (async () => {
    while (Object.keys(SV.changes).length) {
      clearTimeout(SV.saveTimer);
      const patch = SV.changes;
      SV.changes = {};
      try {
        await api("PUT", "/api/admin/settings", { screensaver: patch });
        flashSaved();
      } catch (e) {
        SV.changes = { ...patch, ...SV.changes };
        state.hidden = false;
        detailMessage(state, "Couldn’t save screensaver settings.", svSave);
        toast("Couldn't save screensaver settings. " + e.message, "err");
        return false;
      }
    }
    state.hidden = true;
    return true;
  })().finally(() => { SV.saving = null; });
  return SV.saving;
}

function fillSaver() {
  const s = SV.settings = { ...cfg.settings.screensaver }, cards = $$("#s-modes .mode");
  const setMode = (m) => cards.forEach((x) => { const on = x.dataset.mode === m; x.classList.toggle("on", on); x.setAttribute("aria-checked", String(on)); x.tabIndex = on ? 0 : -1; });
  const pick = (x) => { if (!x.classList.contains("on")) { setMode(x.dataset.mode); svSet({ mode: x.dataset.mode }); } };
  setMode(s.mode);
  cards.forEach((x, i) => {
    x.onclick = (e) => { if (!e.target.matches("input")) pick(x); };
    x.onkeydown = (e) => {
      if (e.target !== x) return;
      if (e.key === "Enter" || e.key === " ") { e.preventDefault(); pick(x); }
      const d = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[e.key];
      if (d) { e.preventDefault(); const n = cards[(i + d + cards.length) % cards.length]; pick(n); n.focus(); }
    };
  });
  const num = (id, key) => {
    const el = $(id), lo = +el.min, hi = +el.max;
    el.value = s[key];
    el.oninput = () => {
      const v = +el.value, ok = Number.isInteger(v) && v >= lo && v <= hi;
      el.classList.toggle("bad", !ok); el.title = ok ? "" : `Between ${lo} and ${hi}`;
      el.setAttribute("aria-invalid", String(!ok));
      if (ok && v !== s[key]) svSet({ [key]: v });
    };
    el.onblur = () => { el.value = s[key]; el.classList.remove("bad"); el.removeAttribute("aria-invalid"); el.title = ""; };
  };
  num("s-idle", "idle_minutes"); num("s-every", "every_minutes"); num("s-show", "show_seconds");
  seg("s-motion", s.motion || "drift", (v) => svSet({ motion: v }, true));
  seg("s-fit", s.fit || "fill", (v) => svSet({ fit: v }));
  seg("s-clock", s.clock || "off", (v) => svSet({ clock: v }));
  $("s-clock-date").checked = s.clock_date !== false;
  $("s-clock-date").onchange = (e) => svSet({ clock_date: e.target.checked }, true);
  $("s-clock-prayer").checked = !!s.clock_prayer;
  $("s-clock-prayer").onchange = (e) => svSet({ clock_prayer: e.target.checked }, true);
  const SW = { White: "#ffffff", Warm: "#ffd9a0", Gold: "#dcc78f", Amber: "#ffb347", Sky: "#8ec5ff", Mint: "#8ff0c0",
               Lavender: "#c3a6ff", Pink: "#ff9ecf", Red: "#ff6b6b", Grey: "#9aa0a8" };
  const setColor = (c, save) => {
    c = c.toLowerCase();
    $("s-clock-color").value = c; $("s-clock-hex").textContent = c.toUpperCase();
    $$("#s-clock-swatches button").forEach((b) => { const on = b.dataset.c === c; b.classList.toggle("on", on); b.setAttribute("aria-pressed", String(on)); });
    if (save) svSet({ clock_color: c }); else svSync();
  };
  $("s-clock-swatches").innerHTML = Object.entries(SW).map(([n, c]) => `<button class="sw" data-c="${c}" title="${n}" aria-label="${n}" style="background:${c}"></button>`).join("");
  $$("#s-clock-swatches button").forEach((b) => b.onclick = () => setColor(b.dataset.c, true));
  $("s-clock-color").oninput = (e) => setColor(e.target.value, true);
  setColor(/^#[0-9a-f]{6}$/i.test(s.clock_color || "") ? s.clock_color : "#ffffff", false);
  renderMedia();
  $("drop").disabled = false;
  $("s-now").disabled = false;
}

/* everything that follows from the settings: summary, hints, dimmed clock options and the preview */
function svSync() {
  const s = SV.settings, n = (cfg.gifs || []).length, clock = svClockOn(s);
  let sum;
  if (s.mode === "idle") sum = `Starts after <b>${esc(svPlural(s.idle_minutes, "minute"))}</b> without a touch and stays until you touch the phone.`;
  else if (s.mode === "interval") sum = `Shows for <b>${esc(s.show_seconds)} s</b> every <b>${esc(svPlural(s.every_minutes, "minute"))}</b> if nobody has touched the phone in the last 30 s.`;
  else sum = `Off: the panel stays on and only dims after <b>10 minutes</b> without a touch.`;
  if (s.mode !== "off" && !n) sum += clock ? " Only the clock shows (no media yet)." : " Only the dim compact clock shows (no media yet).";
  else if (s.mode !== "off" && n > 1) sum += ` ${n} items take turns: pictures change about every minute, videos play one after another.`;
  $("s-sum").innerHTML = sum;
  $("s-fit-hint").textContent = SV_FIT[s.fit] || SV_FIT.fill;
  $$("#tab-saver .sv-copt").forEach((x) => x.classList.toggle("off", !clock));
  $$("#tab-saver .sv-copt input, #tab-saver .sv-copt button").forEach((x) => x.disabled = !clock);
  svPreview();
}
async function svPrayer() {
  SV.prayerAt = Date.now();
  try {
    const p = await api("GET", "/api/admin/prayer");
    SV.prayer = (p.today || []).filter((x) => x.name !== "Sunrise");
    SV.nextPrayer = p.next || "";
  } catch (e) {
    SV.prayer = null;
    SV.nextPrayer = "";
  }
  svClock();
}
function svClock() {
  const s = SV.settings;
  const d = new Date(), now = d.getTime(), h = d.getHours(), m = d.getMinutes();
  $("s-ptime").innerHTML = `${h % 12 || 12}:${m < 10 ? "0" : ""}${m}<small>${h < 12 ? "AM" : "PM"}</small>`;
  $("s-psub").textContent = svClockOn(s) && s.clock_date !== false ? `${SV_DAYS[d.getDay()]}, ${d.getDate()} ${SV_MONTHS[d.getMonth()]}` : "";
  let prayer = "";
  if (s.clock_prayer) {
    if (svVisible() && now - SV.prayerAt > 300000) svPrayer();
    const p = SV.prayer && SV.prayer.find((x) => x.at > now);
    if (p) {
      const mins = Math.ceil((p.at - now) / 60000), hours = Math.floor(mins / 60), mm = mins % 60;
      prayer = `${p.name} ${p.time} · in ${hours ? `${hours}h ${String(mm).padStart(2, "0")}m` : `${mins} min`}`;
    } else if (SV.prayer && !SV.prayer.some((x) => x.next)) prayer = SV.nextPrayer;
  }
  $("s-pprayer").textContent = prayer;
}
/* the Screensaver is a tab of the Phone page's "On the phone panel" card since 2026-12-07 (22-home.js phPane) */
const svOpen = () => tab === "phone" && $("ph-panelcard").dataset.pane === "saver";
const svVisible = () => svOpen() && $("tab-saver").dataset.detailState === "ready" && !document.hidden;
function svPlayback() {
  const vid = $("s-pvid");
  if (!svVisible() || !vid.getAttribute("src")) vid.pause();
  else if (vid.paused) vid.play().catch(() => {});
}
function svPreviewMessage() {
  const note = $("s-pnone");
  const text = !SV.previewUrl ? "" : SV.previewState === "loading" ? "Loading media…"
    : SV.previewState === "error" ? "Can't preview this file." : "";
  note.classList.add("sv-overlay-note");
  note.hidden = !text;
  if (note.textContent !== text) note.textContent = text;
}
function svPreview() {
  const s = SV.settings, list = cfg.gifs || [], clock = svClockOn(s);
  if (!list.includes(SV.sel)) SV.sel = "";
  const n = SV.sel || list[0] || "";
  $("s-stage").className = `sv-stage fit-${s.fit || "fill"} clock-${clock ? s.clock : "compact"}${n ? "" : " no-media"}`;
  $("s-pclock").style.color = /^#[0-9a-f]{6}$/i.test(s.clock_color || "") ? s.clock_color : "";
  const url = n ? svUrl(n) : "";
  if (url !== SV.previewUrl) {
    SV.previewUrl = url;
    SV.previewState = url ? "loading" : "";
    const img = $("s-pimg"), vid = $("s-pvid"), video = isVid(n);
    if (!video && vid.hasAttribute("src")) { vid.pause(); vid.removeAttribute("src"); vid.load(); }
    if (video || !url) img.removeAttribute("src");
    img.style.display = url && !video ? "block" : "none";
    vid.style.display = video ? "block" : "none";
    if (url) (video ? vid : img).src = url;
  }
  svPlayback();
  svPreviewMessage();
  svClock();
  const title = n ? `${list.indexOf(n) + 1} of ${list.length} · ${n}` : clock ? "Clock only · no media" : "Dim compact clock · no media";
  const caption = title + (s.mode === "off" ? " · Auto display off" : "");
  if ($("s-pcap").textContent !== caption) $("s-pcap").textContent = caption;
  $("s-preview-buttons").hidden = list.length < 2;
  $("s-now-note").textContent = "Runs for 15 seconds using the phone’s current screensaver layout.";
  $$("#media .sv-m").forEach((x) => {
    const selected = x.dataset.n === n;
    x.classList.toggle("sel", selected);
    x.querySelector(".sv-pick").setAttribute("aria-pressed", String(selected));
  });
}
function svStep(offset) {
  const list = cfg.gifs || [];
  if (list.length < 2) return;
  const index = Math.max(0, list.indexOf(SV.sel));
  SV.sel = list[(index + offset + list.length) % list.length];
  svPreview();
}
$("s-prev").onclick = () => svStep(-1);
$("s-next").onclick = () => svStep(1);
const svPreviewEvent = (el, state) => {
  if (el.getAttribute("src") !== SV.previewUrl) return;
  SV.previewState = state; svPreviewMessage();
};
$("s-pimg").onload = (e) => svPreviewEvent(e.target, "ready");
$("s-pvid").onloadeddata = (e) => svPreviewEvent(e.target, "ready");
["s-pimg", "s-pvid"].forEach((id) => $(id).onerror = (e) => svPreviewEvent(e.target, "error"));
function svVisibilityChanged() {
  svPlayback();
  if (svVisible() && SV.settings) svClock();
}
document.addEventListener("visibilitychange", svVisibilityChanged);
new MutationObserver(svVisibilityChanged).observe($("tab-saver"), { attributes: true, attributeFilter: ["class"] });
setInterval(() => { if (svVisible() && SV.settings) svClock(); }, 5000);

function renderMedia() {
  if (!SV.settings) return;
  const list = cfg.gifs || [];
  const key = JSON.stringify(list.map(svUrl));
  if (key === SV.mediaKey) return;
  SV.mediaKey = key;
  $("s-count").textContent = svPlural(list.length, "item");
  $("media").innerHTML = list.length ? list.map((n) => {
    const u = svUrl(n), v = isVid(n), ext = v ? "VIDEO" : (n.split(".").pop() || "").toUpperCase();
    return `<div class="sv-m" data-n="${esc(n)}">
      <button type="button" class="sv-th sv-pick" aria-label="Preview ${esc(n)}"><span class="tag">${esc(ext)}</span><span class="pv">PREVIEW</span>${v ? `<video src="${u}" muted playsinline preload="metadata"></video>` : `<img src="${u}" loading="lazy" alt="">`}</button>
      <div class="sv-n"><div class="sv-nm"><span title="${esc(n)}">${esc(n)}</span><small></small></div>
        <button class="b icon danger sm" data-del="${esc(n)}" title="Delete from the screensaver" aria-label="Delete ${esc(n)}">${svg("trash")}</button></div></div>`;
  }).join("") : `<div class="empty">No media yet. Choose a GIF, picture or short video to add it.</div>`;
  $$("#media .sv-m").forEach((x) => {
    x.onclick = () => { SV.sel = x.dataset.n; svPreview(); };
    const el = x.querySelector("img, video"), small = x.querySelector("small");
    let dimensions = "", size = "", failed = false;
    const put = () => { small.textContent = failed ? "Preview unavailable" : [dimensions, size].filter(Boolean).join(" · "); };
    if (el.tagName === "IMG") el.onload = () => { dimensions = `${el.naturalWidth}×${el.naturalHeight}`; put(); };
    else el.onloadedmetadata = () => {
      dimensions = `${el.videoWidth}×${el.videoHeight}`;
      if (Number.isFinite(el.duration)) dimensions += ` · ${Math.round(el.duration)} s`;
      put();
    };
    el.onerror = () => { failed = true; put(); };
    fetch(svUrl(x.dataset.n), { method: "HEAD" }).then((r) => {
      const bytes = +r.headers.get("content-length");
      if (r.ok && bytes) { size = svMB(bytes); put(); }
    }).catch(() => {});
  });
  $$("#media [data-del]").forEach((b) => b.onclick = (e) => { e.stopPropagation(); armed(b, "Delete?", async () => {
    const n = b.dataset.del;
    b.disabled = true;
    try { const r = await api("DELETE", "/api/admin/gifs/" + encodeURIComponent(n)); cfg.gifs = r.gifs; SV.revisions.delete(n); renderMedia(); toast("Deleted " + n, "ok"); }
    catch (err) { toast(err.message, "err"); }
    finally { b.disabled = false; }
  }); });
  svSync();
}

function uploadOne(f) {
  const vid = SV_VID.test(f.name), row = document.createElement("div"), before = cfg.gifs || [];
  row.className = "sv-up";
  row.innerHTML = `<span class="nm" title="${esc(f.name)}">${esc(f.name)} <span class="dim">${svMB(f.size)}</span></span>
    <div class="bar"><b style="width:0"></b></div><span class="st">Waiting…</span>
    <button class="b icon sm sv-x" title="Dismiss" aria-label="Dismiss">×</button>`;
  $("uploads").appendChild(row);
  const bar = row.querySelector(".bar > b"), st = row.querySelector(".st");
  row.querySelector(".sv-x").onclick = () => row.remove();
  const fail = (t) => { row.classList.remove("busy"); row.classList.add("err"); bar.style.width = "100%"; st.textContent = t; st.title = t; return false; };
  if (!SV_IMG.test(f.name) && !vid) return fail("Unsupported file type.");
  if (!f.size) return fail("The file is empty.");
  if (f.size > (vid ? 1e9 : 25e6)) return fail(vid ? "Videos can be up to 1 GB." : "Images can be up to 25 MB.");
  return new Promise((resolve) => {
    const x = new XMLHttpRequest();
    let tick = null;
    x.open("POST", "/api/admin/gifs?name=" + encodeURIComponent(f.name));
    st.textContent = "Uploading… 0%";
    x.upload.onprogress = (e) => {
      if (!e.lengthComputable) return;
      const p = Math.round(e.loaded / e.total * 100);
      bar.style.width = p + "%"; st.textContent = `Uploading… ${p}%`;
    };
    x.upload.onload = () => {
      row.classList.add("busy");
      const t0 = Date.now(), say = () => st.textContent = vid ? `Converting… ${Math.round((Date.now() - t0) / 1000)} s` : "Saving…";
      say(); if (vid) tick = setInterval(say, 1000);
    };
    x.onload = () => {
      clearInterval(tick);
      let j = {}; try { j = JSON.parse(x.responseText); } catch (e) {}
      if (x.status >= 200 && x.status < 300 && Array.isArray(j.gifs)) {
        const filename = String(j.name || "").toLowerCase();
        const name = j.gifs.find((n) => n === j.name) || j.gifs.find((n) => n.toLowerCase() === filename);
        const replaced = name && before.some((n) => n.toLowerCase() === filename);
        row.classList.remove("busy"); row.classList.add("ok"); bar.style.width = "100%";
        st.textContent = replaced ? "Replaced" : name && name !== f.name ? `Added as ${name}` : "Added";
        st.title = st.textContent;
        cfg.gifs = j.gifs;
        if (name) SV.sel = name;
        if (replaced) SV.revisions.set(name, Date.now());
        renderMedia();
        svPreview();
        setTimeout(() => row.remove(), 3500); resolve(true);
      } else resolve(fail(j.text || j.detail || `Upload failed (HTTP ${x.status}).`));
    };
    x.onerror = () => { clearInterval(tick); resolve(fail("Couldn't reach the hub. Try uploading again.")); };
    x.onabort = () => { clearInterval(tick); resolve(fail("Upload stopped.")); };
    x.send(f);
  });
}
function upload(files) {
  files = [...files];
  if (!files.length || !SV.settings) return;
  if (SV.uploads) toast("Files queued for upload");
  const job = (SV.uploads || Promise.resolve()).then(async () => {
    let ok = 0;
    for (const file of files) if (await uploadOne(file)) ok++;
    if (files.length > 1) toast(`${ok} of ${files.length} files saved`, ok === files.length ? "ok" : "err");
  }).catch((e) => toast("Upload failed. " + e.message, "err")).finally(() => {
    if (SV.uploads === job) SV.uploads = null;
  });
  SV.uploads = job;
}
const drop = $("drop");
drop.onclick = () => $("s-file").click();
$("s-file").onchange = (e) => { upload(e.target.files); e.target.value = ""; };
/* files dropped anywhere on this tab upload; the media card lights up while dragging */
(function () {
  const hasFiles = (e) => e.dataTransfer && [...(e.dataTransfer.types || [])].indexOf("Files") >= 0;
  const lit = (on) => { drop.classList.toggle("over", on); $("s-mediacard").classList.toggle("sv-over", on); };
  window.addEventListener("dragenter", (e) => { if (svOpen() && hasFiles(e)) { SV.drag++; lit(true); } });
  window.addEventListener("dragleave", () => { if (svOpen() && --SV.drag <= 0) { SV.drag = 0; lit(false); } });
  window.addEventListener("dragover", (e) => { if (svOpen() && hasFiles(e)) e.preventDefault(); });
  window.addEventListener("drop", (e) => {
    if (!svOpen()) return;
    e.preventDefault(); SV.drag = 0; lit(false);
    if (hasFiles(e)) upload(e.dataTransfer.files);
  });
})();
$("s-now").onclick = async (e) => {
  const button = e.currentTarget;
  button.disabled = true; button.textContent = "Sending…";
  try {
    if (!await svSave()) return;
    const r = await api("POST", "/api/admin/saver-now");
    if (r.pages === 0) toast("The phone page is disconnected.", "err");
    else toast("Test sent to the phone", "ok");
  } catch (err) {
    toast("Couldn't send the test. " + err.message, "err");
  } finally {
    button.disabled = false; button.textContent = "Test on phone";
  }
};
