"use strict";
/* Sanad admin page, the last part (classic scripts loaded in order by admin.html; they share one
   global scope, so later files may use what earlier ones declare). */
/* ================================================================ start */
(async function init() {
  renderPills();
  /* show the requested tab right away; /api/admin/status can take seconds, and data fills in when it arrives */
  const route = adminRoute(location.hash.slice(1));
  markTab(route.tab, route.group);
  if (location.hash.slice(1) !== route.hash) history.replaceState(null, "", "#" + route.hash);   /* old #chat-* links */
  try {
    cfg = await api("GET", "/api/admin/config");
  } catch (e) {
    /* the hub is off or starting: the connection bar says so and counts down; "Try now" calls init again */
    retryInit = init;
    wsRetry();
    return;
  }
  retryInit = null;
  if (!cfg.settings.phone) cfg.settings.phone = { brightness: 40 };
  const dl = document.createElement("datalist"); dl.id = "apps";
  dl.innerHTML = cfg.apps.map((a) => `<option value="${esc(a)}">`).join(""); document.body.appendChild(dl);
  await refreshStatus();
  setButtons(cfg.buttons, true);
  fillVoice(); fillSaver(); fillCam(); fillApps();
  connectWs();
  /* a new install: Setup opens by itself until its needed steps are done (21-setup.js) */
  const first = !location.hash.slice(1) && await setupWanted();
  show(first ? "setup" : (location.hash.slice(1) || "overview"));
  updateBar();
})();
