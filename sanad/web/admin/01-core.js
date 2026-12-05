"use strict";
/* Sanad admin page, part 1 (classic scripts loaded in order by admin.html; they share one
   global scope, so later files may use what earlier ones declare). */
const ICONS = window.SANAD_ICONS || { dot: '<circle cx="12" cy="12" r="4"/>' };
const ACTION_INFO = {
  open_app:    { label: "Open app", icon: "monitor", desc: "Starts a program from the Start menu, or brings it to the front.", args: [{ k: "name", type: "app", label: "App", ph: "e.g. Google Chrome" }] },
  open_path:   { label: "Open folder", icon: "folder", desc: "Opens a folder (or a file) on the PC.", args: [{ k: "path", type: "path", label: "Folder or file", ph: "D:\\Folder  or  ~\\Downloads" }] },
  open_url:    { label: "Open website", icon: "globe", desc: "Opens a link in the default browser.", args: [{ k: "url", type: "url", label: "Address", ph: "youtube.com" }] },
  web_search:  { label: "Web search", icon: "search", desc: "Searches Google for the same words every time.", args: [{ k: "query", label: "Search for", ph: "Search words" }] },
  media:       { label: "Media key", icon: "music", desc: "Presses a media key on the PC (Spotify, YouTube, any player).", args: [{ k: "key", type: "media" }, { k: "times", type: "times" }] },
  hotkey:      { label: "Shortcut", icon: "keyboard", desc: "Presses a key combination in whatever window is in front.", args: [{ k: "keys", type: "keys", label: "Keys" }] },
  type_text:   { label: "Type text", icon: "chat", desc: "Types text at the cursor. Arabic works too.", args: [{ k: "text", type: "text", label: "Text" }] },
  lock_pc:     { label: "Lock PC", icon: "lock", desc: "Locks Windows, like Win+L.", args: [] },
  set_volume:  { label: "Set volume", icon: "volup", desc: "Sets the PC volume to an exact level (and unmutes).", args: [{ k: "percent", label: "Volume %", ph: "0-100, e.g. 30" }] },
  dictation:   { label: "Dictation", icon: "mic", desc: "Starts typing mode (everything you say is typed); tap again to stop.", args: [] },
  webcam_mode: { label: "Webcam", icon: "camera", desc: "Turns the phone camera webcam (OBS Virtual Camera) on or off.", args: [{ k: "on", type: "onoff" }] },
  phone_audio: { label: "PC sound → phone", icon: "headphones", desc: "Plays all PC sound out of the phone speaker; tap again to bring it back.", args: [] },
  soundboard:  { label: "Soundboard", icon: "pads", desc: "Opens Safi's sounds on the phone. A tap plays the sound in Discord and your headphones.", args: [] },
  play_sound:  { label: "Play sound", icon: "wave", desc: "Plays one of Safi's sounds in Discord and your headphones (Discord's noise suppression is off while it plays).", args: [{ k: "id", type: "sound", label: "Sound" }] },
  close_app:   { label: "Close app", icon: "monitor", desc: "Closes an app's windows, like clicking X (it may still ask to save).", args: [{ k: "name", type: "app", label: "App", ph: "e.g. Discord" }] },
  stop_sounds: { label: "Stop sounds", icon: "mute", desc: "Stops every soundboard sound that is playing.", args: [] },
};
const MEDIA_KEYS = { play_pause: "Play / pause", next: "Next track", previous: "Previous track", volume_up: "Volume up", volume_down: "Volume down", mute: "Mute" };
const SUBTITLES = { overview: "Everything at a glance", setup: "Every step to get Sanad ready, with a button for each", buttons: "The button grid on the phone", voice: "Conversation, brain and voice for “Hey Jarvis”",
  apps: "Apps Jarvis can open, nicknames and word fixes", prayer: "Times, alerts and the adhan", saver: "What the phone shows when it's idle",
  cam: "The phone camera as the PC's webcam", phone: "Battery, screen and what the panel shows", network: "Open ports, Wi-Fi devices and blocked websites",
  drive: "Links for other people: send them files, or collect files from them", logs: "The hub's live log", remote: "Control this PC from your phone or a laptop, anywhere",
  share: "Your files and notes: between this PC and your phone, and links for other people", system: "Live PC performance", skills: "Tools, project skills and connections", brain: "Everything Jarvis knows about you: drop things in the Box and he files them",
  cmds: "Your own phrases: say one and Jarvis runs its steps at once, no AI" };
const TITLES = { overview: "Home", setup: "Setup", buttons: "Buttons", voice: "Jarvis", apps: "Apps & words", prayer: "Prayer times", saver: "Screensaver", cam: "Webcam", phone: "Phone", network: "Network", remote: "Remote", drive: "Files", share: "Files", logs: "Logs", cmds: "My commands", system: "System", skills: "Skills", brain: "Brain" };
const VOICE_LABEL = { loading: "Starting…", idle: "Ready", recording: "Listening", thinking: "Thinking", dictating: "Typing mode", off: "Off" };
const PHONE_CAP = 12;

let cfg = null, status = null, phoneInfo = null, tab = "overview";

/* ================================================================ helpers */
const $ = (id) => document.getElementById(id);
const $$ = (sel, el = document) => [...el.querySelectorAll(sel)];
const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const svg = (name, cls = "i") => `<svg class="${cls}" viewBox="0 0 24 24">${ICONS[name] || ICONS.dot}</svg>`;
const hhmmss = (ts) => new Date(ts * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false });
function dur(s) {
  s = Math.max(0, Math.round(s));
  const d = Math.floor(s / 86400), h = Math.floor(s % 86400 / 3600), m = Math.floor(s % 3600 / 60);
  return d ? `${d}d ${h}h` : h ? `${h}h ${m}m` : m ? `${m}m` : `${s}s`;
}
const ago = (ts) => dur(Date.now() / 1000 - ts) + " ago";
const gb = (kb) => (kb / 1048576).toFixed(1) + " GB";

function toast(text, kind = "") {
  const box = $("toast"), d = document.createElement("div");
  d.className = kind; d.textContent = text;
  d.setAttribute("role", kind === "err" ? "alert" : "status");
  d.title = "Click to dismiss";
  d.onclick = () => d.remove();
  /* the same message twice in a row (a retry loop, a double click) shows once */
  const last = box.lastElementChild;
  if (last && last.textContent === text && last.className === kind) last.remove();
  box.appendChild(d);
  while (box.children.length > 4) box.firstElementChild.remove();
  setTimeout(() => d.remove(), kind === "err" ? 6000 : 3000);
}
const HUB_DOWN = "Can't reach the Sanad hub. Is it running?";
async function api(method, url, body) {
  let r;
  try {
    r = await fetch(url, { method, headers: body !== undefined ? { "Content-Type": "application/json" } : {}, body: body !== undefined ? JSON.stringify(body) : undefined });
  } catch (e) { throw new Error(HUB_DOWN); }      /* network error: the hub is down or restarting */
  const j = await r.json().catch(() => ({}));
  if (!r.ok) {
    let msg = j.text || (typeof j.detail === "string" ? j.detail : "") || r.statusText || "Request failed";
    if (r.status === 403 && !j.text) msg = "The hub refused this request (" + msg + ").";
    throw new Error(msg);
  }
  return j;
}

/* ================================================================ in-page dialog (never the browser's confirm/alert)
   confirmDialog("Discard your changes?", { ok: "Discard", danger: true }) -> Promise<boolean>. Esc / Cancel / a click outside = false. */
function confirmDialog(message, opts = {}) {
  const { title = "", ok = "OK", cancel = "Cancel", danger = false } = opts;
  return new Promise((resolve) => {
    const d = document.createElement("dialog"), id = "dlg-" + Date.now();
    d.className = "dlg";
    d.setAttribute("aria-labelledby", id + "-t");
    d.innerHTML = `<form method="dialog"><h3 id="${id}-t">${esc(title || message)}</h3>${title ? `<p>${esc(message)}</p>` : ""}`
      + `<div class="dlg-acts"><button class="b" value="cancel">${esc(cancel)}</button>`
      + `<button class="b ${danger ? "danger" : "primary"}" value="ok">${esc(ok)}</button></div></form>`;
    const back = document.activeElement;
    d.addEventListener("click", (e) => { if (e.target === d) d.close("cancel"); });
    d.addEventListener("close", () => {
      resolve(d.returnValue === "ok"); d.remove();
      if (back && back.isConnected && back.focus) back.focus();
    });
    document.body.appendChild(d);
    d.showModal();
    d.querySelector(danger ? '[value="cancel"]' : '[value="ok"]').focus();
  });
}
const run = (p, ok) => p.then((r) => { if (ok !== false) toast(ok || r.text || "Done", "ok"); return r; }).catch((e) => toast(e.message, "err"));

let savedTimer;
function flashSaved() { const s = $("saved"); s.classList.add("show"); clearTimeout(savedTimer); savedTimer = setTimeout(() => s.classList.remove("show"), 1600); }
const pending = {};
let saveT;
/* settings autosave: merge patches, send once after a short pause */
function saveSettings(patch, now) {
  for (const [k, v] of Object.entries(patch)) pending[k] = (v && typeof v === "object") ? { ...(pending[k] || {}), ...v } : v;
  clearTimeout(saveT);
  saveT = setTimeout(async () => {
    const p = { ...pending }; for (const k in pending) delete pending[k];
    try { const r = await api("PUT", "/api/admin/settings", p); cfg.settings = r.settings; flashSaved(); }
    catch (e) { toast("Couldn't save: " + e.message, "err"); }
  }, now ? 0 : 450);
}
function seg(id, value, onPick) {
  const el = $(id);
  $$("button", el).forEach((b) => {
    b.classList.toggle("on", b.dataset.v === String(value));
    b.onclick = () => { $$("button", el).forEach((x) => x.classList.toggle("on", x === b)); onPick(b.dataset.v); };
  });
}
function setPill(id, cls, text) { const p = $(id); p.className = "pill " + (cls || ""); p.lastChild.textContent = text; }
function armed(btn, label, fn) {    /* two-click confirm, no browser dialogs */
  if (btn.classList.contains("arm")) { btn.classList.remove("arm"); btn.innerHTML = btn._html; fn(); return; }
  btn._html = btn.innerHTML; btn.classList.add("arm"); btn.textContent = label;
  setTimeout(() => { if (btn.classList.contains("arm")) { btn.classList.remove("arm"); btn.innerHTML = btn._html; } }, 3000);
}

/* ================================================================ tabs
   (2026-12-03, user: "so many pages, make it short and clear") the sidebar has 7 sections (Brain: 2026-12-04); a section with more than
   one page shows them as small tabs under its title (#subnav). Every page keeps its own #hash. The per-category Chat
   tabs were removed on 2026-12-04 (user request): old #chat-<section> / #rooms-<section> links open that section. */
const GROUP = { overview: "home", setup: "home", buttons: "buttons", voice: "jarvis", apps: "jarvis", cmds: "jarvis", skills: "jarvis", brain: "brain",
  phone: "phone", saver: "phone", prayer: "phone", cam: "phone", share: "files", drive: "files", system: "pc", network: "pc", remote: "pc", logs: "pc" };
const GROUP_TITLE = { home: "Home", buttons: "Buttons", jarvis: "Jarvis", brain: "Brain", phone: "Phone", files: "Files", pc: "PC" };
const groupLast = {};    /* the page last open in each section: its sidebar entry goes back to it */
let subnavMoreOpen = false, subnavMoreGroup = "";
function adminRoute(target) {
  const old = /^(?:chat|rooms)-([a-z]+)$/.exec(target);
  const group = target === "rooms" ? "home" : (old ? old[1] : "");
  if (group && Object.prototype.hasOwnProperty.call(GROUP_TITLE, group)) {
    target = Object.keys(GROUP).find((k) => GROUP[k] === group);
  }
  const page = Object.prototype.hasOwnProperty.call(TITLES, target) ? target : "overview";
  return { tab: page, group: GROUP[page], hash: page };
}
function markTab(t, g) {
  $$("#nav a").forEach((a) => {
    const selected = a.dataset.group === g;
    a.classList.toggle("on", selected);
    if (selected) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current");
  });
  let subs = 0, subName = "", adv = 0;
  /* developer pages (data-adv: Skills, Logs) wait behind "More" until asked for, or while one is open */
  const advCurrent = !!document.querySelector(`#subnav a[data-tab="${t}"][data-adv]`);
  if (advCurrent || g !== subnavMoreGroup) subnavMoreOpen = advCurrent;
  subnavMoreGroup = g;
  $$("#subnav a[data-tab]").forEach((a) => {
    const mine = a.dataset.group === g, cur = a.dataset.tab === t, isAdv = a.hasAttribute("data-adv");
    if (mine && isAdv) adv++;
    a.hidden = !mine || (isAdv && !subnavMoreOpen); if (mine) subs++;
    a.classList.toggle("on", cur);
    if (cur) { a.setAttribute("aria-current", "page"); subName = a.textContent; } else a.removeAttribute("aria-current");
  });
  const more = $("subnav-more");
  more.hidden = !adv;
  more.textContent = subnavMoreOpen ? "Less" : "More";
  more.setAttribute("aria-expanded", subnavMoreOpen ? "true" : "false");
  $("subnav").hidden = subs < 2;
  $("subnav").setAttribute("aria-label", GROUP_TITLE[g] + " pages");
  $$("section.tab").forEach((s) => s.classList.toggle("on", s.id === "tab-" + t));
  $("title").textContent = GROUP_TITLE[g];
  $("subtitle").textContent = SUBTITLES[t] || "";
  $("menulabel").textContent = GROUP_TITLE[g] + (subs > 1 && subName ? " · " + subName : "");
  document.title = t === "overview" ? "Sanad" : `${TITLES[t]} · Sanad`;   /* the window / tab title (the PC app shows it) */
}
function show(target) {
  if (target === "sites") { target = "network"; netSection("sites"); }    // Blocked sites used to be its own tab
  if (target === "drive") target = "share";       // Share + Drive are one Files page (2026-12-05)
  const { tab: t, group, hash } = adminRoute(target);
  tab = t;
  groupLast[group] = hash;
  markTab(t, group);
  if (t === "buttons" && cfg) renderPreview();   /* tile text/icon sizes need the visible width */
  if (location.hash !== "#" + hash) history.replaceState(null, "", "#" + hash);
  if (t === "logs") openLogs();
  if (t === "phone" || t === "overview") loadPhone();
  if (t === "cam") camPreviewLoop();
  if (t === "voice") { vStick = true; renderVoiceTab(); }
  if (t === "apps") { loadApps(); renderHeard(); }
  if (t === "cmds") loadCmds();
  if (t === "voice") { loadModels(); loadMemory(); }
  if (t === "prayer") loadPrayer();
  if (t === "network") { loadNet(); loadPorts(); loadSites(true); }
  if (t === "share") { loadShare(); loadDrive(); }
  if (t === "remote") loadRemote();
  if (t === "setup") loadSetup();
  workspaceTab(t);
}
function setMenu(open) {
  document.querySelector("aside").classList.toggle("open", open);
  $("menubtn").setAttribute("aria-expanded", open ? "true" : "false");
}
$("menubtn").onclick = () => setMenu(!document.querySelector("aside").classList.contains("open"));
$("subnav-more").onclick = () => {
  subnavMoreOpen = !subnavMoreOpen;
  const cur = adminRoute(tab);
  if (!subnavMoreOpen && document.querySelector(`#subnav a[data-tab="${cur.tab}"][data-adv]`)) {
    show(Object.keys(GROUP).find((k) => GROUP[k] === cur.group));   /* "Less" on a developer page: back to the section's first page */
    return;
  }
  markTab(cur.tab, cur.group);
  if (subnavMoreOpen) { const first = document.querySelector("#subnav a[data-adv]:not([hidden])"); if (first) first.focus(); }
};
$$("#nav a[data-tab], #subnav a[data-tab]").forEach((a) => {
  a.href = "#" + a.dataset.tab;
  const side = !!a.closest("#nav");
  a.onclick = (e) => {
    if (e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;
    e.preventDefault(); setMenu(false);
    show(side ? (groupLast[a.dataset.group] || a.dataset.tab) : a.dataset.tab);
    if (side) window.scrollTo(0, 0);
  };
});
const finder = $("section-find"), sectionQuery = $("section-query");
function filterSections() {
  const results = $("section-results"), query = sectionQuery.value.trim().toLowerCase();
  results.textContent = "";
  Object.entries(TITLES).forEach(([key, title]) => {
    const description = SUBTITLES[key] || "";
    if (!(title + " " + description).toLowerCase().includes(query)) return;
    const button = document.createElement("button"), note = document.createElement("small");
    button.textContent = title; note.textContent = description; button.appendChild(note);
    button.onclick = () => {
      finder.open = false; show(key); window.scrollTo(0, 0); finder.querySelector("summary").focus();
    };
    results.appendChild(button);
  });
  if (!results.firstChild) results.textContent = "No matching sections.";
}
finder.ontoggle = () => {
  if (finder.open) { sectionQuery.value = ""; filterSections(); sectionQuery.focus(); }
};
sectionQuery.oninput = filterSections;
sectionQuery.onkeydown = (e) => {
  const first = $("section-results").querySelector("button");
  if (first && e.key === "Enter") { e.preventDefault(); first.click(); }
  if (first && e.key === "ArrowDown") { e.preventDefault(); first.focus(); }
};
document.addEventListener("keydown", (e) => {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); finder.open = !finder.open; }
  if (e.key === "Escape" && finder.open) { finder.open = false; finder.querySelector("summary").focus(); }
});
document.addEventListener("click", (e) => { if (finder.open && !finder.contains(e.target)) finder.open = false; });
window.addEventListener("hashchange", () => show(location.hash.slice(1)));

/* ================================================================ live link (/ws/admin)
   The page keeps one socket to the hub. When it drops (hub restarting, PC asleep, Wi-Fi), a bar under the top says so
   with a countdown, retries with backoff (1, 2, 3, 5, 8, 10 s) and "Try now"; the data on screen dims until it's back. */
let ws, wsOk = false, wsEver = false, wsTries = 0, wsTimer = 0, wsRetryAt = 0, hubRestarting = false, retryInit = null;
let homeFetchState = "loading", statusRequest = 0;
let wsDownSince = Date.now();          /* "connecting" counts as down: a page opened while the hub is off says so */
function connectWs() {
  clearTimeout(wsTimer);
  if (ws && ws.readyState <= 1) return;
  try { ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws/admin`); }
  catch (e) { wsRetry(); return; }
  ws.onopen = () => {
    const was = wsDownSince;
    if (wsEver && was && Date.now() - was > 4000) toast("Connected to the hub again", "ok");
    wsOk = true; wsEver = true; wsTries = 0; wsDownSince = 0;
    homeFetchState = "loading";
    renderPills(); renderConn(); refreshStatus();
  };
  ws.onclose = () => {
    if (!wsDownSince) wsDownSince = Date.now();
    wsOk = false; ws = null;
    vLiveMessage({ type: "audio_stop" });
    vLiveMessage({ type: "screen_look", active: false });
    ++statusRequest;
    renderPills(); wsRetry();
  };
  ws.onmessage = (e) => {
    let m;
    try { m = JSON.parse(e.data); } catch (err) { return; }
    if (["screen_look", "talking", "audio_stop"].includes(m.type)) { vLiveMessage(m); return; }
    if (!status) return;
    if (m.type === "history") { status.history.push(m.item); if (status.history.length > 300) status.history.splice(0, 100); addFeed(m.item, true); if (tab === "voice") renderChat(); if (tab === "apps" && m.item.type === "heard") renderHeard(); if (m.item.kind === "dictation") renderDictation(); }
    else if (m.type === "night") { status.night = { ...(status.night || {}), active: !!m.on, style: m.style || (status.night || {}).style, until: m.until || null }; renderNight(); renderHealth(); }
    else if (m.type === "reply" && m.partial) vPartial(m.text);
    else if (m.type === "voice") { status.voice.state = m.state; if (m.state === "off") status.voice.enabled = false; else status.voice.enabled = true; renderVoice(); }
    else if (m.type === "state") { status.sessions = m.sessions; status.apps = m.apps; renderSessions(); }
    else if (m.type === "webcam") { status.webcam.on = !!m.on; renderCam(); }
    else if (m.type === "settings") { cfg.gifs = m.gifs || cfg.gifs; renderMedia(); status.timers = m.timers || []; status.reminders = m.reminders || []; renderHealth(); }
    else if (m.type === "approvals") { status.approvals = m.items || []; renderSessions(); }
    else if (m.type === "approval_rules") loadRules();
    else if (m.type === "learned") { learnedItems = m.items || []; renderLearned(); if (m.mode) $$("#v-learn button").forEach((b) => b.classList.toggle("on", b.dataset.v === m.mode)); if (tab === "voice") loadMemory(); }
    else if (m.type === "pcaudio") renderPcAudio(m.on);
    else if (m.type === "quota") { status.quota = m.profiles || []; renderSessions(); }
    else if (m.type === "media") { status.media = m.media; renderSessions(); }
    else if (m.type === "onair") { status.onair = { mic: m.mic || [], cam: m.cam || [] }; renderSessions(); }
    else if (m.type === "vars" || m.type === "button_states") onDeckLive(m);   /* live button values / states (03-buttons.js) */
    else if (m.type === "pc") $("pcload").textContent = `CPU ${m.cpu}%` + (m.gpu != null ? ` · GPU ${m.gpu}% ${m.gpu_temp}°C` : "");
  };
}
setInterval(() => { if (ws && ws.readyState === 1) ws.send("ping"); }, 25000);
function wsRetry() {
  const wait = [1, 2, 3, 5, 8, 10][Math.min(wsTries++, 5)];
  wsRetryAt = Date.now() + wait * 1000;
  clearTimeout(wsTimer);
  wsTimer = setTimeout(reconnect, wait * 1000);
  renderConn();
}
function reconnect() {          /* before the first load: load the page's data (init); after: the socket */
  if (!cfg && retryInit) { const f = retryInit; retryInit = null; f(); }
  else connectWs();
}
function retryNow() {
  clearTimeout(wsTimer);
  wsTries = 0; wsRetryAt = Date.now();
  reconnect();
  renderConn();
}
function renderConn() {
  const down = !wsOk && !hubRestarting && Date.now() - wsDownSince > 2500;
  document.body.classList.toggle("hub-down", down);
  const bar = $("conn");
  if (bar.hidden !== !down) bar.hidden = !down;
  renderHomeState(down || (!wsOk && wsEver && !hubRestarting) ? "offline" : homeFetchState);
  renderDetailState(down || (!wsOk && wsEver && !hubRestarting) ? "offline" : homeFetchState);
  if (typeof setButtonsOffline === "function") setButtonsOffline(!wsOk && (wsEver || down));
  if (!down) return;
  const s = Math.max(0, Math.ceil((wsRetryAt - Date.now()) / 1000));
  const what = cfg ? "Lost connection to the Sanad hub." : "Can't reach the Sanad hub.";
  $("conn-t").textContent = `${what} ${s ? `Trying again in ${s} s.` : "Connecting…"}`;
}
const DETAIL_PAGES = ["voice", "apps", "cmds", "skills", "brain", "phone", "saver", "prayer", "cam",
  "share", "system", "network", "remote", "logs"];
function detailMessage(el, text, retry) {
  el.textContent = text;
  if (!retry) return;
  const button = document.createElement("button");
  button.type = "button";
  button.className = "b sm";
  button.textContent = "Retry";
  button.onclick = retry;
  el.append(" ", button);
}
function renderDetailState(state) {
  const text = { loading: "Loading hub data…", offline: "Hub offline. This page will be available when it reconnects.",
    error: "Couldn’t load hub data." }[state];
  for (const page of DETAIL_PAGES) {
    const section = $("tab-" + page);
    if (section.dataset.detailState === state) continue;
    section.dataset.detailState = state;
    let notice = section.querySelector(":scope > .detail-state");
    if (!notice) {
      notice = document.createElement("p");
      notice.className = "detail-state card";
      notice.setAttribute("role", "status");
      section.prepend(notice);
    }
    notice.hidden = !text;
    detailMessage(notice, text || "", state === "offline" ? retryNow : state === "error" ? refreshStatus : null);
    if (page === "saver" && typeof svPlayback === "function") svPlayback();
    if (page === "voice" && typeof brandVoice === "function") vRenderLive();
    if (page === "logs" && state === "ready" && logLatestPending) logGoLatest();
  }
}
$("conn-retry").onclick = retryNow;
setInterval(renderConn, 1000);
document.addEventListener("visibilitychange", () => { if (!document.hidden && !wsOk && cfg) retryNow(); });
window.addEventListener("online", () => { if (!wsOk) retryNow(); });

async function refreshStatus() {
  const request = ++statusRequest;
  try {
    const s = await api("GET", "/api/admin/status");
    if (request !== statusRequest) return;
    const redraw = !status || homeFetchState !== "ready";
    status = s;
    homeFetchState = "ready";
    if (redraw) renderFeed();
    renderPills(); renderVoice(); renderCam(); renderSessions(); renderHealth(); renderNight(); renderPcAudio((s.pcaudio || {}).on);
    $("uptime").textContent = "Hub up " + dur(s.uptime_s);
  } catch (e) {
    if (request !== statusRequest) return;
    homeFetchState = "error";
    renderPills();
  }
  renderConn();
}
setInterval(() => { if (wsOk && !document.hidden) refreshStatus(); }, 10000);

function connectionPill(id, tone, label, detail) {
  setPill(id, tone, label);
  $(id).title = detail;
}

/* The top bar shows ONE summary (2026-12-04): "All connected", or the first problem by name. Click it for the six
   detail pills (Hub, Phone, Panel, Pocket, Tailscale, Brain); collapsed, only the ones that need you stay visible. */
const PILL_NAMES = { "p-hub": "Hub", "p-phone": "Phone", "p-page": "Panel", "p-pocket": "Pocket", "p-tailnet": "Tailscale", "p-brain": "Brain" };
function pillSummary() {
  const box = $("hub-status"), sum = $("p-sum");
  const pills = Object.keys(PILL_NAMES).map((id) => $(id));
  const bad = pills.filter((p) => p.classList.contains("bad")), warn = pills.filter((p) => p.classList.contains("warn"));
  const waiting = !wsOk ? !wsEver : !status || homeFetchState !== "ready";
  const issues = bad.concat(warn);
  const tone = bad.length ? "bad" : warn.length ? "warn" : waiting ? "" : "ok";
  const text = waiting ? "Checking connections…"
    : issues.length === 1 ? issues[0].textContent.trim().replace(" · ", ": ")
    : issues.length ? `${issues.length} things need a look`
    : "All connected";
  sum.className = "pill p-sum " + tone;
  sum.lastChild.textContent = text;
  sum.title = box.classList.contains("open") ? "Hide the details" : "Show every connection";
}
$("p-sum").onclick = () => {
  const open = $("hub-status").classList.toggle("open");
  $("p-sum").setAttribute("aria-expanded", open ? "true" : "false");
  pillSummary();
};

function renderPills() {
  queueMicrotask(pillSummary);    /* after the detail pills below are drawn */
  vRenderLive();
  const connecting = !wsOk && !wsEver;
  const hubLabel = wsOk ? "connected" : connecting ? "connecting" : "offline";
  connectionPill("p-hub", wsOk ? "ok" : connecting ? "warn" : "bad", "Hub · " + hubLabel,
    wsOk && status ? "Sanad hub connected. Uptime: " + dur(status.uptime_s) : "Live connection to the Sanad hub");
  if (!wsOk) lookState(connecting ? "connecting" : "offline", false);
  if (!wsOk || !status || homeFetchState !== "ready") {
    for (const [id, name] of [["p-phone", "Phone USB"], ["p-page", "Panel"], ["p-pocket", "Pocket"],
      ["p-tailnet", "Tailscale"], ["p-brain", "Brain"]]) {
      connectionPill(id, "", name + " · —", "Waiting for current hub status");
    }
    $("p-night").hidden = true;
    if (!wsOk) {
      $("uptime").textContent = "Hub · " + hubLabel;
      $("pcload").textContent = "";
    }
    return;
  }
  const wifi = status.phone_transport === "wifi";
  connectionPill("p-phone", status.phone_linked ? (wifi ? "warn" : "ok") : "bad",
    "Phone USB · " + (wifi ? "Wi-Fi fallback" : status.phone_linked ? "connected" : "disconnected"),
    wifi ? "USB is unavailable. The desk phone is connected over Wi-Fi ADB." : "ADB link to the desk phone over USB");
  connectionPill("p-page", status.pages ? "ok" : "warn",
    "Panel · " + (status.pages > 1 ? `${status.pages} open` : status.pages ? "open" : "closed"),
    `${status.pages} Desk Panel page(s) connected to the hub`);
  const seen = status.pocket_last_seen ? new Date(status.pocket_last_seen * 1000) : null;
  const today = seen && seen.toDateString() === new Date().toDateString();
  const age = today ? Math.max(0, Math.floor((Date.now() - seen) / 60000)) : 0;
  const recent = age >= 60 ? `${Math.floor(age / 60)} h ago` : age ? `${age} min ago` : "just now";
  connectionPill("p-pocket", today ? "ok" : "", "Pocket · " + (today ? recent : seen ? "not seen today" : "not seen since the hub started"),
    seen ? "Last Pocket app request: " + seen.toLocaleString() : "No Pocket app request since the hub started");
  connectionPill("p-tailnet", status.tailscale_up ? "ok" : "", "Tailscale · " + (status.tailscale_up ? "up" : "off"),
    status.tailscale_up ? "This PC has a Tailscale address for Sanad Remote." : "This PC has no active Tailscale address.");

  const br = status.brain || {};
  const model = br.model || br.local_model || "";
  const family = /qwen/i.test(model) ? "Qwen" : /gemma/i.test(model) ? "Gemma" : "model";
  const custom = (br.engine || "").startsWith("provider:");
  const name = custom ? br.engine_name : br.engine === "claude" ? "Claude" : br.engine === "groq" ? "Groq" : "Local " + family;
  const available = br.engine === "claude" ? br.claude_alive : br.engine === "groq" ? br.groq_ready : br.loaded;
  const label = custom ? "selected" : br.engine === "groq" ? (available ? "ready" : "not configured") : (available ? "loaded" : "unloaded");
  const detail = custom ? "OpenAI-compatible provider" : br.engine === "claude" ? br.claude_model : br.engine === "groq" ? br.groq_model : model;
  /* a local model unloaded after idle is the designed state ("Free the GPU after"), not a warning; only a brain
     that can't answer (Groq without a key) is */
  connectionPill("p-brain", available ? "ok" : br.engine === "groq" ? "warn" : "", name + " · " + label,
    [detail, label, br.engine === "groq" && "Hosted model"].filter(Boolean).join(" · "));
  const v = status.voice;
  const st = v.enabled ? v.state : "off";
  const night = status.night || {};
  lookState(st, !!night.active);
  $("p-night").hidden = !night.active;
  if (night.active) setPill("p-night", "warn", "Night" + (night.until ? " until " + night.until : ""));
}
