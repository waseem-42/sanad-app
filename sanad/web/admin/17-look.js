"use strict";
/* Sanad admin page: the look. Visual only, no page script depends on it.
   1. Gadget headers (2026-12-06, user: "do it for the rest of the panels", after Home became gadgets): every card's
      title (its first <h2>) gets an orange icon tile picked from the title words (LOOK_ICONS), like Home's gadgets.
      The title text goes in <span class="tabt">; anything after it (.right, buttons, inputs) stays where it was.
      (It was Mila's raised corner tab from 2026-12-04 to 2026-12-06; .gcard replaces .tabbed.)
   2. The page title and the section tabs (AI models, Talk, Screensaver, …) get their icons too.
   3. the top bar's Jarvis chip says what Jarvis is doing (called from renderPills in 01-core.js).
   Colours stay Sanad's own (Sanad Blue, the user's choice). Loaded before 14-init.js. */
const LOOK_SVG = (paths) => `<svg class="i" viewBox="0 0 24 24" aria-hidden="true">${paths}</svg>`;
const LOOK_EXTRA = {        /* shapes icons.js doesn't have */
  battery: '<rect x="3" y="7" width="16" height="10" rx="2"/><path d="M21 11v2M6 10v4M9 10v4"/>',
  drive: '<rect x="3" y="13" width="18" height="7" rx="2"/><path d="M5 13l2.5-8h9L19 13M7 16.5h.01"/>',
  check: '<circle cx="12" cy="12" r="9"/><path d="M8 12.5l2.7 2.7L16 9.8"/>',
  clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  pin: '<path d="M12 21s-7-6.2-7-11.5a7 7 0 0 1 14 0C19 14.8 12 21 12 21z"/><circle cx="12" cy="9.5" r="2.5"/>',
  list: '<path d="M8 6h13M8 12h13M8 18h13M3.5 6h.01M3.5 12h.01M3.5 18h.01"/>',
};
const lookPaths = (name) => LOOK_EXTRA[name] || (window.SANAD_ICONS || {})[name] || (window.SANAD_ICONS || {}).dot || "";
/* first match wins: [words in the card title, icon] */
const LOOK_ICONS = [
  [/waiting for your ok|claude code prompts|permission/, "shield"], [/battery/, "battery"], [/how well/, "heart"],
  [/top processes|^system$|performance/, "gauge"], [/drives|storage/, "drive"], [/github/, "code"],
  [/remote control/, "globe"], [/password|router login/, "lock"], [/ai agents/, "spark"], [/mcp/, "link"],
  [/ai skills|claude code skills|^skill/, "book"], [/jarvis tools|tools/, "terminal"], [/categor/, "pads"],
  [/^brain|^memory|learning/, "brain"], [/set up|setup/, "check"], [/phone layout|keyboard shortcut/, "pads"],
  [/conversation/, "chat"], [/listening|microphone/, "mic"], [/voice output|adhan/, "volup"],
  [/answers on the phone|on the phone panel|sanad pocket/, "phone"], [/typing/, "keyboard"],
  [/try a phrase/, "play"], [/apps on this pc/, "monitor"], [/nickname/, "user"], [/misheard|editor/, "pencil"],
  [/extra words/, "plus"], [/whisper/, "wave"], [/my commands/, "terminal"], [/^today/, "calendar"],
  [/alerts/, "bell"], [/location/, "pin"], [/when to show|follow the pc/, "clock"], [/^preview|phone screen/, "eye"],
  [/media|picture/, "image"], [/webcam/, "video"], [/camera/, "camera"], [/how to/, "book"], [/^screen/, "sun"],
  [/night/, "moon"], [/wi-?fi|devices/, "wifi"], [/blocked/, "shield"], [/ports/, "link"], [/shared folders/, "users"],
  [/trash/, "trash"], [/drop files|^files/, "folder"], [/outside|links/, "globe"], [/upcoming|reminder|timer/, "bell"],
  [/health/, "heart"], [/activity|log/, "list"], [/quick/, "bolt"],
  [/plug in|desk phone/, "phone"], [/open the panel/, "pads"], [/try a button/, "bolt"], [/voice|speak/, "volup"],
];
/* a card whose title matches nothing gets its page's icon (LOOK_TAB_ICON), else its section's */
const LOOK_GROUP_ICON = { home: "home", buttons: "pads", jarvis: "mic", brain: "brain", phone: "phone", files: "folder", pc: "monitor" };
const LOOK_TAB_ICON = { overview: "home", setup: "check", buttons: "pads", models: "spark", voice: "chat", jsettings: "settings", apps: "monitor", cmds: "terminal",
  skills: "spark", brain: "brain", phone: "phone", saver: "image", prayer: "moon", cam: "video", share: "folder",
  system: "gauge", network: "wifi", remote: "globe", logs: "list" };
function lookIconFor(title, card) {
  const t = title.trim().toLowerCase();
  for (const [re, name] of LOOK_ICONS) if (re.test(t)) return name;
  const sec = card && card.closest("section.tab"), page = sec ? sec.id.slice(4) : "";
  const a = page && document.querySelector(`#subnav a[data-tab="${page}"]`);
  return LOOK_TAB_ICON[page] || (a && LOOK_GROUP_ICON[a.dataset.group]) || "dot";
}
const LOOK_KEEP = (n) => n.nodeType === 1 && (n.classList.contains("right") || n.classList.contains("cnt") || /^(BUTTON|INPUT|SELECT|LABEL|A)$/.test(n.tagName));
function lookTab(h2) {
  if (!h2 || h2.querySelector(":scope > .tabt")) return;
  const lead = [];
  for (let n = h2.firstChild; n && !LOOK_KEEP(n); n = n.nextSibling) lead.push(n);
  if (!lead.some((n) => n.textContent.trim())) return;
  const span = document.createElement("span");
  span.className = "tabt";
  h2.insertBefore(span, h2.firstChild);
  lead.forEach((n) => span.appendChild(n));
  const card = h2.closest(".card, .workspace-card");
  const tile = document.createElement("span");
  tile.className = "gi";
  tile.setAttribute("aria-hidden", "true");
  const own = span.querySelector(":scope > svg.i");       /* a title that brought its own icon keeps it, in the tile */
  if (own) tile.appendChild(own);
  else tile.innerHTML = LOOK_SVG(lookPaths(lookIconFor(span.textContent, card)));
  h2.insertBefore(tile, span);
  if (card) card.classList.add("gcard");
}
/* the page title's icon tile and the section tabs' icons (static markup: once) */
function lookNav() {
  const ttl = document.querySelector(".ttl");
  if (ttl && !ttl.querySelector(".ttl-ic")) {
    const tile = document.createElement("span");
    tile.className = "ttl-ic";
    tile.setAttribute("aria-hidden", "true");
    ttl.insertBefore(tile, ttl.firstChild);
  }
  $$("#subnav a[data-tab]").forEach((a) => {
    if (!a.querySelector("svg") && LOOK_TAB_ICON[a.dataset.tab]) a.insertAdjacentHTML("afterbegin", LOOK_SVG(lookPaths(LOOK_TAB_ICON[a.dataset.tab])));
  });
  lookTitle();
}
function lookTitle() {
  const tile = document.querySelector(".ttl-ic"), on = document.querySelector("#nav a[data-tab].on, #nav a[aria-current]");
  const group = on ? on.dataset.group : (Object.entries(GROUP_TITLE).find(([, v]) => v === $("title").textContent) || ["home"])[0];
  const html = LOOK_SVG(lookPaths(LOOK_GROUP_ICON[group] || "home"));
  if (tile && tile._g !== group) { tile._g = group; tile.innerHTML = html; }
}
const LOOK_SEL = ".card > h2:first-child, .workspace-card:not(.system-metric) > h2:first-child, .workspace-card > .workspace-toolbar:first-child > h2, "
  + ".card > .dv-head:first-child > h2, .card > .bheading:first-child > h2, .card > h3:first-child";   /* Files, Buttons, Pocket card */
function lookAll(root) {
  (root || document).querySelectorAll(LOOK_SEL).forEach(lookTab);
}
const LOOK_STATE = { idle: "Ready", recording: "Listening…", dictating: "Typing what you say", call: "Live call with Gemini", thinking: "Thinking…",
  loading: "Waking up…", off: "Off", offline: "Hub offline", connecting: "Connecting…" };
function lookState(st, night) {
  const c = $("mchip");
  if (!c) return;
  const cls = st === "offline" ? "bad" : st === "off" ? "" : st === "loading" || st === "connecting" ? "warn" : st === "idle" ? "ok" : "busy";
  c.className = "mchip " + cls;
  $("mstate").textContent = (LOOK_STATE[st] || st) + (night && st !== "offline" && st !== "connecting" ? " · night" : "");
}
(function lookWire() {
  lookAll();
  lookNav();
  new MutationObserver(lookTitle).observe($("title"), { childList: true, characterData: true, subtree: true });
  /* cards that pages build later (the System, Skills and Brain cards, editors…) */
  new MutationObserver((ms) => ms.forEach((m) => {
    /* a script rewrote a title's text (e.g. the Prayer cards): wrap it again */
    if (m.target.nodeType === 1 && m.target.matches(LOOK_SEL)) lookTab(m.target);
    m.addedNodes.forEach((n) => {
      if (n.nodeType !== 1) return;
      if (n.matches(LOOK_SEL)) lookTab(n); else lookAll(n);
    });
  })).observe(document.querySelector("main"), { childList: true, subtree: true });
})();

/* ================================================================ the sky (2026-12-05)
   The identity board's "Cloud pattern" behind the whole app: faint Sky clouds with eyes, a Sanad Blue one popping
   up here and there (happy eyes). Laid out once per screen size from a fixed seed, then copied one screen to the
   right so mila.css can slide the track left forever without a jump. */
function skyPattern() {
  const track = $("sky-track");
  if (!track) return;
  const w = window.innerWidth, h = window.innerHeight;
  let seed = 7;
  const rnd = () => { seed = (seed * 16807) % 2147483647; return (seed - 1) / 2147483646; };
  const cols = Math.max(4, Math.round(w / 170)), rows = Math.max(3, Math.round(h / 150));
  const cw = w / cols, rh = h / rows, one = [];
  for (let r = 0; r < rows; r++) for (let c = 0; c < cols; c++) {
    if (rnd() < 0.18) continue;                          /* gaps, like the board */
    const size = Math.round(24 + rnd() * rnd() * 52);
    const pop = rnd() < 0.11;
    one.push({ x: c * cw + rnd() * Math.max(0, cw - size), y: r * rh + rnd() * Math.max(0, rh - size), size, pop,
      op: pop ? 0.55 + rnd() * 0.2 : 0.12 + rnd() * 0.12, dur: 5 + rnd() * 5, delay: -rnd() * 10 });
  }
  const svg = (c, dx) => `<svg class="sky-c${c.pop ? " pop" : ""}" viewBox="0 0 64 64" width="${c.size}" height="${c.size}" style="left:${(c.x + dx).toFixed(0)}px;top:${c.y.toFixed(0)}px;opacity:${c.op.toFixed(2)};animation-duration:${c.dur.toFixed(1)}s;animation-delay:${c.delay.toFixed(1)}s">` +
    `<use class="bl" href="#sky-blob"/>` + (c.pop ? `<use class="hp" href="#sky-happy"/>` : `<use class="ey" href="#sky-eyes"/>`) + "</svg>";
  track.innerHTML = one.map((c) => svg(c, 0)).join("") + one.map((c) => svg(c, w)).join("");
}
skyPattern();
let skyResize = 0;
window.addEventListener("resize", () => { clearTimeout(skyResize); skyResize = setTimeout(skyPattern, 300); });
