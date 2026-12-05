"use strict";
/* Sanad admin page: the Mila look (2026-12-04, user: "improve the whole look from github.com/Faris372/Mila";
   colours stay Sanad Blue, user's choice). Two small jobs, both visual only:
   1. a card's title (its first <h2>) moves into a raised tab in the card's top-left corner. The title text goes in
      <span class="tabt">; anything after it (.right, buttons, inputs) stays where it was, so no page script breaks.
   2. the top bar's Jarvis chip says what Jarvis is doing (called from renderPills in 01-core.js).
   Loaded before 14-init.js. */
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
  if (card) card.classList.add("tabbed");
}
const LOOK_SEL = ".card > h2:first-child, .workspace-card:not(.system-metric) > h2:first-child, .workspace-card > .workspace-toolbar:first-child > h2";
function lookAll(root) {
  (root || document).querySelectorAll(LOOK_SEL).forEach(lookTab);
}
const LOOK_STATE = { idle: "Ready", recording: "Listening…", dictating: "Typing what you say", thinking: "Thinking…",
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
