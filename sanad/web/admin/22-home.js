"use strict";
/* Sanad admin page: Home's gadgets (2026-12-06, user: "recreate the home panel ... with icons ... simple ... put
   gadgets ... for the PC panel"). 02-overview.js still fills Phone, Upcoming, AI sessions and Health by their old
   ids; this file adds what's new:
   - the icons (svg[data-ic] → icons.js's SANAD_ICONS)
   - the Clock gadget (greeting, time, date; the next prayer comes from 02-overview.js's renderSchedule)
   - the Ask bar: Ask (Jarvis does it), Say (out loud), Show (on the phone); Jarvis's answer on the line under it
   2026-12-07 (user: "so many stuff in my panel ... keep the stuff that matter"): the Jarvis, This PC and Activity
   gadgets and the "Gadgets" hide/show picker were removed.
   Loaded before 14-init.js. */

/* ---------------------------------------------------------------- icons */
function homeIcons(root) {
  const icons = window.SANAD_ICONS || {};
  (root || document).querySelectorAll("svg[data-ic]").forEach((svg) => {
    if (!svg.firstChild && icons[svg.dataset.ic]) svg.innerHTML = icons[svg.dataset.ic];
    svg.setAttribute("aria-hidden", "true");
  });
}
homeIcons($("tab-overview"));
["tab-phone", "tab-saver", "tab-prayer"].forEach((id) => homeIcons($(id)));   /* the Phone page's icons (2026-12-07) */

/* ---------------------------------------------------------------- clock */
function homeClock() {
  const now = new Date(), h = now.getHours();
  const greet = h < 5 ? "Good night" : h < 12 ? "Good morning" : h < 17 ? "Good afternoon" : h < 22 ? "Good evening" : "Good night";
  const parts = now.toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" }).split(" ");
  const clock = `${parts[0]}<small>${parts[1] || ""}</small>`;
  const el = $("hm-clock");
  if (el._t !== clock) { el._t = clock; el.innerHTML = clock; }
  $("hm-greet").textContent = greet;
  $("hm-date").textContent = now.toLocaleDateString("en-GB", { weekday: "long", day: "numeric", month: "long" });
}
homeClock();
setInterval(() => { if (tab === "overview" && !document.hidden) homeClock(); }, 1000);

/* ---------------------------------------------------------------- Ask bar: Ask · Say · Show */
const HOME_MODES = {
  ask: { hint: "Ask Jarvis anything: open Chrome, timer 5 minutes…", send: (t) => ask(t) },
  say: { hint: "Something for Jarvis to say out loud…", send: (t) => run(api("POST", "/api/admin/say", { text: t }), false) },
  show: { hint: "A short message for the phone screen…", send: (t) => run(api("POST", "/api/admin/toast", { text: t }), "Shown on the phone") },
};
let homeMode = "ask", homeLast = "";
function homeSetMode(mode) {
  homeMode = HOME_MODES[mode] ? mode : "ask";
  $$("#tab-overview .hm-mode").forEach((b) => {
    const on = b.dataset.mode === homeMode;
    b.classList.toggle("on", on);
    b.setAttribute("aria-checked", String(on));
  });
  const input = $("o-ask");
  input.placeholder = HOME_MODES[homeMode].hint;
  input.maxLength = homeMode === "show" ? 200 : homeMode === "say" ? 300 : 1000;
}
function homeSend() {
  const input = $("o-ask"), text = input.value.trim();
  if (!text) { input.focus(); return; }
  if (!wsOk) {            /* hub offline: keep what was typed so nothing is lost; it can be sent when the link is back */
    toast("The hub is offline. Your text is kept: send it when the connection is back.", "err");
    return;
  }
  homeLast = text;
  const mode = homeMode, sent = HOME_MODES[mode].send(text);
  input.value = "";
  /* a failed send (run() already said why) gives the text back, unless something new was typed meanwhile */
  if (sent && typeof sent.then === "function") sent.then((r) => {
    if (r === undefined) { if (!input.value) input.value = text; }
    else if (mode === "ask") toast("Sent to Jarvis. His answer shows under the Ask bar.", "ok");
  });
}
/* the wiring was lost in fa096cc (2026-12-06), so Send, Enter and the Ask / Say / Show buttons did nothing; back 2026-12-07 */
$$("#tab-overview .hm-mode").forEach((b) => b.onclick = () => { homeSetMode(b.dataset.mode); $("o-ask").focus(); });
$("o-ask-go").onclick = homeSend;
$("o-ask").onkeydown = (e) => {
  if (e.key === "Enter") homeSend();
  else if (e.key === "ArrowUp" && !e.target.value && homeLast) { e.preventDefault(); e.target.value = homeLast; }
};
homeSetMode("ask");
/* Jarvis's latest answer shows on the line under the Ask bar (the Activity feed was removed 2026-12-07);
   called by 02-overview.js's addFeed for every new history item */
function homeReply(it) {
  if (!it || it.type !== "reply" || !it.text) return;
  const hint = $("hm-hint"), state = $("tab-overview").dataset.homeState;
  if (!hint || state === "offline" || state === "error") return;
  const text = String(it.text);
  hint.textContent = "Jarvis: " + (text.length > 220 ? text.slice(0, 219) + "…" : text);
  hint.title = text;
}

/* ---------------------------------------------------------------- Phone page: the panel preview (2026-12-07)
   (user: "in On the phone panel make it like that Preview"): a small copy of the phone panel; each extra is a <label>
   for its real switch (kept in .sr-only, or Prayer's own), so a click toggles and saves it the way the switch did.
   gadget.css draws hidden parts dashed with main:has(#id:not(:checked)). This fills the clock, the next prayer, the
   first 9 of your buttons. The On / Off buttons under it (.pp-t) are labels for the same switches. */
function phonePanelPreview() {
  const grid = $("pp-grid");
  if (!grid) return;
  $("pp-clock").textContent = new Date().toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" });
  const np = status && status.next_prayer;
  if (np) $("pp-prayer").textContent = np.name + " " + remWhen(np.at, false);
  const list = ((cfg && cfg.buttons) || []).slice(0, 9);
  const html = list.length ? list.map((b) => `<div class="pp-tile">${svg(b.icon, "")}<span dir="auto">${esc(b.label || "")}</span></div>`).join("")
    : Array.from({ length: 9 }, () => `<div class="pp-tile"></div>`).join("");
  if (grid._h !== html) { grid._h = html; grid.innerHTML = html; }
}
setInterval(() => { if (tab === "phone" && !document.hidden) phonePanelPreview(); }, 15000);

/* the "On the phone panel" card's tabs: Panel · Screensaver · Prayer (2026-12-07; remembered in this browser) */
const PH_PANES = ["panel", "saver", "prayer"];
function phPane(pane) {
  const card = $("ph-panelcard");
  if (!card) return;
  pane = PH_PANES.includes(pane) ? pane : "panel";
  card.dataset.pane = pane;
  $$("#pp-tabs [data-pane]").forEach((b) => {
    const on = b.dataset.pane === pane;
    b.classList.toggle("on", on);
    b.setAttribute("aria-selected", String(on));
  });
  try { localStorage.setItem("sanad.phpane", pane); } catch (e) { /* private window: fine */ }
  if (typeof svVisibilityChanged === "function") svVisibilityChanged();   /* the screensaver preview plays only while shown */
}
$("pp-tabs").onclick = (e) => { const b = e.target.closest("[data-pane]"); if (b) phPane(b.dataset.pane); };
phPane((() => { try { return localStorage.getItem("sanad.phpane"); } catch (e) { return ""; } })());
