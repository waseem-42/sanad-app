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
