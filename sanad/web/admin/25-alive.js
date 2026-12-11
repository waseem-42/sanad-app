"use strict";
/* Sanad admin page: the life layer (2026-12-10, user: "make it more life", "port it"; mockup docs/mockups/admin-home.html).
   Looks only: nothing here talks to the hub or acts on the PC. Styles in alive.css.
   - the Clouds' eyes follow the mouse (sidebar, top bar chip, Home's Jarvis card) while it moves, then go back to idling
   - a light under the mouse on the cards of Home, Brain and Jarvis → Settings; a ripple where you press a tile or button
   - Home → Health: a live CPU line from the hub's "pc" messages (homeCpu, called by 01-core.js)
   - Jarvis → Settings: each section title gets its icon (copied from the left list); the hero's numbers bump on change
   Loaded after 22-home.js, before 14-init.js. */

const ALIVE_CALM = !!(window.matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches);

/* ---------------------------------------------------------------- eyes */
let aliveEyesT = 0, aliveEyesF = 0;
const ALIVE_EYES = ["brand-cloud", "mchip-cloud", "hm-cloud", "v-live-cloud"];   /* v-live-cloud: Jarvis → Settings hero (04-voice.js) */
document.addEventListener("mousemove", (e) => {
  if (ALIVE_CALM || aliveEyesF) return;
  aliveEyesF = requestAnimationFrame(() => {
    aliveEyesF = 0;
    for (const id of ALIVE_EYES) {
      const c = $(id);
      if (!c || !c.getClientRects().length) continue;
      const r = c.getBoundingClientRect(), dx = e.clientX - (r.left + r.width / 2), dy = e.clientY - (r.top + r.height / 2);
      const d = Math.hypot(dx, dy) || 1, k = Math.min(1, d / 300) * 1.8;
      c.style.setProperty("--lx", (dx / d * k).toFixed(2) + "px");
      c.style.setProperty("--ly", (dy / d * k).toFixed(2) + "px");
      c.classList.add("follow");
    }
    clearTimeout(aliveEyesT);
    aliveEyesT = setTimeout(() => ALIVE_EYES.forEach((id) => { const c = $(id); if (c) c.classList.remove("follow"); }), 2500);
  });
}, { passive: true });

/* ---------------------------------------------------------------- card light + ripples (Home, Brain, Jarvis → Settings) */
/* page → what gets a ripple when pressed ("" = card light only). One line per page. */
const ALIVE_RIPPLE = {
  "tab-overview": ".tile, .ib",
  "tab-brain": "",
  "tab-jsettings": ".jv-side button, .am-vcard, .am-mcard",
  "tab-phone": ".ph-ib", "tab-cam": ".cam-acts .b", "tab-saver": "", "tab-prayer": "", /* look: Phone */
  "tab-system": ".b", "tab-network": ".b", "tab-remote": ".b", "tab-logs": "",       /* look: PC */
  "tab-share": ".sh-drop, .b.primary",                                                         /* look: Files */
  "tab-setup": ".setup-next, .b.primary",                                                         /* look: Setup */
  "tab-buttons": "#pv-screen .ptile:not(.blank)",                                                       /* look: Buttons */
};
for (const [id, press] of Object.entries(ALIVE_RIPPLE)) {
  const page = $(id);
  if (!page) continue;
  page.addEventListener("mousemove", (e) => {
    const card = e.target.closest(".card, .workspace-card");
    if (!card) return;
    const r = card.getBoundingClientRect();
    card.style.setProperty("--mx", (e.clientX - r.left).toFixed(0) + "px");
    card.style.setProperty("--my", (e.clientY - r.top).toFixed(0) + "px");
  }, { passive: true });
  if (press) page.addEventListener("pointerdown", (e) => {
    const b = e.target.closest(press);
    if (!b || ALIVE_CALM || b.disabled) return;
    const r = b.getBoundingClientRect(), s = document.createElement("span");
    s.className = "al-rip";
    s.style.left = (e.clientX - r.left) + "px";
    s.style.top = (e.clientY - r.top) + "px";
    b.append(s);
    setTimeout(() => s.remove(), 650);
  });
}

/* ---------------------------------------------------------------- Jarvis → Settings: icon tiles + numbers that bump */
(function aliveJarvis() {
  document.querySelectorAll("#jv-set .jv-pane[data-pane]").forEach((pane) => {
    const icon = document.querySelector('#jv-pane button[data-v="' + pane.dataset.pane + '"] svg'), head = pane.querySelector(".jv-ptitle");
    if (!icon || !head || head.querySelector(".jv-picon")) return;
    const tile = document.createElement("span");
    tile.className = "jv-picon";
    tile.setAttribute("aria-hidden", "true");
    tile.append(icon.cloneNode(true));
    head.prepend(tile);
  });
  const stats = $("am-stats"), was = {};
  if (!stats || !window.MutationObserver) return;
  new MutationObserver(() => {
    stats.querySelectorAll("div").forEach((row) => {
      const dt = row.querySelector("dt"), dd = row.querySelector("dd");
      if (!dt || !dd) return;
      const k = dt.textContent, v = dd.textContent;
      if (k in was && was[k] !== v && !ALIVE_CALM) dd.classList.add("bump");
      was[k] = v;
    });
  }).observe(stats, { childList: true });
})();

/* ---------------------------------------------------------------- live CPU line (Home → Health) */
const aliveCpu = [];
function homeCpu(v) {
  v = Number(v);
  if (!Number.isFinite(v)) return;
  aliveCpu.push(Math.max(0, Math.min(100, v)));
  if (aliveCpu.length > 40) aliveCpu.shift();
  const box = $("hm-cpu");
  if (!box) return;
  box.hidden = false;
  const n = $("hm-cpu-n"), text = Math.round(v) + " %";
  if (n.textContent !== text) { n.textContent = text; n.classList.remove("bump"); void n.offsetWidth; n.classList.add("bump"); }
  if (tab !== "overview" || document.hidden) return;
  const top = Math.max(25, ...aliveCpu), len = aliveCpu.length;
  if (len < 2) return;
  let d = "";
  aliveCpu.forEach((c, i) => { d += (i ? "L" : "M") + (i * 120 / (len - 1)).toFixed(1) + " " + (27 - c / top * 25).toFixed(1); });
  box.querySelector(".l").setAttribute("d", d);
  box.querySelector(".a").setAttribute("d", d + "L120 28L0 28Z");
}

/* ===== look: Phone ===== */
/* the battery number bumps when the real level changes (02-overview.js rewrites #ph-batt) */
{
  const bv = $("ph-batt");
  if (bv) {
    let last = "";
    new MutationObserver(() => {
      const t = bv.textContent;
      if (t === last) return;
      const first = !last; last = t;
      if (first || ALIVE_CALM || t === "—") return;
      bv.classList.remove("bump"); void bv.offsetWidth; bv.classList.add("bump");
    }).observe(bv, { childList: true, characterData: true, subtree: true });
  }
}
/* ===== end look: Phone ===== */

/* ===== look: PC ===== */
/* System: a number that changed since the last read bumps (the cards are redrawn each read, so compare by position).
   Logs: when a newer last line shows up after the first load, it lights up for a moment. Real data only. */
(function alivePc() {
  const metrics = $("system-metrics"), was = [];
  if (metrics && window.MutationObserver) new MutationObserver(() => {
    metrics.querySelectorAll(".system-metric strong").forEach((n, i) => {
      const v = n.textContent;
      if (i in was && was[i] !== v && !ALIVE_CALM) n.classList.add("bump");
      was[i] = v;
    });
  }).observe(metrics, { childList: true });
  const logs = $("logs");
  let lastLine = null;
  if (logs && window.MutationObserver) new MutationObserver(() => {
    const rows = logs.querySelectorAll(".ll"), last = rows[rows.length - 1];
    if (!last) return;
    const key = last.textContent;
    if (lastLine !== null && key !== lastLine && !ALIVE_CALM) last.classList.add("fresh");
    lastLine = key;
  }).observe(logs, { childList: true });
})();
/* ===== end look: PC ===== */

/* ===== look: Files ===== */
/* ===== end look: Files ===== */

/* ===== look: Setup ===== */
/* ===== end look: Setup ===== */

/* ===== look: Buttons ===== */
/* ===== end look: Buttons ===== */
