"use strict";
/* Sanad admin page, part 3 of 14 (classic scripts loaded in order by admin.html; they share one
   global scope, so later files may use what earlier ones declare). */
/* ================================================================ buttons editor */
/* State: `buttons` (each has a private _k key), the selected key, the phone page shown, and an undo history.
   Every edit calls changed(), which snapshots for undo and refreshes the preview, issues and save bar.
   The inspector is only rebuilt when the selection or the action changes, so typing never loses focus. */
/* Folders (2026-11-23, ideas from Macro Deck): `root` is the whole tree, `path` the _k keys of the open folders,
   `buttons` the list of the folder shown (root when path is empty). Inside a folder the phone puts a Back tile
   first, so the preview does too (off() = 1). */
let buttons = [], root = [], path = [], savedSnapshot = "", selKey = null, keySeq = 0, pvPage = 0, iconQuery = "", dragK = null;
const hist = { list: [], i: -1, t: 0, g: "" };
const savedIds = new Map();                        /* stable IDs for draft keys across undo and redo */
let buttonsSaving = false, buttonsSaveFailed = "", buttonsOffline = false;
let pvDragSource = null, pvPageHover = null, pvSmallest = 48, pvHadScroll = false;
const deckLive = { vars: {}, states: {} };          /* last `vars` / `button_states` from the hub (preview) */
const pvStates = new Map();                         /* _k → forced on/off for the preview only */
ACTION_INFO.folder = { label: "Folder", icon: "folder", desc: "Opens a page of more buttons on the phone (a Back tile takes you out). Open the folder here to fill it; drag a tile onto it to move it in.", args: [] };
ACTION_INFO.steps = { label: "Several steps", icon: "bolt", desc: "Runs a list of steps in order, e.g. a shortcut, a short wait, then type text. Stops at the first step that fails.", args: [{ k: "steps", type: "steps" }] };
/* extra step kinds for "Several steps" (the hub runs them like My commands) */
const STEP_EXTRA = {
  wait: { label: "Wait", args: [{ k: "seconds", type: "num", label: "Seconds", ph: "1" }] },
  say: { label: "Jarvis says", args: [{ k: "text", label: "Text", ph: "Done!" }] },
  jarvis: { label: "Tell Jarvis", args: [{ k: "text", label: "Sentence", ph: "set a timer for 10 minutes" }] },
  button: { label: "Press another button", args: [{ k: "id", type: "button", label: "Button" }] },
};
const COLORS = { blue: "#8fb6f0", green: "#86d9a8", orange: "#e9b866", red: "#ec9090", purple: "#b9a6ee", teal: "#7fd6cb", pink: "#eb9cc7", gray: "#9aa0a8" };
const LIVE_STATES = { webcam: "Webcam mode is on", dictation: "Typing mode is on", pc_sound: "PC sound plays on the phone", playing: "Media is playing on the PC",
  muted: "PC sound is muted", night: "Night mode is on", listening: "Jarvis is listening", discord_muted: "Discord mic is muted" };
const VARS = { cpu: "CPU %", gpu: "GPU %", gpu_temp: "GPU °C", ram: "RAM %", vram: "VRAM GB", volume: "PC volume", playing: "Now playing", artist: "Artist",
  time: "Time", date: "Date", day: "Weekday", timer: "Timer left", prayer: "Next prayer", prayer_in: "Prayer in", battery: "Phone battery %" };
const SAMPLE = { cpu: 12, gpu: 4, gpu_temp: 48, ram: 41, vram: 2.6, volume: 30, playing: "Song", artist: "Artist", date: "23 Nov", day: "Sunday", timer: "4:59", prayer: "Asr 3:12", prayer_in: "42 min", battery: 80 };
const off = () => (path.length ? 1 : 0);
const walkAll = (list = root) => list.flatMap((b) => [b, ...(b.action === "folder" ? walkAll(b.buttons || []) : [])]);
/* the list shown for a path of folder keys (stops at a key that no longer exists) */
function levelFor(p) {
  let list = root; const ok = [];
  for (const k of p) { const f = list.find((b) => b._k === k && b.action === "folder"); if (!f) break; f.buttons = f.buttons || []; list = f.buttons; ok.push(k); }
  path = ok; return list;
}
function goFolder(p, sel) {
  buttons = levelFor(p); pvPage = 0;
  selKey = sel != null ? sel : buttons[0] ? buttons[0]._k : null;
  followSel(); renderAll(); renderCrumb();
}
function openFolder(k) {
  goFolder([...path, k]);
  focusTile();
}
function backFolder() {
  goFolder(path.slice(0, -1), path[path.length - 1]);
  focusTile();
}
function fillLabel(t) {
  return String(t || "").replace(/\{([a-z_]+)\}/g, (all, k) => {
    if (!(k in VARS)) return all;
    if (k === "time") { const d = new Date(); return `${d.getHours() % 12 || 12}:${String(d.getMinutes()).padStart(2, "0")}`; }
    const v = deckLive.vars[k] ?? ((cfg && cfg.deck && cfg.deck.values) || {})[k] ?? SAMPLE[k];
    return v === "" || v == null ? "–" : String(v);
  });
}
function onDeckLive(m) {      /* called by the /ws/admin handler (01-core.js) */
  if (m.type === "vars") deckLive.vars = m.vars || {}; else deckLive.states = m.states || {};
  if (tab !== "buttons" || dragK != null || !cfg) return;
  if (!buttons.some((b) => b.state || /\{[a-z_]+\}/.test((b.label || "") + ((b.on || {}).label || "")))) return;
  const focused = document.activeElement;
  const attr = ["data-k", "data-back", "data-add", "data-p"].find((a) => focused?.hasAttribute(a));
  const selector = attr && focused.closest("#pgrid, #pdots") ? `[${attr}="${focused.getAttribute(attr)}"]` : "";
  renderPreview();
  if (selector) document.querySelector(`#pgrid ${selector}, #pdots ${selector}`)?.focus({ preventScroll: true });
}
const PRESETS = [
  { label: "Play/Pause", icon: "play", action: "media", args: { key: "play_pause", times: 1 } },
  { label: "Next", icon: "next", action: "media", args: { key: "next", times: 1 } },
  { label: "Previous", icon: "prev", action: "media", args: { key: "previous", times: 1 } },
  { label: "Volume +", icon: "volup", action: "media", args: { key: "volume_up", times: 2 } },
  { label: "Volume −", icon: "voldown", action: "media", args: { key: "volume_down", times: 2 } },
  { label: "Mute", icon: "mute", action: "media", args: { key: "mute", times: 1 } },
  { label: "Lock PC", icon: "lock", action: "lock_pc", args: {} },
  { label: "Dictation", icon: "mic", action: "dictation", args: {}, state: "dictation", on: { label: "Typing…", color: "green" } },
  { label: "Webcam", icon: "camera", action: "webcam_mode", args: { on: true }, state: "webcam", on: { label: "Webcam on", color: "red" },
    on_action: { action: "webcam_mode", args: { on: false } } },
  { label: "PC sound", icon: "headphones", action: "phone_audio", args: {}, state: "pc_sound", on: { label: "On phone", color: "green" } },
  { label: "CPU {cpu}%", icon: "gauge", action: "hotkey", args: { keys: "ctrl+shift+esc" } },
  { label: "Folder", icon: "folder", action: "folder", args: {}, buttons: [] },
  { label: "Soundboard", icon: "pads", action: "soundboard", args: {} },
  { label: "Screenshot", icon: "scissors", action: "hotkey", args: { keys: "win+shift+s" } },
  { label: "Desktop", icon: "monitor", action: "hotkey", args: { keys: "win+d" } },
  { label: "Task Manager", icon: "settings", action: "hotkey", args: { keys: "ctrl+shift+esc" } },
  { label: "Downloads", icon: "download", action: "open_path", args: { path: "~\\Downloads" } },
  { label: "YouTube", icon: "video", action: "open_url", args: { url: "https://www.youtube.com" } },
];
const ICON_WORDS = { monitor: "screen display pc desktop", globe: "web internet browser chrome", code: "dev programming", spark: "ai claude magic",
  chat: "message talk text", keyboard: "type shortcut", game: "gaming controller steam", bolt: "fast power flash", settings: "gear options",
  download: "save get", folder: "files directory", search: "find google", link: "url chain", scissors: "screenshot cut snip", headphones: "audio sound",
  volup: "volume louder sound", voldown: "volume quieter sound", mute: "volume silent sound", play: "start media", music: "song spotify",
  video: "youtube movie film", camera: "photo webcam", image: "photo picture", mic: "voice dictation record", moon: "night sleep", lock: "secure",
  power: "shutdown off", home: "house", star: "favorite", heart: "love favorite", trash: "delete bin", refresh: "reload restart", phone: "mobile",
  calendar: "date schedule", mail: "email gmail outlook", file: "document", clipboard: "paste copy notes", bell: "notification alert", eye: "view watch",
  sun: "bright day light", cloud: "drive weather", wifi: "network internet",
  pads: "soundboard sounds grid", wave: "sound noise audio soundboard", back: "return arrow", toggle: "switch on off state", gauge: "cpu gpu load meter stats" };

const cur = () => buttons.find((b) => b._k === selKey) || null;
const idxOf = (k) => buttons.findIndex((b) => b._k === k);
const actionLabel = (a) => (ACTION_INFO[a] && ACTION_INFO[a].label) || a.replace(/_/g, " ");
const phrasesOf = (b) => (b.say || "").split(",").map((s) => s.trim()).filter(Boolean);
const NEEDS_VALUE = (a) => !["media", "times", "onoff"].includes(a.type);
const pageCount = () => Math.max(1, Math.ceil((buttons.length + off()) / PHONE_CAP));
const pageOf = (i) => Math.floor((i + off()) / PHONE_CAP);
const stepInfo = (a) => STEP_EXTRA[a] || ACTION_INFO[a];
const stepLimit = () => cfg.deck?.max_steps ?? 20;

/* one {action, args} (a step, the long press, the tap while on): only the args its editor knows, no empty ones */
function cleanAct(x) {
  if (!x || !x.action) return null;
  const info = stepInfo(x.action), args = {};
  if (x.action === "steps") return { action: "steps", args: { steps: ((x.args || {}).steps || []).map(cleanAct).filter(Boolean) } };
  (info ? info.args : Object.keys(x.args || {}).map((k) => ({ k }))).forEach((a) => {
    if (a.type === "media") { ["key", "times"].forEach((k) => { if (x.args && x.args[k] !== undefined && x.args[k] !== "") args[k] = x.args[k]; }); return; }
    if (x.args && x.args[a.k] !== undefined && x.args[a.k] !== "") args[a.k] = x.args[a.k];
  });
  return { action: x.action, args };
}
const clean = (list) => list.map((b) => {
  const out = { id: b.id || "", label: (b.label || "").trim(), icon: b.icon || "dot", ...cleanAct(b) };
  if ((b.say || "").trim()) out.say = phrasesOf(b).join(", ");
  if (b.color) out.color = b.color;
  if (b.action === "folder") { out.args = {}; out.buttons = clean(b.buttons || []); return out; }
  if (b.hold && b.hold.action) out.hold = cleanAct(b.hold);
  if (b.state) {
    out.state = b.state;
    const on = {}, o = b.on || {};
    if ((o.label || "").trim()) on.label = o.label.trim();
    if (o.icon) on.icon = o.icon;
    if (o.color) on.color = o.color;
    if (Object.keys(on).length) out.on = on;
    if (b.on_action && b.on_action.action) out.on_action = cleanAct(b.on_action);
  }
  return out;
});
const isDirty = () => JSON.stringify(clean(root)) !== savedSnapshot;
function fillDefaults(b) {
  b.args = b.args || {};
  if (b.action === "media") { if (!b.args.key) b.args.key = "play_pause"; if (!b.args.times) b.args.times = 1; }
  if (b.action === "webcam_mode" && b.args.on === undefined) b.args.on = true;
  if (b.action === "folder") b.buttons = b.buttons || [];
  if (b.action === "steps" && !Array.isArray(b.args.steps)) b.args.steps = [{ action: "hotkey", args: {} }];
  return b;
}
function actText(x) {
  const a = (x && x.args) || {};
  const t = { open_app: a.name, close_app: a.name, open_path: a.path, open_url: a.url, web_search: a.query && `“${a.query}”`, hotkey: a.keys, type_text: a.text && `“${a.text.slice(0, 30)}”`,
    media: MEDIA_KEYS[a.key] + (a.times > 1 ? ` ×${a.times}` : ""), webcam_mode: a.on === false ? "off" : "on", play_sound: soundName(a.id),
    set_volume: a.percent != null && a.percent !== "" && a.percent + "%", wait: a.seconds && a.seconds + " s", say: a.text && `“${a.text}”`, jarvis: a.text && `“${a.text}”`,
    button: a.id && ((walkAll().find((o) => o.id === a.id) || {}).label || a.id) }[x.action];
  return ((stepInfo(x.action) || {}).label || x.action.replace(/_/g, " ")) + (t ? " · " + t : "");
}
function summary(b) {
  if (b.action === "folder") { const n = (b.buttons || []).length; return `Folder · ${n} button${n === 1 ? "" : "s"}`; }
  if (b.action === "steps") { const s = b.args.steps || []; return `${s.length} step${s.length === 1 ? "" : "s"}: ` + s.map((x) => (stepInfo(x.action) || {}).label || x.action).join(" → "); }
  return actText(b);
}
function soundName(id) {
  if (!id) return "";
  const s = (cfg.sounds || []).find((x) => x.id === id);
  return s ? s.name : "missing sound";
}
function appKnown(name) {
  const v = (name || "").trim().toLowerCase();
  if (!v) return null;
  const apps = cfg.apps || [];
  return apps.find((a) => a.toLowerCase() === v) || apps.find((a) => a.toLowerCase().includes(v)) || false;
}
/* empty fields of one {action, args}; `where` names it ("Long press", "Step 2") */
function actIssues(x, where, f) {
  const info = stepInfo(x.action), out = [];
  if (x.action === "steps") {
    const steps = x.args?.steps || [];
    const at = f || "steps";
    if (!steps.length) return [{ lvl: "err", text: where ? where + ": add a step" : "Add a step", f: at }];
    if (steps.length > stepLimit()) return [{ lvl: "err", text: `${where ? where + ": " : ""}Keep at most ${stepLimit()} steps`, f: at }];
    return steps.flatMap((step, i) => actIssues(step, `${where ? where + ", " : ""}Step ${i + 1}`, at));
  }
  if (info) info.args.forEach((a) => {
    if (a.type === "steps" || !NEEDS_VALUE(a) || a.type === "num") return;
    if (!String((x.args || {})[a.k] ?? "").trim()) out.push({ lvl: "err", text: `${where ? where + ": " : ""}${a.label || a.k} is empty`, f: f || a.k });
  });
  return out;
}
function issuesOf(b) {
  const out = [];
  if (!(b.label || "").trim()) out.push({ lvl: "err", text: "No label", f: "label" });
  if ([...phrasesOf(b).join(", ")].length > 200) out.push({ lvl: "err", text: "Use at most 200 characters for all voice phrases", f: "say" });
  if (b.action === "folder") {
    if (!(b.buttons || []).length) out.push({ lvl: "warn", text: "Empty folder (open it and add buttons)", f: "" });
  } else out.push(...actIssues(b, ""));
  if (b.action === "open_app" && appKnown(b.args.name) === false) out.push({ lvl: "warn", text: "App not in the Start menu (Jarvis will try a close match)", f: "name" });
  if (b.hold && b.hold.action) out.push(...actIssues(b.hold, "Long press", "hold"));
  if (b.state && b.on_action && b.on_action.action) out.push(...actIssues(b.on_action, "Tap while on", "state"));
  const mine = phrasesOf(b).map((p) => p.toLowerCase());
  walkAll().forEach((o) => { if (o !== b) phrasesOf(o).forEach((p) => { if (mine.includes(p.toLowerCase())) out.push({ lvl: "warn", text: `Voice phrase “${p}” is also on ${o.label || "another button"}`, f: "say" }); }); });
  return out;
}

/* ---------- history */
function snap(group) {
  const s = JSON.stringify(root), top = hist.list[hist.i];
  if (top && top.b === s) { if (top) { top.sel = selKey; top.path = path.slice(); } return; }
  const now = Date.now(), item = { b: s, sel: selKey, path: path.slice() };
  if (group && group === hist.g && now - hist.t < 1200 && hist.i > 0) hist.list[hist.i] = item;
  else { hist.list = hist.list.slice(0, hist.i + 1); hist.list.push(item); if (hist.list.length > 150) hist.list.shift(); hist.i = hist.list.length - 1; }
  hist.g = group || ""; hist.t = now;
}
function restore(step) {
  if (buttonsOffline) return;
  const j = hist.i + step;
  if (j < 0 || j >= hist.list.length) return;
  const keep = selKey, h = hist.list[j];
  hist.i = j; hist.g = "";
  root = JSON.parse(h.b);
  walkAll().forEach((b) => { if (savedIds.has(b._k)) { b.id = savedIds.get(b._k); b._auto = false; } });
  /* stay in the open folder if it still exists, else go where that edit happened */
  const here = path.slice(); buttons = levelFor(here);
  if (path.length !== here.length || !(buttons.some((b) => b._k === keep) || buttons.some((b) => b._k === h.sel))) buttons = levelFor(h.path || []);
  selKey = buttons.some((b) => b._k === keep) ? keep : (h.sel ?? (buttons[0] && buttons[0]._k));
  if (!buttons.some((b) => b._k === selKey)) selKey = buttons[0] ? buttons[0]._k : null;
  followSel(); renderAll(); renderCrumb();
}
const undo = () => restore(-1), redo = () => restore(1);

/* ---------- top-level renders */
function changed(group) { snap(group); renderPreview(); renderIssues(); renderPresets(); updateDirty(); renderHead(); renderCrumb(); }
function renderAll() { renderPreview(); renderInspector(); renderIssues(); renderPresets(); updateDirty(); }
/* a deep copy with private _k keys on every button (folders too) */
const withKeys = (list) => (list || []).map((b) => fillDefaults({ ...JSON.parse(JSON.stringify(b)), _k: ++keySeq,
  ...(b.action === "folder" ? { buttons: withKeys(b.buttons) } : {}) }));
function setButtons(list, markSaved, keepHistory) {
  root = withKeys(list);
  buttonsSaveFailed = "";
  if (markSaved) savedSnapshot = JSON.stringify(clean(root));
  $("b-loading").hidden = true;
  $("b-editor").hidden = false;
  buttons = levelFor(path);
  if (!buttons.some((b) => b._k === selKey)) selKey = buttons[0] ? buttons[0]._k : null;
  if (!keepHistory) { hist.list = []; hist.i = -1; }
  snap(); followSel(); renderAll(); renderCrumb();
}
function updateDirty() {
  const d = isDirty();
  const showSave = d || buttonsSaving;
  $("savebar").hidden = !showSave;
  $("savebar").classList.toggle("show", showSave);
  $("b-save-status").textContent = buttonsSaving ? "Saving…" : buttonsOffline ? "Hub offline · edits kept" :
    buttonsSaveFailed && d ? "Save failed: " + buttonsSaveFailed : "Unsaved changes";
  $("b-save").textContent = buttonsSaveFailed && d ? "Retry save" : "Save to phone";
  $("b-save").disabled = $("b-discard").disabled = buttonsSaving || buttonsOffline;
  $("nav-dirty").classList.toggle("show", d);
  const n = buttons.length, pg = pageCount(), all = walkAll().length;
  $("b-count").textContent = `${n} button${n === 1 ? "" : "s"}` + (pg > 1 ? ` · ${pg} pages` : "") + (all !== n ? ` · ${all} in all` : "");
  $("b-undo").disabled = buttonsOffline || hist.i <= 0;
  $("b-redo").disabled = buttonsOffline || hist.i >= hist.list.length - 1;
  $("b-add").disabled = $("b-import").disabled = buttonsOffline;
}
function setButtonsOffline(offline) {
  if (buttonsOffline === offline) return;
  buttonsOffline = offline;
  $("b-offline").hidden = !offline;
  $("insp").inert = $("b-presets").inert = offline;
  if (offline) {
    recording?.stop();
    clearPreviewDrag();
  }
  if (cfg && !$("b-editor").hidden) { renderPreview(); updateDirty(); }
}
function followSel() { const i = idxOf(selKey); if (i >= 0) pvPage = pageOf(i); pvPage = Math.min(pvPage, pageCount() - 1); }
/* "Buttons › Games › More" above the phone; each part goes back to that folder (drop a tile on one to move it there) */
function renderCrumb() {
  const box = $("pcrumb"); if (!box) return;
  const names = []; let list = root;
  path.forEach((k) => { const f = list.find((b) => b._k === k); names.push(f); list = f.buttons; });
  box.hidden = !path.length;
  box.innerHTML = [`<button data-d="0">${svg("home")}Buttons</button>`, ...names.map((f, i) => `<i>›</i><button data-d="${i + 1}"${i === names.length - 1 ? ' class="on"' : ""}>${svg("folder")}${esc(f.label || "Folder")}</button>`)].join("");
  $$("button", box).forEach((x) => {
    const d = +x.dataset.d, to = path.slice(0, d);
    x.onclick = () => { if (d < path.length) goFolder(to, path[d]); };
    x.ondragover = (e) => { if (dragK == null || d >= path.length) return; e.preventDefault(); x.classList.add("drop"); };
    x.ondragleave = () => x.classList.remove("drop");
    x.ondrop = (e) => { e.preventDefault(); x.classList.remove("drop"); if (dragK != null && d < path.length) moveInto(dragK, to); };
  });
}
/* folder keys from the top down to button k (null = not found) */
function pathOf(k, list = root, p = []) {
  for (const b of list) {
    if (b._k === k) return p;
    if (b.action === "folder") { const sub = pathOf(k, b.buttons || [], [...p, b._k]); if (sub) return sub; }
  }
  return null;
}
/* select button k wherever it is (opens its folder) */
function showBtn(k) {
  const p = pathOf(k);
  if (p && (p.length !== path.length || p.some((x, i) => x !== path[i]))) goFolder(p, k);
  selectBtn(k, false, true);
}
/* move button k (in the folder shown) into the folder at path `to` (its end) */
function moveInto(k, to) {
  if (buttonsOffline) return;
  const i = idxOf(k); clearPreviewDrag();
  if (i < 0) { renderPreview(); return; }
  const b = buttons[i], here = path.slice();
  if (b.action === "folder" && to.includes(b._k)) { toast("A folder can't go inside itself.", "err"); renderPreview(); return; }
  const dest = levelFor(to); path = here;                         /* levelFor sets path: put it back */
  if (dest === buttons) { renderPreview(); return; }
  buttons.splice(i, 1); dest.push(b);
  const n = buttons[i] || buttons[i - 1]; selKey = n ? n._k : null;
  followSel(); changed(); renderInspector(); renderCrumb();
  toast(`Moved ${b.label || "the button"} to ${to.length ? (walkAll().find((x) => x._k === to[to.length - 1]) || {}).label || "the folder" : "the first screen"}.`, "ok");
}
function selectBtn(k, focusLabel, scroll) {
  if (selKey !== k) { selKey = k; iconQuery = ""; followSel(); renderPreview(); renderInspector(); }
  if (focusLabel) { const l = $("i-label"); if (l) { l.focus(); l.select(); } }
  /* one column (narrow window / phone): a click jumps down to the inspector; arrow keys stay on the grid */
  if ((scroll || focusLabel) && window.innerWidth <= 1280) $("insp").scrollIntoView({ behavior: "smooth", block: "start" });
}
/* put the caret where an issue is: "label", "say" or an action field (args key) */
function focusField(f) {
  const direct = { label: "i-label", say: "i-say-in" };
  const section = { steps: "i-args", hold: "i-hold-ma", state: "i-on-ma" };
  const el = direct[f] ? $(direct[f]) : section[f] ? $(section[f])?.querySelector("select, input, button")
    : f ? $("i-args").querySelector(`[data-arg="${f}"]`) : null;
  if (el) { el.focus({ preventScroll: true }); el.scrollIntoView({ block: "center" }); }
}

/* ---------- phone preview */
function previewScreen() {
  const screen = phoneInfo?.device?.screen || cfg.deck?.screen;
  if (!screen || !screen.w || !screen.h || !screen.density) return { w: 740, h: 360 };
  const ratio = screen.density / 160;
  const w = Math.round(Math.max(screen.w, screen.h) / ratio), h = Math.round(Math.min(screen.w, screen.h) / ratio);
  return Number.isFinite(w) && Number.isFinite(h) && h >= 120 ? { w, h } : { w: 740, h: 360 };
}
function fitPreview() {
  const scroll = $("pv-scroll");
  if (!scroll.clientWidth || !cfg) return;
  const { w, h } = previewScreen();
  /* Keep the real proportions. If fitting would make a control smaller than 44 CSS px, scroll locally. */
  const scale = Math.max(44 / pvSmallest, Math.min(1, (scroll.clientWidth - 2) / w));
  $("pv-screen").style.transform = `scale(${scale})`;
  $("pv-canvas").style.width = Math.ceil(w * scale) + "px";
  $("pv-canvas").style.height = Math.ceil(h * scale) + ($("pv-tail").hidden ? 0 : 50) + "px";
  $("pv-tail").style.top = Math.ceil(h * scale) + 4 + "px";
  const scrollable = scroll.scrollWidth > scroll.clientWidth + 1;
  $("pv-scroll-hint").hidden = !scrollable;
  if (scrollable && !pvHadScroll) scroll.scrollLeft = scroll.scrollWidth;
  pvHadScroll = scrollable;
}

function clearPreviewDrag() {
  clearTimeout(pvPageHover);
  pvPageHover = null;
  dragK = null;
  if (pvDragSource?.classList.contains("parked")) pvDragSource.remove();
  pvDragSource = null;
}

function renderPreview() {
  const g = $("pgrid"), pages = pageCount();
  pvPage = Math.min(pvPage, pages - 1);
  const { w, h } = previewScreen();
  const frame = $("pv-screen"), tabs = $("pdots"), tail = $("pv-tail");
  const clock = document.querySelector("#pv-screen .pv-top b");   /* the real time, like the panel */
  if (clock) clock.textContent = new Date().toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  frame.style.width = w + "px";
  frame.style.height = h + "px";
  tabs.hidden = pages <= 1;
  g.classList.toggle("dragging", dragK != null);
  /* Keep the native drag source attached while the hovered page is replaced. */
  if (pvDragSource && g.contains(pvDragSource)) {
    pvDragSource.classList.add("parked");
    $("pv-canvas").append(pvDragSource);
  }
  /* inside a folder the phone shows a Back tile first (then the folder's buttons) */
  const virt = off() ? [{ _back: true }, ...buttons] : buttons;
  const list = virt.slice(pvPage * PHONE_CAP, pvPage * PHONE_CAP + PHONE_CAP);
  /* Measure the unscaled artboard. The fallback is only used when the tab is hidden. */
  const width = g.clientWidth || Math.round((w - 36) * 1.15 / 2.15);
  const height = g.clientHeight || h - 49 - (pages > 1 ? 48 : 0);
  const L = window.SANAD_LAYOUT(pages > 1 ? PHONE_CAP : Math.max(1, list.length), width, height, 6);
  const slots = L.counts.reduce((a, c) => a + c, 0);
  const blanks = Math.max(0, slots - list.length);
  g.style.gridTemplateColumns = `repeat(${L.cols}, minmax(0, 1fr))`;
  g.style.gridTemplateRows = `repeat(${L.rows}, minmax(0, 1fr))`;
  const metrics = window.SANAD_TILE_METRICS(L);
  pvSmallest = Math.min(48, L.w, L.h);
  g.style.setProperty("--ico", metrics.icon + "px");
  g.style.setProperty("--fs", metrics.label + "px");
  const lastPage = pvPage === pages - 1;
  const add = (label) => `<button type="button" class="ptile add" data-add="1"${buttonsOffline ? " disabled" : ""}>
    <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 5v14M5 12h14"/></svg><span>${label}</span></button>`;
  // A full grid has no real empty slot. Put its editor-only Add slot after the frame.
  tail.hidden = !lastPage || blanks > 0;
  tail.innerHTML = tail.hidden ? "" : add("Add button at end");
  g.innerHTML = list.map((b) => {
    if (b._back) return `<div class="ptile back" data-back="1" title="Back to ${esc(path.length > 1 ? "the folder above" : "the first screen")} (drop a tile here to move it out)" role="button" tabindex="0">${svg("back", "")}<span>Back</span></div>`;
    const iss = issuesOf(b);
    /* two-state: the live state from the hub; the selected tile can be previewed "on" from the inspector */
    const now = b.id in deckLive.states ? deckLive.states[b.id] : ((cfg.deck || {}).now || {})[b.id];
    const on = !!b.state && (pvStates.get(b._k) ?? (now === true));
    const o = (on && b.on) || {}, color = o.color || (on ? b.color || "green" : b.color);
    const label = o.label || b.label;
    const tip = summary(b) + (b.hold && b.hold.action ? `\nLong press: ${actText(b.hold)}` : "") + (b.state ? `\nTwo states: ${b.state === "toggle" ? "toggles on each tap" : LIVE_STATES[b.state] || b.state}${on ? " (shown on)" : ""}` : "")
      + (phrasesOf(b).length ? `\nVoice: ${phrasesOf(b).join(", ")}` : "") + (b.action === "folder" ? "\nDouble-click to open" : "") + iss.map((x) => "\n⚠ " + x.text).join("");
    /* roving tabindex: Tab lands on the selected tile, the arrow keys move from there */
    const tabStop = b._k === selKey || (!list.some((x) => x._k === selKey) && b === list.find((x) => !x._back));
    const cls = (color ? " tc-" + color : "") + (on ? " lit" : "") + (b.action === "folder" ? " fold" : "") + (b.hold && b.hold.action ? " hashold" : "");
    return `<div class="ptile${b._k === selKey ? " sel" : ""}${cls}" draggable="${!buttonsOffline}" data-k="${b._k}" title="${esc(tip)}" role="button" tabindex="${tabStop ? 0 : -1}" aria-label="${esc((b.label || "Untitled") + ": " + summary(b))}" aria-pressed="${b._k === selKey}">`
      + (iss.length ? `<i class="wd${iss.some((x) => x.lvl === "err") ? " err" : ""}"></i>` : "")
      + (phrasesOf(b).length ? `<svg class="vc" viewBox="0 0 24 24">${ICONS.mic}</svg>` : "")
      + `${svg(o.icon || b.icon, "")}<span dir="auto">${esc(fillLabel(label) || "—")}</span></div>`;
  }).join("") + Array.from({ length: blanks }, (_, i) => i === 0 && lastPage
    ? add(!buttons.length && !off() ? "Add your first button" : "Add button")
    : `<div class="ptile blank" data-blank="1" aria-hidden="true"></div>`).join("");
  let row = 0, inRow = 0;
  $$(".ptile", g).forEach((t) => {
    while (row < L.counts.length - 1 && inRow >= L.counts[row]) { row++; inRow = 0; }
    inRow++; t.style.gridColumn = `span ${L.cols / L.counts[row]}`;
  });
  /* a drop in the middle of a folder tile puts the button inside; near its edges it reorders as usual */
  const intoZone = (t, e) => { const r = t.getBoundingClientRect(), x = (e.clientX - r.left) / r.width, y = (e.clientY - r.top) / r.height; return x > 0.2 && x < 0.8 && y > 0.2 && y < 0.8; };
  const afterTile = (t, e) => { const r = t.getBoundingClientRect(); return e.clientX >= r.left + r.width / 2; };
  [...$$(".ptile", g), ...$$(".ptile", tail)].forEach((t) => {
    const k = t.dataset.k ? +t.dataset.k : null, tb = k != null ? buttons[idxOf(k)] : null, isFolder = tb && tb.action === "folder";
    if (k != null) {
      t.onclick = () => {
        selectBtn(k, false, true);
        if (window.innerWidth > 1280) focusTile();
      };
      if (isFolder) t.ondblclick = () => openFolder(k);
      t.ondragstart = (e) => {
        if (buttonsOffline) { e.preventDefault(); return; }
        dragK = k; pvDragSource = t; t.classList.add("drag"); g.classList.add("dragging");
        e.dataTransfer.effectAllowed = "move"; e.dataTransfer.setData("text/plain", String(k));
      };
      t.ondragend = () => { if (dragK != null) { clearPreviewDrag(); renderPreview(); } };
    }
    if (t.dataset.add) t.onclick = () => addButton();
    if (t.dataset.back) {
      t.onclick = backFolder;
      t.ondragover = (e) => { if (dragK == null) return; e.preventDefault(); t.classList.add("drop"); };
      t.ondragleave = () => t.classList.remove("drop");
      t.ondrop = (e) => { e.preventDefault(); if (dragK != null) moveInto(dragK, path.slice(0, -1)); };
      return;
    }
    t.ondragover = (e) => {
      if (dragK == null || k === dragK) return;
      e.preventDefault(); e.dataTransfer.dropEffect = "move";
      const into = !!isFolder && intoZone(t, e);
      t.classList.add("drop");
      t.classList.toggle("into", into);
      t.classList.toggle("after", k != null && !into && afterTile(t, e));
      t.classList.toggle("before", k != null && !into && !afterTile(t, e));
    };
    t.ondragleave = () => t.classList.remove("drop", "into", "before", "after");
    t.ondrop = (e) => {
      e.preventDefault(); if (dragK == null) return;
      if (isFolder && intoZone(t, e)) { moveInto(dragK, [...path, k]); return; }
      if (k == null) moveTo(dragK, buttons.length - 1);
      else {
        const target = idxOf(k), from = idxOf(dragK);
        moveTo(dragK, target + (afterTile(t, e) ? 1 : 0) - (from < target ? 1 : 0));
      }
    };
  });
  tabs.innerHTML = pages > 1 ? Array.from({ length: pages }, (_, i) => {
    return `<button type="button" aria-label="Page ${i + 1}"${i === pvPage ? ' class="on" aria-current="page"' : ""} data-p="${i}">${i + 1}</button>`;
  }).join("") : "";
  $$("button", tabs).forEach((x) => {
    const p = +x.dataset.p;
    x.onclick = () => {
      if (p === pvPage) return;
      pvPage = p;
      const i = Math.max(0, p * PHONE_CAP - off());
      selKey = buttons[i]?._k ?? null;
      iconQuery = "";
      renderPreview(); renderInspector();
      tabs.querySelector(`[data-p="${p}"]`)?.focus({ preventScroll: true });
    };
    x.ondragover = (e) => { if (dragK == null) return; e.preventDefault(); x.classList.add("drop");
      if (!pvPageHover && p !== pvPage) pvPageHover = setTimeout(() => {
        pvPageHover = null; pvPage = p; renderPreview();
      }, 700); };
    x.ondragleave = () => { x.classList.remove("drop"); clearTimeout(pvPageHover); pvPageHover = null; };
    x.ondrop = (e) => { e.preventDefault(); if (dragK == null) return;
      if (pageOf(idxOf(dragK)) === p) { clearPreviewDrag(); renderPreview(); return; }
      moveTo(dragK, Math.max(0, Math.min(p * PHONE_CAP - off(), buttons.length - 1))); };
  });
  fitPreview();
}
function moveTo(k, to) {
  if (buttonsOffline) return;
  const from = idxOf(k);
  clearPreviewDrag();
  if (from < 0 || to < 0 || from === to) { renderPreview(); return; }
  const [b] = buttons.splice(from, 1);
  buttons.splice(Math.min(to, buttons.length), 0, b);
  selKey = k; followSel(); changed(); renderInspector();
  $("b-moved").textContent = `${b.label || "Button"} moved to position ${idxOf(k) + 1}, page ${pvPage + 1}.`;
}
function flashTile(k, ok) {
  const t = $$(".ptile[data-k]").find((x) => +x.dataset.k === k);
  if (!t) return;
  t.classList.add(ok ? "ok" : "fail"); setTimeout(() => t.classList.remove("ok", "fail"), 900);
}

/* ---------- issues & presets */
function renderIssues() {
  const rows = [];
  walkAll().forEach((b) => issuesOf(b).forEach((x) => rows.push({ b, ...x })));     /* every folder too */
  $("b-issues-box").hidden = !rows.length;
  rows.sort((a, b) => (a.lvl === "err" ? 0 : 1) - (b.lvl === "err" ? 0 : 1));
  $("b-issues").innerHTML = rows.slice(0, 8).map((r) => `<button class="issue ${r.lvl}" data-k="${r.b._k}"><b>${esc(r.b.label || "Untitled button")}</b><span>${esc(r.text)}</span></button>`).join("")
    + (rows.length > 8 ? `<div class="hint">…and ${rows.length - 8} more</div>` : "");
  $$(".issue", $("b-issues")).forEach((x, i) => x.onclick = () => { showBtn(+x.dataset.k); focusField(rows[i].f); });
}
function renderPresets() {
  const sig = (b) => b.action + JSON.stringify(Object.entries(b.args || {}).filter(([k]) => k !== "times").sort());
  const have = new Set(walkAll().filter((b) => b.action !== "folder").map(sig));
  const list = PRESETS.filter((p) => cfg.actions.includes(p.action));
  $("b-presets").innerHTML = list.map((p, i) => `<button class="preset${have.has(sig(p)) ? " have" : ""}" data-i="${i}" title="${esc(summary(p))}${have.has(sig(p)) ? " (already on the phone)" : ""}">${svg(p.icon)}${esc(p.label)}</button>`).join("");
  $$(".preset", $("b-presets")).forEach((x) => x.onclick = () => { const p = list[+x.dataset.i]; addButton(JSON.parse(JSON.stringify(p))); toast(`Added ${p.label}`, "ok"); });
}

/* ---------- add / duplicate / delete */
function addButton(from) {
  if (buttonsOffline) return;
  const b = fillDefaults(from ? { id: "", say: "", ...from, _k: ++keySeq } : { id: "", label: "New", icon: "dot", action: "open_app", args: {}, say: "", _auto: true, _k: ++keySeq });
  buttons.push(b);
  selKey = b._k; iconQuery = ""; followSel(); changed(); renderInspector();
  if (!from) { const l = $("i-label"); if (l) { l.focus(); l.select(); } }
}
function dupButton(b) {
  if (buttonsOffline) return;
  /* "Chrome" → "Chrome 2", "Chrome 2" → "Chrome 3" (not "Chrome 2 2"), skipping numbers already used */
  const base = (b.label || "").trim().replace(/\s+\d+$/, "") || "Button";
  let n = 2; while (buttons.some((o) => (o.label || "").trim() === `${base} ${n}`)) n++;
  /* deep copy: a folder's buttons, steps and the long-press action are the copy's own (new keys, ids set on save) */
  const noIds = (l) => l.map((x) => ({ ...x, id: "", say: "", ...(x.action === "folder" ? { buttons: noIds(x.buttons || []) } : {}) }));
  const [c] = withKeys(noIds([JSON.parse(JSON.stringify(b))]));
  Object.assign(c, { label: `${base.slice(0, 23 - String(n).length)} ${n}`, _auto: false });
  buttons.splice(buttons.indexOf(b) + 1, 0, c); selKey = c._k; followSel(); changed(); renderInspector();
}
function delButton(b) {
  if (buttonsOffline) return;
  const i = buttons.indexOf(b); if (i < 0) return;
  buttons.splice(i, 1);
  const n = buttons[i] || buttons[i - 1]; selKey = n ? n._k : null;
  followSel(); changed(); renderInspector();
  const inside = b.action === "folder" ? walkAll(b.buttons || []).length : 0;
  toast(`Deleted ${b.label || "button"}${inside ? ` and the ${inside} button${inside === 1 ? "" : "s"} inside` : ""}. Ctrl+Z brings it back.`);
}
function nudge(b, d) { const i = buttons.indexOf(b), j = i + d; if (i < 0 || j < 0 || j >= buttons.length) return; moveTo(b._k, j); }
async function testButton(b, which) {
  if (b.action === "folder" && !which) { openFolder(b._k); return; }
  const issue = actIssues(which ? b[which] : b, "", which === "hold" ? "hold" : undefined)[0];
  if (issue) { toast(issue.text, "err"); focusField(issue.f); return; }
  try {
    const r = await api("POST", "/api/admin/run", { ...clean([b])[0], ...(which ? { run: which } : {}) });
    const bad = /fail|doesn't exist|not allowed|unknown|couldn't|can't|not found|nothing to/i.test(r.text || "");
    flashTile(b._k, !bad); toast(r.text || "Done", bad ? "err" : "ok");
  } catch (e) { flashTile(b._k, false); toast(e.message, "err"); }
}

/* ---------- inspector */
function renderInspector() {
  const box = $("insp"), b = cur();
  box.scrollTop = 0;
  if (!b) {
    box.innerHTML = `<div class="iempty">${svg("dot")}<div>${buttons.length ? "No button selected." : path.length ? "This folder is empty." : "No buttons yet."}</div>
      <div class="hint">${buttons.length ? "Select a tile to edit it." : "Use Add to create a button, or choose a preset."}</div></div>`;
    return;
  }
  box.innerHTML = `
    <div class="ihead">
      <div class="tile" id="i-tile"></div>
      <div class="tt"><b id="i-title"></b><small id="i-where"></small>
        <div class="itools">
          <button class="b sm primary" data-do="test"><svg class="i" viewBox="0 0 24 24"><path d="M7 5v14l11-7z"/></svg><span id="i-run-label"></span></button>
          <span class="inudge">
          <button class="b sm icon" data-do="left" aria-label="Move earlier" title="Move earlier (Alt+←)"><svg class="i" viewBox="0 0 24 24"><path d="M15 6l-6 6 6 6"/></svg></button>
          <button class="b sm icon" data-do="right" aria-label="Move later" title="Move later (Alt+→)"><svg class="i" viewBox="0 0 24 24"><path d="M9 6l6 6-6 6"/></svg></button></span>
          <button class="b sm" data-do="dup" title="Duplicate (Ctrl+D)">Duplicate</button>
          <button class="b sm danger" data-do="del" title="Delete (Del)">Delete</button>
          <button class="b sm tolayout" data-do="layout" title="Back to the phone layout"><svg class="i" viewBox="0 0 24 24"><path d="M12 19V5M5 12l7-7 7 7"/></svg>Layout</button>
        </div></div>
    </div>
    <div class="isec"><div class="lbl"><span>Label</span><span class="cnt" id="i-cnt"></span></div>
      <input id="i-label" maxlength="24" dir="auto" placeholder="Shown under the icon" value="${esc(b.label)}">
      <details class="vmore"${/\{[a-z_]+\}/.test(b.label || "") ? " open" : ""}><summary>Add a live value (CPU, time, prayer…)</summary>
      <div class="vchips" id="i-vars" title="Live values: click one to add it to the label">${Object.entries(VARS).map(([k, l]) => `<button data-v="${k}" title="${esc(l)}">{${k}}</button>`).join("")}</div></details></div>
    <div class="isec"><div class="lbl"><span>Icon</span><span class="dim" id="i-icon-name"></span></div>
      <input id="i-icon-q" placeholder="Search icons (e.g. sound, web, screenshot)" value="${esc(iconQuery)}"><div class="igrid" id="i-icons"></div></div>
    <div class="isec"><div class="lbl"><span>Colour</span><span class="dim">dark tint, safe for the AMOLED</span></div><div class="swatches bsw" id="i-color"></div></div>
    <div class="isec"><div class="lbl"><span>When tapped</span></div>
      <div class="acts" id="i-acts"></div><p class="adesc" id="i-desc"></p><div class="args2" id="i-args"></div></div>
    <div class="isec" id="i-state-sec"><div class="lbl"><span>Two states</span><span class="dim">optional</span></div><div id="i-state"></div></div>
    <div class="isec" id="i-hold-sec"><div class="lbl"><span>Long press</span><span class="dim">optional</span></div><div id="i-hold"></div></div>
    <div class="isec"><div class="lbl"><span>Voice phrases</span><span class="dim">optional</span></div>
      <div class="phrases" id="i-say"></div>
      <div class="sub">“Hey Jarvis, <i>phrase</i>” runs this button${b.action === "folder" ? " (a folder opens on the phone)" : ""}. Press Enter or comma after each one.</div></div>
    <div class="isec"><div class="lbl"><span>Folder</span></div><select id="i-move"></select></div>
    <div class="isec ifoot"><span>ID <code id="i-id">${esc(b.id || "set when saved")}</code></span><span>Arabic and English labels both work on the phone.</span></div>`;
  $$("[data-do]", box).forEach((x) => {
    const d = x.dataset.do;
    x.onclick = d === "del" ? () => armed(x, "Delete?", () => delButton(b))
      : d === "test" ? () => testButton(b) : d === "dup" ? () => dupButton(b)
      : d === "layout" ? () => { $("pgrid").scrollIntoView({ behavior: "smooth", block: "center" }); focusTile(); }
      : () => nudge(b, d === "left" ? -1 : 1);
  });
  const label = $("i-label");
  label.oninput = () => { b.label = label.value; b._auto = false; changed("label" + b._k); };
  label.onkeydown = (e) => { if (e.key === "Enter") { e.preventDefault(); label.blur(); if (window.innerWidth > 1280) focusTile(); } };
  const q = $("i-icon-q");
  q.oninput = () => { iconQuery = q.value; renderIcons(); };
  q.onkeydown = (e) => { if (e.key === "Enter") { const f = $("i-icons").querySelector("button"); if (f) f.click(); } };
  $$("button", $("i-vars")).forEach((x) => {
    x.onmousedown = (e) => e.preventDefault();          /* keep the caret in the label */
    x.onclick = () => {
      const t = `{${x.dataset.v}}`, s = label.selectionStart ?? label.value.length, e2 = label.selectionEnd ?? s;
      if ((label.value.length - (e2 - s) + t.length) > 24) { toast("The label is 24 characters at most.", "err"); return; }
      label.value = label.value.slice(0, s) + t + label.value.slice(e2); label.focus(); label.setSelectionRange(s + t.length, s + t.length);
      b.label = label.value; b._auto = false; changed("label" + b._k);
    };
  });
  swatchRow($("i-color"), b.color, (c) => { b.color = c; changed(); });
  renderHead(); renderIcons(); renderActs(); renderArgs(); renderPhrases(); renderState(); renderHold(); renderMove();
}
/* "no colour" + the 8 tints; onPick("" | name) */
function swatchRow(box, value, onPick) {
  box.innerHTML = `<button class="sw none${!value ? " on" : ""}" data-c="" title="No colour" aria-label="No colour"></button>`
    + Object.entries(COLORS).map(([n, c]) => `<button class="sw${value === n ? " on" : ""}" data-c="${n}" title="${n}" aria-label="${n}" style="background:${c}"></button>`).join("");
  $$("button", box).forEach((x) => x.onclick = () => { $$("button", box).forEach((y) => y.classList.toggle("on", y === x)); onPick(x.dataset.c || undefined); });
}
/* one compact {action, args} editor (a step, the long press, the tap while on). kinds: action names allowed */
function miniAct(box, x, kinds, group) {
  const info = stepInfo(x.action) || { args: [] };
  const options = kinds.includes(x.action) ? kinds : [x.action, ...kinds];
  const sel = `<select class="ma-a" aria-label="Action">${options.map((a) => `<option value="${esc(a)}"${a === x.action ? " selected" : ""}>${esc((stepInfo(a) || {}).label || a)}</option>`).join("")}</select>`;
  const field = (a) => {
    const v = (x.args || {})[a.k] ?? "";
    const at = `data-k="${a.k}" aria-label="${esc(a.label || "Media key")}"`;
    if (a.type === "media") return `<select ${at}>${Object.entries(MEDIA_KEYS).map(([k, l]) => `<option value="${k}"${k === (v || "play_pause") ? " selected" : ""}>${l}</option>`).join("")}</select>`
      + (/^volume_/.test(v || "") ? `<input type="number" min="1" max="20" data-k="times" title="Steps" value="${esc((x.args || {}).times || 1)}">` : "");
    if (a.type === "times" || a.type === "steps") return "";
    if (a.type === "onoff") return `<select ${at} data-bool="1"><option value="true"${v !== false ? " selected" : ""}>Turn on</option><option value="false"${v === false ? " selected" : ""}>Turn off</option></select>`;
    if (a.type === "sound") return `<select ${at}><option value="">Pick a sound…</option>${(cfg.sounds || []).map((s) => `<option value="${esc(s.id)}"${s.id === v ? " selected" : ""}>${esc(s.name)}</option>`).join("")}</select>`;
    if (a.type === "button") return `<select ${at}><option value="">Pick a button…</option>${walkAll().filter((o) => o.id && o.action !== "folder" && o !== cur()).map((o) => `<option value="${esc(o.id)}"${o.id === v ? " selected" : ""}>${esc(o.label || o.id)}</option>`).join("")}</select>`;
    if (a.type === "num") return `<input type="number" min="0" max="60" step="0.5" ${at} placeholder="${esc(a.label)}" value="${esc(v === "" ? 1 : v)}">`;
    const list = a.type === "app" ? ' list="apps"' : a.type === "path" ? ' list="paths"' : "";
    return `<input ${at}${list} placeholder="${esc(a.type === "keys" ? "ctrl+shift+m" : a.ph || a.label || "")}" value="${esc(v)}" spellcheck="false"${a.type === "keys" ? ' class="mono"' : ""}>`;
  };
  box.innerHTML = `<div class="ma">${sel}${info.args.map(field).join("")}</div>`;
  if (x.action === "steps" && kinds.includes("steps")) {
    const list = document.createElement("div");
    list.className = "b-alt-steps";
    box.appendChild(list);
    renderSteps(list, x, group);
  }
  box.querySelector(".ma-a").onchange = (e) => {
    x.action = e.target.value; x.args = {}; fillDefaults(x); miniAct(box, x, kinds, group); changed();
    box.querySelector(".ma-a").focus();
  };
  $$(":scope > .ma > [data-k]", box).forEach((el) => el.oninput = () => {
    x.args = x.args || {};
    let v = el.value;
    if (el.dataset.bool) v = v === "true"; else if (el.type === "number") v = Math.max(0, +v || 0);
    x.args[el.dataset.k] = v;
    if (el.dataset.k === "key") { miniAct(box, x, kinds, group); box.querySelector("[data-k=key]").focus(); }
    changed(group + el.dataset.k);
  });
}
const PC_KINDS = () => Object.keys(ACTION_INFO).filter((a) => !["folder", "steps"].includes(a) && cfg.actions.includes(a));
/* "Several steps": the list, each with move / remove */
function renderSteps(box, b, group = "") {
  const steps = b.args.steps = b.args.steps || [];
  const kinds = [...PC_KINDS(), ...Object.keys(STEP_EXTRA)];
  const max = stepLimit(), full = steps.length >= max;
  const addStep = (step) => {
    if (steps.length >= max) return;
    steps.push(step); renderSteps(box, b, group); changed();
    box.querySelector(".bstep:last-child .ma-a")?.focus();
  };
  box.innerHTML = `<div class="bsteps">${steps.map((_, i) => `<div class="bstep"><span class="n">${i + 1}</span><div class="ma-box" data-i="${i}"></div>
      <span class="sb"><button class="b sm icon" data-mv="${i},-1" aria-label="Move step up" title="Move up"${i === 0 ? " disabled" : ""}>↑</button><button class="b sm icon" data-mv="${i},1" aria-label="Move step down" title="Move down"${i === steps.length - 1 ? " disabled" : ""}>↓</button><button class="b sm icon" data-rm="${i}" aria-label="Remove step" title="Remove step">✕</button></span></div>`).join("")}</div>
    <div class="row b-step-tools"><button class="b sm" data-add-step${group ? "" : ' id="i-step-add"'}${full ? " disabled" : ""}><svg class="i" viewBox="0 0 24 24"><path d="M12 5v14M5 12h14"/></svg>Add step</button>
      <button class="b sm" data-add-wait${group ? "" : ' id="i-step-wait"'}${full ? " disabled" : ""} title="Add a 0.5 s pause">+ Wait</button>
      <span class="dim">${steps.length} / ${max} steps</span></div>
    <div class="sub">${steps.length ? "Runs in order and stops at the first failure." : "Add a step to choose the first action."}</div>`;
  $$(".ma-box", box).forEach((el) => miniAct(el, steps[+el.dataset.i], kinds, `${group || "step" + b._k}:${el.dataset.i}:`));
  $$("[data-mv]", box).forEach((x) => x.onclick = () => {
    const [i, d] = x.dataset.mv.split(",").map(Number);
    [steps[i], steps[i + d]] = [steps[i + d], steps[i]];
    renderSteps(box, b, group); changed();
    const next = box.querySelector(`[data-mv="${i + d},${d}"]`);
    (next.disabled ? box.querySelector(`[data-mv="${i + d},${-d}"]`) : next).focus();
  });
  $$("[data-rm]", box).forEach((x) => x.onclick = () => {
    const i = +x.dataset.rm;
    steps.splice(i, 1); renderSteps(box, b, group); changed();
    (box.querySelector(`[data-rm="${Math.min(i, steps.length - 1)}"]`) || box.querySelector("[data-add-step]")).focus();
  });
  box.querySelector("[data-add-step]").onclick = () => addStep({ action: "hotkey", args: {} });
  box.querySelector("[data-add-wait]").onclick = () => addStep({ action: "wait", args: { seconds: 0.5 } });
}
/* two states: none / toggle / follows something the hub knows; the "on" look; what a tap does while on */
function renderState() {
  const b = cur(), sec = $("i-state-sec"), box = $("i-state");
  sec.hidden = b.action === "folder";
  if (sec.hidden) return;
  const st = b.state || "", o = b.on = b.on || {};
  box.innerHTML = `<select id="i-st"><option value="">No: it always looks the same</option><option value="toggle"${st === "toggle" ? " selected" : ""}>Toggle: each tap switches on / off</option>
      <optgroup label="Lights up while…">${Object.entries(LIVE_STATES).map(([k, l]) => `<option value="${k}"${st === k ? " selected" : ""}>${esc(l)}</option>`).join("")}</optgroup></select>
    ${st ? `<div class="onbox">
      <div class="two"><input id="i-on-label" maxlength="24" dir="auto" placeholder="Label when on (empty = same)" value="${esc(o.label || "")}">
        <select id="i-on-icon"><option value="">Same icon</option>${Object.keys(ICONS).map((n) => `<option${o.icon === n ? " selected" : ""}>${n}</option>`).join("")}</select></div>
      <div class="swatches bsw" id="i-on-color"></div>
      <label class="row"><input type="checkbox" id="i-on-act"${b.on_action ? " checked" : ""}> A tap while on runs something else</label>
      <div id="i-on-ma"></div>
      <label class="b-preview-state" for="i-on-pv"><span>Preview state</span>
        <select id="i-on-pv"><option value="">Live</option><option value="off">Off</option><option value="on">On</option></select></label></div>` : ""}
    <div class="sub">${st === "toggle" ? "The hub remembers the toggle after a restart." : st ? "The phone tile follows the current state." : "Set a different label, icon or colour for the on state."}</div>`;
  $("i-st").onchange = (e) => {
    b.state = e.target.value || undefined;
    if (b.state && !o.color) o.color = b.state === "webcam" || b.state === "muted" || b.state === "discord_muted" ? "red" : "green";
    if (b.state === "webcam" && b.action === "webcam_mode" && !b.on_action) b.on_action = { action: "webcam_mode", args: { on: false } };
    if (!b.state) { delete b.on_action; pvStates.delete(b._k); }
    renderState(); changed();
  };
  if (!st) return;
  $("i-on-label").oninput = (e) => { o.label = e.target.value; changed("onl" + b._k); };
  $("i-on-icon").onchange = (e) => { o.icon = e.target.value || undefined; changed(); };
  swatchRow($("i-on-color"), o.color, (c) => { o.color = c; changed(); });
  $("i-on-act").onchange = (e) => { if (e.target.checked) b.on_action = fillDefaults({ action: b.action === "steps" || b.action === "folder" ? "hotkey" : b.action, args: b.action === "steps" ? {} : { ...b.args } }); else delete b.on_action; renderState(); changed(); };
  if (b.on_action) miniAct($("i-on-ma"), b.on_action, [...PC_KINDS(), "steps"], "ona" + b._k);
  const preview = $("i-on-pv");
  preview.value = pvStates.has(b._k) ? (pvStates.get(b._k) ? "on" : "off") : "";
  preview.onchange = () => {
    if (preview.value) pvStates.set(b._k, preview.value === "on"); else pvStates.delete(b._k);
    renderPreview();
  };
}
function renderHold() {
  const b = cur(), sec = $("i-hold-sec"), box = $("i-hold");
  sec.hidden = b.action === "folder";
  if (sec.hidden) return;
  box.innerHTML = `<label class="row"><input type="checkbox" id="i-hold-on"${b.hold ? " checked" : ""}> Hold the tile (half a second) to run another action</label>
    ${b.hold ? `<div id="i-hold-ma"></div><div class="row"><button class="b sm" id="i-hold-run"><svg class="i" viewBox="0 0 24 24"><path d="M7 5v14l11-7z"/></svg>Run the long press now</button></div>` : ""}
    <div class="sub">A corner dot marks tiles with a long-press action.</div>`;
  $("i-hold-on").onchange = (e) => { if (e.target.checked) b.hold = fillDefaults({ action: "media", args: { key: "mute", times: 1 } }); else delete b.hold; renderHold(); changed(); };
  if (!b.hold) return;
  miniAct($("i-hold-ma"), b.hold, [...PC_KINDS(), "steps"], "hold" + b._k);
  $("i-hold-run").onclick = () => testButton(b, "hold");
}
/* move the selected button to another folder (or out to the first screen) */
function renderMove() {
  const b = cur(), sel = $("i-move");
  const opts = [{ p: [], name: "First screen" }];
  const add = (list, p, depth) => list.forEach((f) => { if (f.action !== "folder" || f === b) return; opts.push({ p: [...p, f._k], name: "— ".repeat(depth) + (f.label || "Folder") }); add(f.buttons || [], [...p, f._k], depth + 1); });
  add(root, [], 1);
  const here = path.join(",");
  sel.innerHTML = opts.map((o, i) => `<option value="${i}"${o.p.join(",") === here ? " selected" : ""}>${esc(o.name)}${o.p.join(",") === here ? " (here)" : ""}</option>`).join("");
  sel.onchange = () => { const o = opts[+sel.value]; if (o.p.join(",") !== here) moveInto(b._k, o.p); };
}
function renderHead() {
  const b = cur(); if (!b || !$("i-tile")) return;
  $("i-tile").innerHTML = `${svg(b.icon, "")}<span>${esc(b.label || "—")}</span>`;
  $("i-title").textContent = b.label || "Untitled button";
  const i = buttons.indexOf(b);
  $("i-where").textContent = `${summary(b)} · #${i + 1}` + (pageCount() > 1 ? ` on page ${pageOf(i) + 1}` : "") + (path.length ? " · in a folder" : "");
  const n = (b.label || "").length;
  $("i-cnt").textContent = `${n}/24`; $("i-cnt").classList.toggle("max", n >= 20);
  $("i-label").classList.toggle("warn", !(b.label || "").trim());
  if ($("i-label").value !== b.label && document.activeElement !== $("i-label")) $("i-label").value = b.label;
  $("i-icon-name").textContent = b.icon;
  const runButton = $("i-run-label");
  runButton.textContent = b.action === "folder" ? "Open folder" : "Run now";
  runButton.parentElement.title = b.action === "folder" ? "Open in the preview" : "Run this action on the PC";
  $$("[data-do=left]", $("insp")).forEach((x) => x.disabled = i <= 0);
  $$("[data-do=right]", $("insp")).forEach((x) => x.disabled = i >= buttons.length - 1);
}
function renderIcons() {
  const b = cur(), q = iconQuery.trim().toLowerCase();
  const names = Object.keys(ICONS).filter((n) => !q || n.includes(q) || (ICON_WORDS[n] || "").includes(q));
  $("i-icons").innerHTML = names.map((n) => `<button aria-label="${n} icon" title="${n}" data-n="${n}" class="${n === b.icon ? "on" : ""}">${svg(n)}</button>`).join("")
    || `<div class="none">No icon matches “${esc(iconQuery)}”.</div>`;
  $$("button", $("i-icons")).forEach((x) => x.onclick = () => { b.icon = x.dataset.n; $$("button", $("i-icons")).forEach((y) => y.classList.toggle("on", y === x)); changed(); });
}
function renderActs() {
  const b = cur();
  const order = [...Object.keys(ACTION_INFO).filter((a) => cfg.actions.includes(a)), ...cfg.actions.filter((a) => !ACTION_INFO[a])];
  if (!order.includes(b.action)) order.push(b.action);
  $("i-acts").innerHTML = order.map((a) => `<button class="act${a === b.action ? " on" : ""}" data-a="${a}" title="${esc((ACTION_INFO[a] || {}).desc || "")}">${svg((ACTION_INFO[a] || {}).icon || "dot")}<span>${esc(actionLabel(a))}</span></button>`).join("");
  $("i-desc").textContent = (ACTION_INFO[b.action] || {}).desc || "";
  $$(".act", $("i-acts")).forEach((x) => x.onclick = () => {
    const a = x.dataset.a; if (a === b.action) return;
    if (b.action === "folder" && (b.buttons || []).length) { toast("This folder has buttons in it: move or delete them first.", "err"); return; }
    const oldIcon = (ACTION_INFO[b.action] || {}).icon;
    b.action = a; b.args = {}; fillDefaults(b);
    if (a === "folder") { delete b.hold; delete b.state; delete b.on_action; }
    renderState(); renderHold();
    if (b.icon === "dot" || b.icon === oldIcon) b.icon = (ACTION_INFO[a] || {}).icon || b.icon;
    if (b._auto) { b.label = (ACTION_INFO[a] && !ACTION_INFO[a].args.some(NEEDS_VALUE)) ? actionLabel(a).slice(0, 24) : "New"; $("i-label").value = b.label; }
    renderActs(); renderArgs(); renderIcons(); changed();
  });
}
function autoLabel(b) {
  if (!b._auto) return;
  const a = b.args;
  let s = "";
  if (b.action === "open_app") s = appKnown(a.name) || a.name || "";
  else if (b.action === "open_path") s = (a.path || "").replace(/[\\/]+$/, "").split(/[\\/]/).pop() || "";
  else if (b.action === "open_url") s = (a.url || "").replace(/^https?:\/\//, "").replace(/^www\./, "").split(/[/.?#]/)[0] || "";
  else if (b.action === "web_search") s = a.query || "";
  else if (b.action === "play_sound") s = soundName(a.id);
  if (!s) return;
  s = s.charAt(0).toUpperCase() + s.slice(1);
  b.label = s.slice(0, 24); $("i-label").value = b.label;
}
function renderArgs() {
  if (recording) recording.stop();
  const b = cur(), info = ACTION_INFO[b.action], box = $("i-args");
  if (!info) { box.innerHTML = `<div class="sub">This action has no editor here; its saved settings are kept.</div>`; return; }
  if (b.action === "steps") { renderSteps(box, b); return; }
  if (b.action === "folder") {
    const n = (b.buttons || []).length;
    box.innerHTML = `<div class="row"><button class="b sm primary" id="i-open"><svg class="i" viewBox="0 0 24 24">${ICONS.folder}</svg>Open folder</button><span class="muted">${n} button${n === 1 ? "" : "s"} inside</span></div>
      <div class="sub">Or double-click the tile. Drop a tile in the middle of a folder tile to move it in; drop it on Back (or on the path above the phone) to move it out.</div>`;
    $("i-open").onclick = () => openFolder(b._k);
    return;
  }
  box.innerHTML = info.args.map((a) => {
    const v = b.args[a.k] ?? "";
    if (a.type === "media") return `<div class="argf"><label>Key</label><div class="seg" id="i-media">${Object.entries(MEDIA_KEYS).map(([k, l]) => `<button data-v="${k}">${l}</button>`).join("")}</div></div>`;
    if (a.type === "times") return `<div class="argf" id="i-times-f"><label>Steps per tap</label><input type="number" data-arg="times" min="1" max="20" value="${esc(v || 1)}"><div class="sub">Each step is 2% on Windows.</div></div>`;
    if (a.type === "onoff") return `<div class="argf"><label>Webcam</label><div class="seg" id="i-onoff"><button data-v="true">Turn on</button><button data-v="false">Turn off</button></div></div>`;
    if (a.type === "keys") return `<div class="argf"><label>${esc(a.label)}</label><div class="keys"><input data-arg="keys" placeholder="ctrl+shift+m" value="${esc(v)}"><button class="b rec">Record</button></div>
      <div class="kbds" id="i-kbds"></div><div class="sub">Click Record, then press the shortcut (Esc cancels). Windows keeps some Win combos to itself, so type those: win+d, ctrl+alt+t, f13.</div></div>`;
    if (a.type === "text") return `<div class="argf"><label>${esc(a.label)}</label><textarea data-arg="text" rows="3" placeholder="Text to type at the cursor">${esc(v)}</textarea><div class="sub">A new line presses Enter.</div></div>`;
    if (a.type === "sound") {
      const list = cfg.sounds || [];
      const opts = [`<option value="">Pick a sound…</option>`, ...list.map((x, i) => `<option value="${esc(x.id)}"${x.id === v ? " selected" : ""}>${i + 1}. ${esc(x.name)} · ${Math.round(x.ms / 1000)} s</option>`)];
      if (v && !list.some((x) => x.id === v)) opts.push(`<option value="${esc(v)}" selected>Missing sound (${esc(v)})</option>`);
      return `<div class="argf"><label>${esc(a.label)}</label><select data-arg="id" dir="auto">${opts.join("")}</select><div class="sub">${list.length ? "Sounds come from Safi → Soundboard (name, trim and volume too)." : "No sounds yet. The soundboard plays sounds from Safi (a mic app for Windows): add them in Safi → Soundboard."}</div></div>`;
    }
    const list = a.type === "app" ? ' list="apps"' : a.type === "path" ? ' list="paths"' : "";
    return `<div class="argf"><label>${esc(a.label)}</label><input data-arg="${a.k}" placeholder="${esc(a.ph || "")}" value="${esc(v)}"${list} spellcheck="false"><div class="sub" id="i-sub-${a.k}"></div></div>`;
  }).join("");
  if ($("i-media")) seg("i-media", b.args.key, (v) => { b.args.key = v; showTimes(); changed(); });
  if ($("i-onoff")) seg("i-onoff", String(b.args.on !== false), (v) => { b.args.on = v === "true"; changed(); });
  $$("[data-arg]", box).forEach((el) => {
    el.oninput = () => {
      let v = el.value;
      if (el.dataset.arg === "times") v = Math.max(1, Math.min(20, parseInt(v, 10) || 1));
      b.args[el.dataset.arg] = v; autoLabel(b); argHints(); changed("arg" + el.dataset.arg + b._k);
    };
    if (el.dataset.arg === "times") el.onchange = () => { el.value = b.args.times; };
  });
  const rec = box.querySelector(".rec");
  if (rec) rec.onclick = () => recordKeys(rec, box.querySelector('[data-arg="keys"]'), b);
  showTimes(); argHints();
}
function showTimes() { const b = cur(), f = $("i-times-f"); if (f) f.hidden = !/^volume_/.test(b.args.key || ""); }
function argHints() {
  const b = cur(), a = b.args, set = (k, cls, html) => { const s = $("i-sub-" + k); if (s) { s.className = "sub " + cls; s.innerHTML = html; } };
  if (b.action === "open_app") {
    const hit = appKnown(a.name);
    if (hit === null) set("name", "", "Start typing to pick from your Start menu apps.");
    else if (hit) set("name", "ok", `✓ Found: ${esc(hit)}`);
    else set("name", "warn", "Not in the Start menu. Jarvis will try a close match; press Run now to check.");
  }
  if (b.action === "open_path") set("path", "", "<b>~</b> is your user folder. Press Run now to check the folder exists.");
  if (b.action === "open_url") {
    const u = (a.url || "").trim();
    set("url", "", u ? `Opens <code>${esc(/^https?:\/\//.test(u) ? u : "https://" + u)}</code>` : "e.g. youtube.com or a full link.");
  }
  if (b.action === "web_search") set("query", "", a.query ? `Searches Google for “${esc(a.query)}”` : "");
  const k = $("i-kbds");
  if (k) k.innerHTML = (a.keys || "").split("+").map((x) => x.trim()).filter(Boolean).map((x) => `<kbd>${esc(x)}</kbd>`).join("<i>+</i>");
}
function renderPhrases() {
  const b = cur(), box = $("i-say");
  const others = new Set(buttons.filter((o) => o !== b).flatMap((o) => phrasesOf(o).map((p) => p.toLowerCase())));
  box.innerHTML = phrasesOf(b).map((p, i) => `<span class="phrase${others.has(p.toLowerCase()) ? " dup" : ""}" dir="auto" title="${others.has(p.toLowerCase()) ? "Another button uses this phrase too" : ""}">${esc(p)}<button data-i="${i}" title="Remove “${esc(p)}”" aria-label="Remove ${esc(p)}">×</button></span>`).join("")
    + `<input id="i-say-in" dir="auto" placeholder="${phrasesOf(b).length ? "Add another…" : "e.g. open chrome, browser"}">`;
  const inp = $("i-say-in");
  /* refocus only when the change came from inside the box: on blur, focus has gone where the user clicked */
  const setList = (list, refocus) => { b.say = list.join(", "); changed(); renderPhrases(); if (refocus) $("i-say-in").focus(); };
  /* "a, b" pasted or typed → two phrases */
  const add = (refocus) => { const l = phrasesOf(b), fresh = inp.value.split(/[,،]/).map((s) => s.trim()).filter(Boolean); if (!fresh.length) return;
    fresh.forEach((v) => { if (!l.some((p) => p.toLowerCase() === v.toLowerCase())) l.push(v); }); inp.value = ""; setList(l, refocus); };
  inp.onkeydown = (e) => {
    if (e.key === "Enter" || e.key === "," || e.key === "،") { e.preventDefault(); add(true); }
    else if (e.key === "Backspace" && !inp.value && phrasesOf(b).length) { e.preventDefault(); setList(phrasesOf(b).slice(0, -1), true); }
  };
  inp.onblur = () => { if (inp.value.trim()) add(false); };
  box.onclick = (e) => { if (e.target === box) inp.focus(); };
  $$("button", box).forEach((x) => {
    x.onmousedown = (e) => e.preventDefault();   /* keep the typed text in the box (no blur → add) */
    x.onclick = (e) => { e.stopPropagation(); const l = phrasesOf(b); l.splice(+x.dataset.i, 1); setList(l, true); };
  });
}

/* shortcut recorder */
let recording = null;
const KEYNAME = { Control: "ctrl", Shift: "shift", Alt: "alt", Meta: "win", " ": "space", Escape: "esc", ArrowUp: "up", ArrowDown: "down", ArrowLeft: "left", ArrowRight: "right", PageUp: "pageup", PageDown: "pagedown", Delete: "delete", Backspace: "backspace", Enter: "enter", Tab: "tab", Insert: "insert", Home: "home", End: "end", PrintScreen: "printscreen", Pause: "pause", CapsLock: "capslock" };
function recordKeys(btn, input, b) {
  if (recording) { const same = recording.btn === btn; recording.stop(); if (same) return; }
  btn.classList.add("on"); btn.textContent = "Press keys…";
  const onKey = (e) => {
    e.preventDefault(); e.stopPropagation();
    if (tab !== "buttons" || !btn.isConnected) { stop(); return; }
    if (e.repeat || ["Control", "Shift", "Alt", "Meta", "AltGraph", "OS"].includes(e.key)) return;
    if (e.key === "Escape" && !e.ctrlKey && !e.shiftKey && !e.altKey && !e.metaKey) { stop(); return; }   /* Esc alone cancels; type "esc" to bind it */
    const parts = [];
    if (e.ctrlKey) parts.push("ctrl"); if (e.shiftKey) parts.push("shift"); if (e.altKey) parts.push("alt"); if (e.metaKey) parts.push("win");
    let k = KEYNAME[e.key] || (/^F\d{1,2}$/.test(e.key) ? e.key.toLowerCase() : null);
    if (!k && /^Key[A-Z]$/.test(e.code)) k = e.code.slice(3).toLowerCase();
    if (!k && /^Digit\d$/.test(e.code)) k = e.code.slice(5);
    if (!k && e.key.length === 1) k = e.key.toLowerCase();
    if (!k) return;
    parts.push(k);
    input.value = parts.join("+"); b.args.keys = input.value; argHints(); changed(); stop();
  };
  /* a click anywhere else (another tile, another tab) ends recording, so a stale recorder never eats keys */
  const onDown = (e) => { if (!btn.contains(e.target)) stop(); };
  const stop = () => { document.removeEventListener("keydown", onKey, true); document.removeEventListener("mousedown", onDown, true);
    btn.classList.remove("on"); btn.textContent = "Record"; recording = null; };
  document.addEventListener("keydown", onKey, true); document.addEventListener("mousedown", onDown, true);
  recording = { stop, btn };
}

/* ---------- toolbar, save, import/export, keyboard */
$("b-add").onclick = () => addButton();
$("b-undo").onclick = undo; $("b-redo").onclick = redo;
async function saveButtons() {
  if (buttonsOffline || buttonsSaving || !savedSnapshot) return;
  if (document.activeElement === $("i-say-in")) document.activeElement.blur();
  if (!isDirty()) { toast("No changes to save."); return; }
  const bad = walkAll().find((b) => issuesOf(b).some((x) => x.lvl === "err"));
  if (bad) { const x = issuesOf(bad).find((y) => y.lvl === "err"); toast(`${bad.label || "A button"}: ${x.text}`, "err"); showBtn(bad._k); focusField(x.f); return; }
  const draft = JSON.parse(JSON.stringify(root));
  const rememberIds = (sent, saved) => saved.forEach((b, i) => {
    const key = sent[i]._k;
    savedIds.set(key, b.id);
    if (b.buttons) rememberIds(sent[i].buttons, b.buttons);
  });
  hist.g = "";
  buttonsSaving = true;
  buttonsSaveFailed = "";
  updateDirty();
  try {
    const r = await api("PUT", "/api/admin/buttons", clean(draft));
    rememberIds(draft, r.buttons);
    walkAll().forEach((b) => { if (savedIds.has(b._k)) { b.id = savedIds.get(b._k); b._auto = false; } });
    savedSnapshot = JSON.stringify(clean(r.buttons)); cfg.buttons = r.buttons;
    /* only the ID line changes: rebuilding the inspector would lose the caret after Ctrl+S */
    const s = cur(); if (s && $("i-id")) $("i-id").textContent = s.id || "set when saved";
    renderPreview();
    toast(isDirty() ? "Saved. Newer edits still need saving." : "Buttons saved.", "ok");
  } catch (e) {
    buttonsSaveFailed = e.message || "Request failed";
    toast("Couldn't save buttons: " + e.message, "err");
  } finally {
    buttonsSaving = false;
    updateDirty();
    if (buttonsSaveFailed && !buttonsOffline && tab === "buttons" && document.activeElement === document.body) {
      $("b-save").focus({ preventScroll: true });
    }
  }
}
$("b-save").onclick = saveButtons;
$("b-discard").onclick = (e) => armed(e.currentTarget, "Discard?", () => { setButtons(JSON.parse(savedSnapshot), false, true); toast("Changes discarded. Ctrl+Z brings them back."); });
$("b-export").onclick = () => {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([JSON.stringify(clean(root), null, 2)], { type: "application/json" }));
  a.download = "buttons.json"; a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 1000);
};
$("b-import").onclick = () => $("b-file").click();
$("b-file").onchange = async (e) => {
  const f = e.target.files[0]; e.target.value = ""; if (!f || buttonsOffline) return;
  try {
    const list = JSON.parse(await f.text());
    if (buttonsOffline) return;
    const bad = (l) => !Array.isArray(l) || l.some((b) => !b || typeof b !== "object" || typeof b.action !== "string" || !b.action || (b.action === "folder" && b.buttons != null && bad(b.buttons)));
    if (bad(list)) throw new Error("Not a buttons list");
    const str = (v) => (typeof v === "string" || typeof v === "number" ? String(v) : "");
    const obj = (v) => (v && typeof v === "object" && !Array.isArray(v) ? v : undefined);
    const act = (v, allowed) => {
      if (!obj(v) || !allowed.includes(v.action)) throw new Error("Unknown or missing action");
      const args = obj(v.args) || {};
      if (v.action === "steps") {
        if (!Array.isArray(args.steps)) throw new Error("Several steps needs a list of steps");
        args.steps = args.steps.map((s) => act(s, [...PC_KINDS(), ...Object.keys(STEP_EXTRA), "command"]));
      }
      for (const k of ["name", "path", "url", "query", "keys", "text"]) {
        if (args[k] != null) args[k] = str(args[k]);
      }
      return { action: v.action, args };
    };
    const alternateKinds = [...PC_KINDS(), "steps"];
    /* the known fields only, folders too; the hub checks actions again when saving */
    const one = (b) => ({ id: str(b.id), label: str(b.label).slice(0, 24), icon: Object.keys(ICONS).includes(b.icon) ? b.icon : "dot",
      ...act(b, cfg.actions), say: Array.isArray(b.say) ? b.say.map(str).join(", ") : str(b.say),
      ...(Object.keys(COLORS).includes(b.color) ? { color: b.color } : {}), ...(b.action === "folder" ? { buttons: (b.buttons || []).map(one) } : {}),
      ...(b.hold && b.action !== "folder" ? { hold: act(b.hold, alternateKinds) } : {}),
      ...(b.action !== "folder" && (b.state === "toggle" || Object.keys(LIVE_STATES).includes(b.state)) ? { state: b.state,
        on: obj(b.on) ? { label: str(b.on.label).slice(0, 24), icon: Object.keys(ICONS).includes(b.on.icon) ? b.on.icon : undefined, color: Object.keys(COLORS).includes(b.on.color) ? b.on.color : undefined } : {},
        ...(b.on_action ? { on_action: act(b.on_action, alternateKinds) } : {}) } : {}) });
    const imported = list.map(one);
    path = [];
    setButtons(imported, false, true);
    toast(`Imported ${list.length} buttons. Review, then Save (Ctrl+Z undoes the import).`, "ok");
  } catch (err) { toast("Import failed: " + err.message, "err"); }
};
/* index of the tile above (dir -1) or below (+1) button k: rows can have different lengths (3/3/2…), so go by
   where the tiles are drawn. Past the top/bottom row it goes to the previous/next page. */
function rowNeighbor(k, dir) {
  const tiles = $$("#pgrid .ptile[data-k]"), me = tiles.find((t) => +t.dataset.k === k);
  if (!me) return -1;
  const r = me.getBoundingClientRect(), cx = r.left + r.width / 2;
  let best = null, bd = Infinity;
  tiles.forEach((t) => {
    const q = t.getBoundingClientRect();
    if (dir > 0 ? q.top < r.bottom - 2 : q.bottom > r.top + 2) return;
    const d = Math.abs(q.top - r.top) * 1000 + Math.abs(q.left + q.width / 2 - cx);
    if (d < bd) { bd = d; best = t; }
  });
  if (best) return idxOf(+best.dataset.k);
  const p = pageOf(idxOf(k)) + dir;
  return p < 0 || p >= pageCount() ? -1 : dir > 0 ? p * PHONE_CAP - off() : Math.min(buttons.length - 1, p * PHONE_CAP + PHONE_CAP - 1 - off());
}
function focusTile() {
  const grid = $("pgrid");
  const t = grid.querySelector(".ptile.sel") || grid.querySelector(".ptile.add, .ptile.back");
  t?.focus();
}
document.addEventListener("keydown", (e) => {
  if (tab !== "buttons" || recording || dragK != null || !savedSnapshot) return;
  const mod = e.ctrlKey || e.metaKey, key = e.key.toLowerCase();
  if (mod && key === "s") { e.preventDefault(); saveButtons(); return; }
  const ae = document.activeElement || document.body;
  const typing = /^(INPUT|TEXTAREA|SELECT)$/.test(ae.tagName) || ae.isContentEditable;
  if (typing) { if (e.key === "Escape") ae.blur(); return; }
  const b = cur(), onTile = ae.classList.contains("ptile");
  /* a focused button/link keeps Enter, Space and Delete for itself */
  const free = onTile || ae === document.body || !/^(BUTTON|A|SUMMARY)$/.test(ae.tagName);
  if (mod) {
    if (e.altKey) return;   /* AltGr */
    if (key === "z" && !e.shiftKey) undo();
    else if (key === "y" || key === "z") redo();
    else if (key === "d" && b && !buttonsOffline) { if (!e.repeat) dupButton(b); }
    else return;
    e.preventDefault(); return;
  }
  if (e.key === "Escape" && path.length && free) { e.preventDefault(); backFolder(); return; }
  if ((e.key === "Enter" || (e.key === " " && onTile)) && free) {
    e.preventDefault();
    if (onTile && ae.dataset.back) backFolder();
    else if (onTile && ae.dataset.add) addButton();
    else if (onTile && e.key === " " && b?.action === "folder") openFolder(b._k);
    else if (b && !buttonsOffline) selectBtn(b._k, true);
    return;
  }
  if (!free || (onTile && (ae.dataset.back || ae.dataset.add))) return;
  if ((e.key === "Delete" || e.key === "Backspace") && b && free) { e.preventDefault(); if (!e.repeat) delButton(b); return; }
  if (!b && /^(Arrow|Home|End)/.test(e.key) && buttons.length) { e.preventDefault(); selectBtn(buttons[0]._k); focusTile(); return; }
  if (!b) return;
  const i = idxOf(b._k), last = buttons.length - 1;
  const j = { ArrowLeft: i - 1, ArrowRight: i + 1, Home: 0, End: last,
    PageUp: i - PHONE_CAP, PageDown: Math.min(last, i + PHONE_CAP) }[e.key] ?? (/^Arrow(Up|Down)$/.test(e.key) ? rowNeighbor(b._k, e.key === "ArrowUp" ? -1 : 1) : null);
  if (j == null) return;
  e.preventDefault();
  if (j < 0 || j > last || j === i) return;
  if (e.altKey) { if (!buttonsOffline) moveTo(b._k, j); }
  else selectBtn(buttons[j]._k);
  focusTile();
});
new ResizeObserver(() => { if (tab === "buttons" && cfg) fitPreview(); }).observe($("pv-scroll"));
document.addEventListener("mousemove", (e) => { if (dragK != null && !e.buttons) { clearPreviewDrag(); renderPreview(); } });
window.addEventListener("beforeunload", (e) => {
  if (savedSnapshot && (isDirty() || buttonsSaving || $("i-say-in")?.value.trim())) { e.preventDefault(); e.returnValue = ""; }
});
