/* Sanad (سند) phone UI. Must run on Chrome 64: no ?. / ??, no modules, no Object.fromEntries. */
(function () {
  "use strict";

  var SLEEP_AFTER_MS = 10 * 60 * 1000;
  var SHIFT_EVERY_MS = 60 * 1000;

  var ICONS = window.SANAD_ICONS || {};   /* icons.js: button icons */
  var UI_ICONS = window.SANAD_UI_ICONS || {};   /* icons.js: the panel's own controls (close, timer, muted mic) */

  var STATE_LABEL = { working: "Working", waiting: "Waiting for input", done: "Done", idle: "Idle" };
  var STATE_ORDER = { waiting: 0, working: 1, done: 2, idle: 3 };

  function $(id) { return document.getElementById(id); }
  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"]/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c];
    });
  }
  /* every icon on the panel comes from icons.js and draws the same way (.ico in style.css: 24×24, one stroke) */
  function svg(name) {
    return '<svg class="ico" viewBox="0 0 24 24" aria-hidden="true" focusable="false">' +
      (ICONS[name] || UI_ICONS[name] || ICONS.dot || "") + "</svg>";
  }
  /* XHR cancels stalled requests on Chrome 64, including a response whose body never finishes. */
  function requestJson(url, ms, method, body) {
    return new Promise(function (resolve, reject) {
      var req = new XMLHttpRequest();
      req.open(method || "GET", url, true);
      req.timeout = ms;
      req.responseType = "json";
      req.onload = function () {
        if (req.status >= 200 && req.status < 300 && req.response !== null) resolve(req.response);
        else reject(new Error((req.response && (req.response.text || req.response.error)) || "Request failed (HTTP " + req.status + ")"));
      };
      req.onerror = req.ontimeout = function () { reject(new Error(NO_PC)); };
      if (body) req.setRequestHeader("Content-Type", "application/json");
      req.send(body ? JSON.stringify(body) : null);
    });
  }
  function socket(path) { return new WebSocket((location.protocol === "https:" ? "wss://" : "ws://") + location.host + path); }
  /* retry delay: 1 s, 2 s, 4 s, 8 s, then 10 s at most, ±20 % so several sockets never retry in step */
  function backoff(n) {
    var base = Math.min(10000, 1000 * Math.pow(2, Math.max(0, n)));
    return Math.round(Math.min(10000, base * (0.8 + Math.random() * 0.4)));
  }
  /* PC clock: the phone has no network (no NTP), so its own clock drifts. /api/state carries the hub's time;
     every wall-clock use (clocks, prayer / timer countdowns, "ago") goes through pcNow(). Plain intervals keep Date.now(). */
  var clockSkew = 0;
  function pcNow() { return Date.now() + clockSkew; }
  function ago(ts) {
    var s = Math.max(0, Math.round(pcNow() / 1000 - ts));
    if (s < 60) return s + "s";
    if (s < 3600) return Math.round(s / 60) + "m";
    return Math.round(s / 3600) + "h";
  }

  /* ------------------------------------------------------------ sleep / wake */
  var lastActivity = Date.now();
  var saverCfg = { mode: "idle", idle_minutes: 5, every_minutes: 15, show_seconds: 60 };
  var gifs = [];
  var saverOn = false, saverUntil = 0, lastSaverAt = Date.now(), gifIndex = 0, driftTimer = null;

  function wake() {
    lastActivity = Date.now();
    $("sleep").className = "";
    hideSaver();
    reportIdle(false);
    setRest();
  }
  /* body.rest = an overlay covers the whole panel (screensaver, dim, night) or the tab is hidden (screen off):
     the sky and the Cloud stop moving (style.css), so the J6's GPU only draws what is seen */
  function setRest() {
    var rest = saverOn || $("sleep").className === "on" || nightOn || document.hidden;
    if (document.body.classList.contains("rest") !== rest) document.body.classList.toggle("rest", rest);
  }

  /* idle (screensaver / dimmed) -> the hub lowers the screen brightness a little; active -> back to normal */
  var reportedIdle = false;
  function reportIdle(idle, again) {
    if (idle === reportedIdle && !again) return;
    reportedIdle = idle;
    if (linkUp) post("/api/phone/idle", { idle: idle }).catch(function () {});
  }

  /* Screensaver: GIFs / images / videos.
     fit: "fill" = full screen (cropped), "fit" = full screen (whole picture), "drift" = small and moving.
     Videos play muted; with several items they play one after another. */
  function isVideo(name) { return /\.(mp4|webm)$/i.test(name); }
  function activeEl() { return $("saver-vid").style.display === "block" ? $("saver-vid") : $("saver-img"); }
  function drift() {
    var el = activeEl();
    if ((saverCfg.fit || "fill") !== "drift") { el.style.transform = ""; return; }
    var maxX = Math.max(0, window.innerWidth - el.offsetWidth);
    var maxY = Math.max(0, window.innerHeight - el.offsetHeight);
    el.style.transform = "translate(" + Math.round(Math.random() * maxX) + "px," + Math.round(Math.random() * maxY) + "px)";
  }
  var bounceFrame = 0;
  function startBounce() {
    cancelAnimationFrame(bounceFrame);
    var clock = $("sclock"), saver = $("saver"), last = 0;
    /* DVD-logo bounce (2026-12-05): a random start, a speed that fits any screen (~1/12 of its width a second) */
    var sp = Math.max(30, Math.min(90, saver.clientWidth / 12));
    var w = Math.max(0, saver.clientWidth - clock.offsetWidth), h = Math.max(0, saver.clientHeight - clock.offsetHeight);
    var x = Math.random() * w, y = Math.random() * h;
    var vx = (Math.random() < 0.5 ? -1 : 1) * sp, vy = (Math.random() < 0.5 ? -1 : 1) * sp * 0.75;
    function frame(now) {
      if (!saverOn || document.hidden || saverCfg.motion !== "bounce") return;
      var dt = last ? Math.min((now - last) / 1000, 0.1) : 0;
      last = now;
      x = Math.min(x, w) + vx * dt;
      y = Math.min(y, h) + vy * dt;
      var hitX = w && (x < 0 || x > w), hitY = h && (y < 0 || y > h);
      if (hitX) { x = x < 0 ? -x : 2 * w - x; vx = -vx; }
      if (hitY) { y = y < 0 ? -y : 2 * h - y; vy = -vy; }
      x = Math.max(0, Math.min(w, x)); y = Math.max(0, Math.min(h, y));
      clock.style.transform = "translate3d(" + x + "px," + y + "px,0)";
      if (w && h && ((hitX && Math.min(y, h - y) <= 4) || (hitY && Math.min(x, w - x) <= 4))) {
        var burst = $("saver-burst");
        burst.style.left = x < w / 2 ? "0" : "100%";
        burst.style.top = y < h / 2 ? "0" : "100%";
        burst.classList.remove("on"); void burst.offsetWidth; burst.classList.add("on");
        clearTimeout(burstTimer);
        burstTimer = setTimeout(function () { burst.classList.remove("on"); }, 1300);
      }
      bounceFrame = requestAnimationFrame(frame);
    }
    bounceFrame = requestAnimationFrame(frame);
  }
  var burstTimer = 0;

  function showMedia(name) {
    var img = $("saver-img"), vid = $("saver-vid"), url = "/gifs/" + encodeURIComponent(name);
    if (isVideo(name)) {
      img.style.display = "none"; img.removeAttribute("src");
      vid.style.display = "block";
      vid.loop = gifs.length === 1;
      vid.onloadeddata = drift;
      vid.src = url;
      var p = vid.play(); if (p && p.catch) p.catch(function () {});
    } else {
      vid.pause(); vid.removeAttribute("src"); vid.style.display = "none";
      img.style.display = "block";
      img.onload = drift;
      img.onerror = function () { img.removeAttribute("src"); };   /* a missing file: hide it, not a broken icon */
      img.src = url;
    }
  }
  function nextMedia() { if (gifs.length && saverOn && !document.hidden) showMedia(gifs[gifIndex++ % gifs.length]); }
  $("saver-vid").addEventListener("ended", function () { if (saverOn) nextMedia(); });

  /* optional clock over the screensaver (saverCfg.clock: off | small | big) */
  var DAYS = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];
  var MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
  function tickSaverClock() {
    if (!saverOn || document.hidden) return;
    $("sclock").style.color = /^#[0-9a-f]{6}$/i.test(saverCfg.clock_color || "") ? saverCfg.clock_color : "";
    var d = new Date(pcNow()), h = d.getHours(), m = d.getMinutes();
    $("sc-time").innerHTML = (h % 12 || 12) + ":" + (m < 10 ? "0" : "") + m + "<small>" + (h < 12 ? "AM" : "PM") + "</small>";
    /* day + date, then the next prayer on its own line under it */
    $("sc-sub").textContent = saverCfg.clock !== "off" && saverCfg.clock_date !== false ? DAYS[d.getDay()] + ", " + d.getDate() + " " + MONTHS[d.getMonth()] : "";
    var p = saverCfg.clock_prayer ? nextPrayer() : null;
    $("sc-pr").textContent = p ? p[0] + " " + p[3] + " · in " + prayerLeft(p) : "";
  }
  setInterval(tickSaverClock, 5000);

  function showSaver(seconds) {
    reportIdle(true);
    $("sleep").className = "";
    var size = saverCfg.clock === "big" ? "big" : saverCfg.clock === "small" ? "small" : "compact";
    $("saver").className = "saver on fit-" + (saverCfg.fit || "fill") + " clock clock-" + size + (gifs.length ? "" : " no-media");
    saverOn = true;
    if (gifs.length) nextMedia();
    setRest();
    tickSaverClock();
    $("sclock").style.transform = "";
    saverUntil = seconds ? Date.now() + seconds * 1000 : 0;
    lastSaverAt = Date.now();
    $("saver").classList.toggle("dvd", saverCfg.motion === "bounce");
    if (saverCfg.motion === "bounce") startBounce();
    clearInterval(driftTimer);
    driftTimer = setInterval(function () {
      if (document.hidden) return;
      /* move the clock a little so it never burns into the AMOLED */
      if (saverCfg.motion !== "bounce") $("sclock").style.transform = "translate(" + Math.round(Math.random() * 80 - 40) + "px," + Math.round(Math.random() * 60 - 30) + "px)";
      if (!gifs.length) return;
      drift();
      /* images rotate every ~minute; videos move on when they end */
      if (gifs.length > 1 && !isVideo(gifs[(gifIndex - 1 + gifs.length) % gifs.length]) && Math.random() < 0.3) nextMedia();
    }, 20000);
  }
  function hideSaver() {
    if (!saverOn) return;
    saverOn = false;
    cancelAnimationFrame(bounceFrame);
    $("saver-burst").classList.remove("on");
    setRest();
    clearInterval(driftTimer);
    $("saver").className = "saver";
    $("saver-img").removeAttribute("src");
    var vid = $("saver-vid"); vid.pause(); vid.removeAttribute("src"); try { vid.load(); } catch (e) {}
  }
  $("saver-wake").addEventListener("click", wake);
  $("dim-wake").addEventListener("click", wake);

  function checkIdle() {
    if (document.hidden) return;
    var now = Date.now(), idle = now - lastActivity;
    if (nightOn) return;                       /* the night overlay covers everything anyway */
    if (aiBusy() || camWanted || approvals.length || $("panel").className === "panel on" ||
        $("prayer").className === "prayer on" || $("big").className === "big on") { lastActivity = now; return; }
    if (saverOn) {
      if (saverUntil && now > saverUntil) { hideSaver(); lastSaverAt = now; reportIdle(false); }
      return;
    }
    if (saverCfg.mode === "idle" && idle > saverCfg.idle_minutes * 60000) showSaver(0);
    else if (saverCfg.mode === "interval" && now - lastSaverAt > saverCfg.every_minutes * 60000 && idle > 30000)
      showSaver(saverCfg.show_seconds);
    else if (saverCfg.mode === "off" && idle > SLEEP_AFTER_MS && $("sleep").className !== "on") {
      $("sleep").className = "on";
      setRest();
      tickDim();
      reportIdle(true);
    }
  }
  setInterval(checkIdle, 5000);
  /* the tap that wakes the screensaver or the dimmed screen must not also press the button under it: touchstart
     hides the overlay, so the click that follows would land on the panel. Swallow that one click (capture phase). */
  var swallowClickUntil = 0;
  function userWake(e) {
    if ($("offline").contains(e.target)) return;
    if (saverOn || $("sleep").className === "on") swallowClickUntil = Date.now() + 800;
    wake();
  }
  document.addEventListener("click", function (e) {
    if (Date.now() < swallowClickUntil) { swallowClickUntil = 0; e.stopPropagation(); e.preventDefault(); }
  }, true);
  document.addEventListener("touchstart", userWake, { passive: true });
  document.addEventListener("mousedown", userWake);

  /* burn-in: drift the whole layout a few pixels every minute */
  setInterval(function () {
    if (document.body.classList.contains("rest")) return;
    /* ±10/±8 CSS px (= ±20/±16 real px on the J6) stays inside #shift's 10-12 px padding; ±4 left the button
       edges on almost the same pixels all day (user saw light burn-in over most of the panel, 2026-11-22) */
    var x = Math.round(Math.random() * 20 - 10), y = Math.round(Math.random() * 16 - 8);
    $("shift").style.transform = "translate(" + x + "px," + y + "px)";
  }, SHIFT_EVERY_MS);

  /* fullscreen needs a user gesture: try on every tap while out of it, and re-arm on load / reconnect /
     visibilitychange (after quick hub restarts the page once stayed windowed until a tap). Never spams:
     one attempt per gesture, at most one per 400 ms. */
  var fullTried = 0;
  function isFull() { return !!(document.fullscreenElement || document.webkitFullscreenElement); }
  function goFull() {
    if (isFull()) return;
    var now = Date.now();
    if (now - fullTried < 400) return;
    fullTried = now;
    var d = document.documentElement;
    var fn = d.requestFullscreen || d.webkitRequestFullscreen;
    if (!fn) return;
    try { var p = fn.call(d); if (p && p.catch) p.catch(function () {}); } catch (e) {}
  }
  document.addEventListener("click", goFull);
  document.addEventListener("touchstart", goFull, { passive: true });
  document.addEventListener("fullscreenchange", function () { if (!isFull()) fullTried = 0; });
  document.addEventListener("webkitfullscreenchange", function () { if (!isFull()) fullTried = 0; });
  document.addEventListener("visibilitychange", function () { if (!document.hidden) { fullTried = 0; goFull(); } });
  window.addEventListener("pageshow", function () { fullTried = 0; goFull(); });
  window.sanadTryFullscreen = function () { fullTried = 0; goFull(); };   /* try right away when the browser allows */
  goFull();
  /* in fullscreen, "landscape" = sensorLandscape: either side up, flips with the phone (auto-rotate is on,
     kiosk.py; outside fullscreen the page turns to portrait too) */
  function lockLandscape() {
    if (!(document.fullscreenElement || document.webkitFullscreenElement)) return;
    try { var p = screen.orientation && screen.orientation.lock("landscape"); if (p && p.catch) p.catch(function () {}); } catch (e) {}
  }
  document.addEventListener("fullscreenchange", lockLandscape);
  document.addEventListener("webkitfullscreenchange", lockLandscape);

  /* ------------------------------------------------------------ clock */
  function tick() {
    if (document.hidden) return;
    var d = new Date(pcNow());
    var h = d.getHours(), m = d.getMinutes();
    var label = (h % 12 || 12) + ":" + (m < 10 ? "0" : "") + m + (h < 12 ? " AM" : " PM");
    if ($("clock").textContent !== label) $("clock").textContent = $("d-time").textContent = label;
  }
  tick(); setInterval(tick, 10000);

  /* ------------------------------------------------------------ toast */
  var toastTimer;
  /* one name for "the hub didn't answer" on every surface (Sanad Pocket says the same), with the next step */
  var NO_PC = "PC not reachable · is Sanad running on the PC?";
  function toast(text) {
    var t = $("toast");
    t.textContent = text;
    t.className = "show";
    clearTimeout(toastTimer);
    /* longer messages stay longer: 2.5 s, up to 6 s */
    toastTimer = setTimeout(function () { t.className = ""; }, Math.max(2500, Math.min(6000, String(text).length * 70)));
  }

  /* ------------------------------------------------------------ AI status */
  var lastStates = {};
  var current = { sessions: [], apps: [] }, aiStatus = "loading", aiLoadTimer;

  /* Keep the panel awake for an active session, but let stale offline data dim. */
  function aiBusy() {
    if (offline) return false;
    return current.sessions.some(function (s) {
      return s.state === "working" || s.state === "waiting";
    });
  }

  function sortedSessions() {
    return current.sessions.slice().sort(function (a, b) {
      var x = STATE_ORDER[a.state], y = STATE_ORDER[b.state];
      return ((x == null ? 9 : x) - (y == null ? 9 : y)) || (b.ts - a.ts);
    });
  }
  function agoLabel(ts) { var a = ago(ts); return /^\ds$/.test(a) ? "now" : a; }
  function sessionHtml(s) {
    var who = s.agent_name || (s.kind === "codex" ? "Codex" : "Claude");
    var profile = s.kind === "claude" && s.profile && s.profile !== "default" ? " · " + s.profile : "";
    var state = STATE_LABEL[s.state] ? s.state : "idle";
    return '<div class="session ' + state + (s.prompt ? "" : " one") + '">' +
      '<div class="dot" aria-hidden="true">' + (state === "waiting" ? "!" : "") + '</div>' +
      '<div class="body"><div class="name" dir="auto"><b>' + esc(who) + esc(profile) + '</b>' +
      (s.project ? ' · <bdi dir="auto">' + esc(s.project) + '</bdi>' : '') + '</div>' +
      (s.prompt ? '<div class="sub" dir="auto">' + esc(s.prompt) + "</div>" : "") + "</div>" +
      '<div class="state">' + STATE_LABEL[state] + '<time class="ago" data-ts="' + esc(s.ts) + '">' + agoLabel(s.ts) + "</time></div>" +
      "</div>";
  }

  function sessionEmpty() {
    var label = offline ? "Waiting for the PC hub…" : aiStatus === "loading" ? "Loading AI sessions…" :
      aiStatus === "error" ? "AI session status unavailable · retrying…" : "No AI sessions right now";
    return '<div class="empty' + (aiStatus === "error" || offline ? ' problem' : '') + '">' + label + '</div>';
  }
  function updateRestStatus(sessions) {
    var state = !offline && sessions[0] && sessions[0].state;
    ["sc-ai", "d-ai", "n-ai"].forEach(function (id) {
      $(id).textContent = state === "waiting" ? "! Waiting for input" : state === "working" ? "● AI working" :
        state === "done" ? "✓ AI done" : "";
    });
  }
  /* AI summary in the section title: "3 working · 1 needs you" */
  function aiSummary(sessions) {
    var n = { waiting: 0, working: 0, done: 0 };
    sessions.forEach(function (s) { if (n[s.state] != null) n[s.state]++; });
    var out = [];
    if (n.waiting) out.push('<span class="c-waiting">' + n.waiting + " need" + (n.waiting > 1 ? "" : "s") + " you</span>");
    if (n.working) out.push('<span class="c-working">' + n.working + " working</span>");
    if (n.done) out.push('<span class="c-done">' + n.done + " done</span>");
    return out.join('<span class="sep">·</span>');
  }

  /* Landscape: #ai has a fixed height. Show as many cards as fit (most urgent first) and a "+N more" row
     instead of a cut-off card and a scrollbar; tap it for the full list. */
  var aiHidden = [];
  function fitSessions() {
    var ai = $("ai"), box = $("sessions"), more = $("ai-more");
    aiHidden = [];
    more.className = "more";
    box.className = "";
    $("apps").style.display = "";
    function overflows() { return ai.scrollHeight > ai.clientHeight + 1 || box.scrollHeight > box.clientHeight + 1; }
    if (!window.matchMedia("(orientation: landscape)").matches || !overflows()) return;
    /* too tall: the small app chips go first (2026-12-04: a session card used to hide behind "+1 more" while the
       chips kept their row and the column ended with empty space) */
    if (ai.contains($("apps"))) $("apps").style.display = "none";   /* buttons off: the chips live in #side */
    if (!overflows()) return;
    /* then the prompt line of every card but the most urgent one: a "+1 more" row is as tall as the card it hides */
    box.className = "tight";
    if (!overflows()) return;
    var cards = box.querySelectorAll(".session"), list = sortedSessions(), shown = cards.length;
    while (shown > 1 && overflows()) {
      more.className = "more on";
      box.removeChild(cards[--shown]);
      aiHidden = list.slice(shown);
      more.innerHTML = "+" + aiHidden.length + " more<span>" + aiSummary(aiHidden) + "</span>";
    }
  }
  function showAllSessions(live) {
    var html = "";
    var sessions = offline || aiStatus !== "ready" ? [] : sortedSessions();
    sessions.forEach(function (s) { html += sessionHtml(s); });
    if (!html) html = sessionEmpty();
    var title = "AI sessions (" + sessions.length + ")";
    if (live) {   /* re-render in place, keeping the scroll position (it used to jump to the top every 15 s) */
      var pb = $("panel-body"), top = pb.scrollTop;
      $("panel-title").textContent = title; pb.innerHTML = '<div class="plist">' + html + "</div>"; pb.scrollTop = top;
      return;
    }
    openPanel(title, '<div class="plist">' + html + "</div>");
    panelKind = "ai";
  }
  $("ai-more").addEventListener("click", function () { showAllSessions(false); });

  function renderAI() {
    var sessions = offline || aiStatus !== "ready" ? [] : sortedSessions();
    var html = "";
    if (!sessions.length) html = sessionEmpty();
    sessions.forEach(function (s) { html += sessionHtml(s); });
    $("sessions").innerHTML = html;
    $("ai-sum").innerHTML = aiSummary(sessions);
    updateRestStatus(sessions);
    if (panelKind === "ai" && $("panel").className === "panel on") showAllSessions(true);   /* keep the open list live */

    var apps = "";
    (offline || aiStatus !== "ready" ? [] : current.apps).forEach(function (a) {
      apps += '<div class="app' + (a.on ? " on" : "") + '"><i></i>' + esc(a.name) +
        (a.on && a.detail ? " · " + esc(a.detail) : "") + "</div>";
    });
    $("apps").innerHTML = apps;
    fitSessions();
    aiHeight = $("ai").clientHeight;
  }
  function tickSessionAges() {
    if (document.body.classList.contains("rest")) return;
    Array.prototype.forEach.call(document.querySelectorAll(".ago[data-ts]"), function (el) {
      var label = agoLabel(+el.getAttribute("data-ts"));
      if (el.textContent !== label) el.textContent = label;
    });
  }
  setInterval(tickSessionAges, 15000);
  var aiHeight = 0;   /* re-fit when the left column changes (now playing / PC stats shown or hidden): checkSizes */

  function onState(msg) {
    clearTimeout(aiLoadTimer);
    if (!Array.isArray(msg.sessions)) { aiStatus = "error"; renderAI(); return; }
    aiStatus = "ready";
    var alert = false;
    msg.apps = Array.isArray(msg.apps) ? msg.apps : [];
    msg.sessions.forEach(function (s) {
      var prev = lastStates[s.key];
      if (prev !== s.state && (s.state === "waiting" || (prev && s.state === "done"))) alert = true;
      lastStates[s.key] = s.state;
    });
    current = msg;
    renderAI();
    if (alert) {
      wake();
      // no vibration (user preference)
    }
  }

  /* ------------------------------------------------------------ buttons: pages of 12, swipe left/right.
     Folders open a sub-grid (a Back tile first), two-state buttons light up (button_states from the hub),
     labels can hold live values ("CPU {cpu}%": vars from the hub, time/prayer/timer/battery worked out here),
     a long press runs a button's second action. Ideas from Macro Deck. */
  var PER_PAGE = 12, rootButtons = [], allButtons = [], folderPath = [], page = 0, pageTimer = null, pageTransition;
  var btnStates = {}, hubVars = {}, varEls = [];

  /* the buttons of the folder shown now (folderPath = folder ids from the top); a Back tile comes first */
  function levelButtons() {
    var list = rootButtons;
    for (var i = 0; i < folderPath.length; i++) {
      var f = null;
      for (var j = 0; j < list.length; j++) if (list[j].id === folderPath[i] && list[j].buttons) f = list[j];
      if (!f) { folderPath = folderPath.slice(0, i); break; }   /* folder deleted in /admin */
      list = f.buttons;
    }
    if (!folderPath.length) return list;
    return [{ id: "", back: true, label: "Back", icon: "back" }].concat(list);
  }
  function findPath(list, id) {
    for (var i = 0; i < list.length; i++) {
      if (list[i].id === id) return [];
      if (list[i].buttons) { var sub = findPath(list[i].buttons, id); if (sub) return [list[i].id].concat(sub); }
    }
    return null;
  }
  function openFolder(path) {
    folderPath = path; allButtons = levelButtons();
    var tiles = $("tiles");
    tiles.className = "out-l";
    clearTimeout(pageTransition);
    pageTransition = setTimeout(function () { page = 0; renderPage(); tiles.className = ""; }, 180);
    clearTimeout(pageTimer);   /* back to the first screen after 2 min */
    if (path.length) pageTimer = setTimeout(function () { openFolder([]); }, 120000);
  }

  /* live values in labels. Short month names have their own name: a second `var MONTHS` here used to replace the
     screensaver's full names ("6 Dec" under the big clock instead of "6 December"). DAYS is the one above. */
  var MONTHS_SHORT = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  var battery = null;
  try {
    if (navigator.getBattery) navigator.getBattery().then(function (b) {
      battery = b;
      b.addEventListener("levelchange", updateVars);
    }, function () {});
  } catch (e) {}
  function localVar(k) {
    var d = new Date(pcNow()), h = d.getHours(), m = d.getMinutes();
    if (k === "time") return (h % 12 || 12) + ":" + (m < 10 ? "0" : "") + m;
    if (k === "date") return d.getDate() + " " + MONTHS_SHORT[d.getMonth()];
    if (k === "day") return DAYS[d.getDay()];
    if (k === "battery") return battery ? Math.round(battery.level * 100) : "";
    if (k === "prayer" || k === "prayer_in") {
      var p = nextPrayer();
      return !p ? "" : k === "prayer" ? p[0] + " " + p[3] : prayerLeft(p);
    }
    if (k === "timer") {
      var now = pcNow();
      for (var i = 0; i < timers.length; i++) if (timers[i][1] > now) {
        var s = Math.ceil((timers[i][1] - now) / 1000), hh = Math.floor(s / 3600), mm = Math.floor(s % 3600 / 60), ss = s % 60;
        return (hh ? hh + ":" + (mm < 10 ? "0" : "") : "") + mm + ":" + (ss < 10 ? "0" : "") + ss;
      }
      return "";
    }
    return null;
  }
  function fillVars(text) {
    return String(text || "").replace(/\{([a-z_]+)\}/g, function (all, k) {
      var v = localVar(k);
      if (v === null) { if (!hubVars.hasOwnProperty(k)) return all; v = hubVars[k]; }
      return v === "" || v == null ? "–" : String(v);
    });
  }
  function updateVars() {
    for (var i = 0; i < varEls.length; i++) {
      var t = fillVars(varEls[i][1]);
      if (varEls[i][0].textContent !== t) varEls[i][0].textContent = t;
    }
  }

  /* how a tile looks now: its own label / icon / colour, or the "on" look while a two-state button is on */
  function tileLook(b) {
    var on = b.state !== undefined && !!btnStates[b.id], o = (on && b.on) || {};
    var color = o.color || (on ? b.color || "green" : b.color);
    return { on: on, label: o.label || b.label, icon: o.icon || b.icon,
             cls: "btn" + (color ? " tc-" + color : "") + (on ? " lit" : "") + (b.buttons ? " fold" : "") +
                  (b.hold ? " hashold" : "") + (b.back ? " back" : "") };
  }

  function pages() { return Math.max(1, Math.ceil(allButtons.length / PER_PAGE)); }

  /* the grid's own states: loading / couldn't load (retrying) / no buttons yet */
  var btnStatus = "loading", btnJson = "", btnRetryN = 0, btnTimer = null, btnLoading = false, btnReload = false;
  function renderGridMsg() {
    var tiles = $("tiles");
    var text = offline ? "Buttons will be back with the PC hub" : btnStatus === "loading" ? "Loading buttons…"
      : btnStatus === "error" ? "Couldn't load the buttons · retrying…"
      : "No buttons yet · add them on the PC: Sanad → Buttons";
    tiles.style.gridTemplateColumns = tiles.style.gridTemplateRows = "minmax(0, 1fr)";
    tiles.innerHTML = '<div class="grid-msg' + (btnStatus === "error" ? " problem" : "") + '" role="status">' + text + "</div>";
    tiles.setAttribute("aria-busy", btnStatus === "loading" ? "true" : "false");
    $("dots").innerHTML = ""; $("dots").className = "";
    varEls = [];
    tilesSize = "";
  }

  function renderPage() {
    var tiles = $("tiles");
    if (!allButtons.length) { renderGridMsg(); return; }
    tiles.setAttribute("aria-busy", "false");
    var n = pages();
    if (page >= n) page = n - 1;
    tiles.innerHTML = "";
    var dots = "";
    for (var i = 0; i < n; i++) dots += '<button type="button" data-page="' + i + '" aria-label="Page ' + (i + 1) +
      '" aria-current="' + (i === page ? "page" : "false") + '">' + (i + 1) + '</button>';
    $("dots").innerHTML = dots;
    $("dots").className = n > 1 ? "on" : "";   /* before measuring: the dots take height */
    /* tiles grow to fill the area (SANAD_LAYOUT in icons.js); with several pages every page uses the
       12-tile layout so the tiles keep one size */
    var list = allButtons.slice(page * PER_PAGE, page * PER_PAGE + PER_PAGE);
    /* one layout read here; the tiles never change #tiles' own size, so it is not read again after the writes */
    var W = tiles.clientWidth, H = tiles.clientHeight;
    var L = window.SANAD_LAYOUT(n > 1 ? PER_PAGE : list.length, W, H, gapPx(tiles));
    tiles.style.gridTemplateColumns = "repeat(" + L.cols + ", minmax(0, 1fr))";
    tiles.style.gridTemplateRows = "repeat(" + L.rows + ", minmax(48px, 1fr))";
    var metrics = window.SANAD_TILE_METRICS(L);
    tiles.style.setProperty("--fs", metrics.label + "px");
    tiles.style.setProperty("--ico", metrics.icon + "px");   /* tile icons grow with the tile (read from the desk) */
    var row = 0, inRow = 0;
    varEls = [];
    list.forEach(function (b) {
      while (row < L.counts.length - 1 && inRow >= L.counts[row]) { row++; inRow = 0; }
      inRow++;
      var el = document.createElement("button"), look = tileLook(b);
      el.type = "button";
      el.className = el._cls = look.cls;
      el.style.gridColumn = "span " + (L.cols / L.counts[row]);
      el.innerHTML = svg(look.icon) + '<span dir="auto"></span>';
      var span = el.lastChild;
      span.textContent = fillVars(look.label);
      if (!look.label) el.setAttribute("aria-label", b.icon || "Button");   /* an icon-only tile still has a name */
      if (/\{[a-z_]+\}/.test(look.label || "")) varEls.push([span, look.label]);
      el.addEventListener("click", function () {
        if (swiped) return;
        if (el._held) { el._held = false; return; }       /* the long press already ran */
        press(b, el, false);
      });
      if (b.hold) holdable(b, el);
      tiles.appendChild(el);
    });
    tilesSize = W + "x" + H;
  }
  /* long press (0.55 s, no vibration) runs the button's second action; moving the finger cancels it.
     A right click does the same on the PC (testing the page in a desktop browser). */
  var lastTouch = 0;
  function holdable(b, el) {
    var timer = null, x0 = 0, y0 = 0;
    el.addEventListener("touchstart", function (e) {
      lastTouch = Date.now(); el._held = false; x0 = e.touches[0].clientX; y0 = e.touches[0].clientY;
      clearTimeout(timer);
      timer = setTimeout(function () { el._held = true; el.className = el._cls + " held"; press(b, el, true); }, 550);
    }, { passive: true });
    el.addEventListener("touchmove", function (e) {
      if (Math.abs(e.touches[0].clientX - x0) > 12 || Math.abs(e.touches[0].clientY - y0) > 12) clearTimeout(timer);
    }, { passive: true });
    el.addEventListener("touchend", function (e) { clearTimeout(timer); if (el._held) e.preventDefault(); }, { passive: false });
    el.addEventListener("touchcancel", function () { clearTimeout(timer); }, { passive: true });
    el.addEventListener("contextmenu", function (e) {
      e.preventDefault();
      if (Date.now() - lastTouch > 1500) press(b, el, true);
    });
  }
  /* Chrome's own long-press menu never shows on the panel */
  $("tiles").addEventListener("contextmenu", function (e) { e.preventDefault(); });
  function gapPx(el) { return parseFloat(getComputedStyle(el).gridRowGap) || 6; }
  /* re-fit when the area changes size (rotation, PC stats / now playing shown or hidden) */
  var tilesSize = "";
  function checkSizes() {
    if (document.hidden) return;
    var t = $("tiles");
    if (allButtons.length && t.clientWidth && t.clientWidth + "x" + t.clientHeight !== tilesSize) renderPage();
    if ($("ai").clientHeight !== aiHeight) renderAI();
    fitQuota();
  }
  /* Buttons off (admin → Phone, or "Hey Jarvis, hide the phone buttons"; 2026-12-07): no grid, and the panel
     reorganizes (style.css body.nobtn). Landscape: AI sessions + Jarvis on the left; the right column (#side) gets
     the app chips, Claude usage, now playing and PC load (moved in here). Portrait: everything stacks. */
  function setButtonsShown(on) {
    var nb = !on;
    if (document.body.classList.contains("nobtn") === nb) return;
    document.body.classList.toggle("nobtn", nb);
    var side = $("side"), ai = $("ai"), shift = $("shift");
    $("apps").style.display = "";
    if (nb) ["apps", "quota", "media", "pc"].forEach(function (id) { side.appendChild($(id)); });
    else {
      ai.appendChild($("apps")); ai.appendChild($("quota"));
      shift.insertBefore($("pc"), $("grid")); shift.insertBefore($("media"), $("pc"));
    }
    tilesSize = "";
    renderAI();
    fitQuota();
    queueResize();
  }
  /* Refit once after a resize or a status update changes the dashboard's layout. */
  var sizeTimer = 0;
  function queueResize() {
    clearTimeout(sizeTimer); sizeTimer = setTimeout(checkSizes, 60);
  }
  var RO = window.ResizeObserver ? new window.ResizeObserver(queueResize) : null;
  if (RO) { RO.observe($("tiles")); RO.observe($("ai")); RO.observe($("side")); }
  window.addEventListener("resize", function () {
    queueResize();
    if (saverOn && saverCfg.motion === "bounce") startBounce();
  });

  function goPage(p) {
    var n = pages();
    if (n < 2) return;
    p = (p + n) % n;
    if (p === page) return;
    var tiles = $("tiles"), dir = p > page ? "out-l" : "out-r";
    tiles.className = dir;
    clearTimeout(pageTransition);
    pageTransition = setTimeout(function () { page = p; renderPage(); tiles.className = ""; }, 180);
    clearTimeout(pageTimer);   /* back to the first page (of the first screen) after 2 min */
    if (p !== 0 || folderPath.length) pageTimer = setTimeout(function () { if (folderPath.length) openFolder([]); else goPage(0); }, 120000);
  }

  var touchX = null, touchY = null, swiped = false;
  $("grid").addEventListener("touchstart", function (e) {
    touchX = e.touches[0].clientX; touchY = e.touches[0].clientY; swiped = false;
  }, { passive: true });
  $("grid").addEventListener("touchend", function (e) {
    if (touchX === null) return;
    var dx = e.changedTouches[0].clientX - touchX, dy = e.changedTouches[0].clientY - touchY;
    touchX = null;
    if (Math.abs(dx) > 70 && Math.abs(dx) > Math.abs(dy) * 1.5 && pages() > 1) {
      swiped = true;
      setTimeout(function () { swiped = false; }, 400);
      goPage(page + (dx < 0 ? 1 : -1));
    }
  }, { passive: true });
  $("dots").addEventListener("click", function (e) {
    if (!swiped && e.target.hasAttribute("data-page")) goPage(Number(e.target.getAttribute("data-page")));
  });

  /* on start, on a "buttons" message and after every reconnect (they may have changed while the link was down).
     A failure shows "Couldn't load" (only if nothing is on screen yet) and retries with a growing delay. */
  function loadButtons() {
    clearTimeout(btnTimer); btnTimer = null;
    if (btnLoading) { btnReload = true; return; }
    btnLoading = true;
    requestJson("/api/buttons", 6000).then(function (list) {
      if (!Array.isArray(list)) throw new Error("not a list");
      btnRetryN = 0;
      var json = JSON.stringify(list);
      if (json === btnJson && btnStatus === "ready" && allButtons.length) return;
      btnJson = json;
      btnStatus = "ready";
      rootButtons = list;
      btnStates = {};
      (function walk(l) { l.forEach(function (b) { if (b.state !== undefined) btnStates[b.id] = b.state; if (b.buttons) walk(b.buttons); }); })(list);
      allButtons = levelButtons();      /* stays in the open folder if it still exists */
      renderPage();
    }).catch(function () {
      if (btnStatus !== "ready") { btnStatus = "error"; renderGridMsg(); }
      else if (linkUp && !btnRetryN) toast("Couldn't refresh the buttons. Retrying…");
      if (linkUp) btnTimer = setTimeout(loadButtons, backoff(btnRetryN++));
    }).then(function () {
      btnLoading = false;
      if (btnReload) { btnReload = false; loadButtons(); }
    });
  }

  /* ------------------------------------------------------------ PC load */
  var pcOn = false, pcSeen = 0;
  function meter(id, pct, value, sub) {
    var m = $(id);
    pct = Math.max(0, Math.min(100, pct || 0));
    m.className = "meter" + (pct >= 90 ? " hot" : pct >= 75 ? " warm" : "");
    m.children[1].innerHTML = value;
    m.children[2].firstChild.style.transform = "scaleX(" + pct / 100 + ")";
    m.children[3].textContent = sub || " ";
  }
  function onPc(m) {
    if (!pcOn) return;
    pcSeen = Date.now();
    if ($("pc").className !== "pc") { $("pc").className = "pc"; fitQuota(); }
    meter("m-cpu", m.cpu, m.cpu + "<small>%</small>", "");
    meter("m-ram", m.ram, m.ram_used + "<small> GB</small>", "of " + m.ram_total + " GB");
    if (m.gpu != null) {
      var hotTemp = m.gpu_temp >= 83;
      meter("m-gpu", hotTemp ? 95 : m.gpu, m.gpu + "<small>%</small>", m.gpu_temp + "°C" + (m.gpu_name ? " · " + m.gpu_name : ""));
      meter("m-vram", m.vram_used / m.vram_total * 100, m.vram_used + "<small> GB</small>", "of " + m.vram_total + " GB");
    }
    $("m-gpu").style.display = $("m-vram").style.display = m.gpu == null ? "none" : "";
    if (!RO) queueResize();
  }
  setInterval(function () {   /* hub stopped sending: grey out, then hide */
    if (document.hidden || !pcSeen || !pcOn) return;
    var age = Date.now() - pcSeen;
    if (age > 60000) $("pc").className = "pc hidden";
    else if (age > 12000) $("pc").className = "pc stale";
    if (!RO && age > 60000) queueResize();
  }, 5000);

  function press(b, el, hold) {
    if (b.back) { openFolder(folderPath.slice(0, -1)); return; }
    if (b.buttons && !hold) { openFolder(folderPath.concat([b.id])); return; }   /* folders open here, no hub call */
    if (b.buttons) return;
    if (el._busy) return;
    el._busy = true;
    el.className = el._cls + " pressed";
    post("/api/button/" + encodeURIComponent(b.id) + (hold ? "?hold=1" : ""))
      .then(function (res) {
        el.className = el._cls + " " + (res.ok ? "ok" : "fail");
        if (res.text) toast(res.text);
      })
      .catch(function (err) { el.className = el._cls + " fail"; noPc(err); })
      .then(function () { el._busy = false; setTimeout(function () { if (!el._busy) el.className = el._cls; }, 600); });
  }
  /* the hub: a two-state button changed (webcam went on, a toggle flipped) → re-draw only those tiles' looks */
  function setButtonStates(states) {
    var changed = false;
    var keys = Object.keys(btnStates).concat(Object.keys(states));
    changed = keys.some(function (k) { return !!btnStates[k] !== !!states[k]; });
    btnStates = states;
    if (changed && allButtons.length) renderPage();
  }

  /* ------------------------------------------------------------ panel (files / confirm / results) */
  var panelConfirmId = null, panelKind = null;
  function openPanel(title, bodyHtml, actionsHtml) {
    if (panelKind) closePanel();
    $("panel-body").className = "panel-body";
    $("panel-title").textContent = title;
    $("panel-body").innerHTML = bodyHtml;
    $("panel-actions").innerHTML = actionsHtml || "";
    $("panel").className = "panel on";
    wake();
  }
  function dismissPanel() {
    $("panel").className = "panel";
    panelKind = panelConfirmId = null;
    clearInterval(sb.timer); sb.timer = null;
    clearTimeout(sb.closeTimer);
  }
  function closePanel() {
    var id = panelConfirmId;
    dismissPanel();
    if (id) post("/api/confirm/" + encodeURIComponent(id) + "?ok=0").catch(noPc);
  }
  $("panel-close").innerHTML = svg("close");
  $("panel-close").addEventListener("click", closePanel);

  /* Actions are never replayed automatically after a timeout: the hub may already have run them. */
  function post(url, body) {
    if (!linkUp) return Promise.reject(new Error(NO_PC));
    return requestJson(url, 15000, "POST", body);
  }
  function noPc(err) { toast(err && err.message || NO_PC); }

  function showFiles(m) {
    if (!Array.isArray(m.files) || !m.files.length) { openPanel("Files: " + m.query, "No files found."); return; }
    var html = "";
    m.files.forEach(function (f, i) {
      html += '<button type="button" class="file" data-i="' + i + '" dir="auto"><b>' + esc(f.name) + "</b><span>" + esc(f.path) + "</span></button>";
    });
    openPanel("Files: " + m.query, html);
    panelKind = "files";
    Array.prototype.forEach.call($("panel-body").querySelectorAll(".file"), function (el) {
      el.addEventListener("click", function () {
        var f = m.files[+el.getAttribute("data-i")];
        el.disabled = true;
        post("/api/open-file", { path: f.path }).then(function (r) {
          if (panelKind === "files" && $("panel-body").contains(el)) dismissPanel();
          toast(r.text || "Opened");
        }, noPc).then(function () { el.disabled = false; });
      });
    });
  }

  function showConfirm(m) {
    if (panelConfirmId === m.id) return;
    openPanel(m.title, esc(m.text),
      '<button type="button" class="pbtn no" id="c-no">Cancel</button><button type="button" class="pbtn yes" id="c-yes">' + esc(m.ok || "Send") + "</button>");
    panelConfirmId = m.id;
    panelKind = "confirm";
    var yes = $("c-yes");
    yes.addEventListener("click", function () {
      yes.disabled = true;
      $("c-no").disabled = true;
      post("/api/confirm/" + encodeURIComponent(m.id) + "?ok=1").then(function () {
        if (panelConfirmId === m.id) dismissPanel();
      }, function (err) {
        noPc(err);
        if (panelConfirmId === m.id) { yes.disabled = false; $("c-no").disabled = false; }
      });
    });
    $("c-no").addEventListener("click", closePanel);
  }

  /* ------------------------------------------------------------ voice: mic out, audio in */
  var audioCtx = null, micStream = null, micProc = null, micWs = null;
  /* micWanted: Jarvis listens through this phone (hub setting mic = "phone"). With a PC mic the page lets go of
     the phone mic, so Chrome drops its "A site is using your microphone" notification. */
  var micWanted = false, micAsking = false;
  var VOICE_TEXT = { idle: 'Say "Hey Jarvis"', recording: "Listening…", thinking: "Thinking…",
                     dictating: "Typing what you say… say “stop” to finish",
                     call: "Live call with Gemini · just talk · say “bye” or tap to hang up",
                     loading: "Starting voice…", off: "Voice off (tap mic)" };
  var voiceState = "loading";

  function ctx() {
    /* "playback": a bigger output buffer, so a busy page on a slow phone doesn't crackle (PC sound, Jarvis's voice) */
    if (!audioCtx) {
      var AC = window.AudioContext || window.webkitAudioContext;
      try { audioCtx = new AC({ latencyHint: "playback" }); } catch (e) { audioCtx = new AC(); }
    }
    if (audioCtx.state === "suspended") audioCtx.resume();
    return audioCtx;
  }
  document.addEventListener("click", function () { if (audioCtx) ctx(); });

  /* Preferred: MediaRecorder (Opus, encoded off the main thread -> no dropped audio when the
     page is busy). Every new socket gets a fresh recorder so the stream starts with a webm header. */
  var WEBM = "audio/webm;codecs=opus";
  var recorder = null;

  function canRecord() {
    return window.MediaRecorder && MediaRecorder.isTypeSupported && MediaRecorder.isTypeSupported(WEBM);
  }

  function stopRecorder() {
    if (recorder && recorder.state !== "inactive") { try { recorder.stop(); } catch (e) {} }
    recorder = null;
  }

  function startRecorder() {
    stopRecorder();
    if (!micStream || document.hidden || !micWs || micWs.readyState !== 1) return;
    var ws = micWs;
    var rec = new MediaRecorder(micStream, { mimeType: WEBM, audioBitsPerSecond: 48000 });
    recorder = rec;
    rec.ondataavailable = function (e) {
      // only the current recorder may send (a stopped one flushes a last chunk asynchronously)
      if (rec === recorder && e.data && e.data.size && ws.readyState === 1) ws.send(e.data);
    };
    recorder.start(160);   // ms per chunk
  }

  function connectMicWebm() {
    if (!linkUp || document.hidden) return;
    var ws = micWs = socket("/ws/mic-webm");
    micWs.binaryType = "arraybuffer";
    micWs.onopen = startRecorder;
    micWs.onmessage = function (e) { if (e.data === "restart") startRecorder(); };
    micWs.onclose = function () {
      if (micWs !== ws) return;                 /* stopMic() dropped it */
      /* while the hub is gone the mic waits: the hub's "settings" message on reconnect → recoverMic() (no retry storm) */
      stopRecorder(); setTimeout(function () { if (micWs === ws && micWanted && linkUp) connectMicWebm(); }, 2000);
    };
    micWs.onerror = function () { try { micWs.close(); } catch (e) {} };
  }

  function connectMic() {
    if (!linkUp || document.hidden) return;
    var ws = micWs = socket("/ws/mic");
    micWs.binaryType = "arraybuffer";
    micWs.onclose = function () { setTimeout(function () { if (micWs === ws && micWanted && linkUp) connectMic(); }, 2000); };
    micWs.onerror = function () { try { micWs.close(); } catch (e) {} };
  }

  function disconnectMic() {
    stopRecorder();
    var ws = micWs; micWs = null;
    if (ws) { try { ws.close(); } catch (e) {} }
  }
  function stopMic() {
    micWanted = false;
    clearTimeout(micRetry);
    disconnectMic();
    if (micProc) { try { micProc.disconnect(); } catch (e) {} micProc = null; }
    if (micStream) { micStream.getTracks().forEach(function (t) { t.stop(); }); micStream = null; }
  }

  var micRetry, micError = "";
  function startMic() {
    micWanted = true;
    if (!linkUp || document.hidden || micStream || micAsking) return;
    clearTimeout(micRetry);
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      micError = "This browser can't use the mic"; setVoice(voiceState); return;
    }
    micAsking = true;
    navigator.mediaDevices.getUserMedia({ audio: true })
      .then(function (stream) {
        micAsking = false;
        if (!micWanted) { stream.getTracks().forEach(function (t) { t.stop(); }); return; }   /* switched to a PC mic meanwhile */
        micStream = stream;
        stream.getAudioTracks().forEach(function (track) {
          track.onended = function () { if (micStream === stream) { stopMic(); startMic(); } };
        });
        micError = "";
        if (voiceState === "idle") setVoice(voiceState);
        if (canRecord()) { connectMicWebm(); return; }
        /* fallback: raw PCM via ScriptProcessor (can drop audio on a slow phone) */
        var c = ctx();
        var src = c.createMediaStreamSource(stream);
        micProc = c.createScriptProcessor(4096, 1, 1);
        var ratio = c.sampleRate / 16000;
        micProc.onaudioprocess = function (e) {
          if (!micWs || micWs.readyState !== 1 || document.hidden) return;   // background tabs stay silent
          var input = e.inputBuffer.getChannelData(0);
          var n = Math.floor(input.length / ratio);
          var out = new Int16Array(n);
          for (var i = 0; i < n; i++) {
            var a = Math.floor(i * ratio), b = Math.min(input.length, Math.floor((i + 1) * ratio));
            var sum = 0;
            for (var j = a; j < b; j++) sum += input[j];
            var v = b > a ? sum / (b - a) : 0;
            v = v < -1 ? -1 : v > 1 ? 1 : v;
            out[i] = v < 0 ? v * 32768 : v * 32767;
          }
          micWs.send(out.buffer);
        };
        src.connect(micProc);
        micProc.connect(c.destination);   // ScriptProcessor only runs when connected
        connectMic();
      })
      .catch(function (err) {
        micAsking = false;
        if (!micWanted) return;
        micError = err && err.name === "NotAllowedError" ? "Mic blocked · allow the microphone for this page"
          : "Mic not available (" + (err && err.name || "error") + ") · retrying…";
        setVoice(voiceState);
        micRetry = setTimeout(function () { if (micWanted) startMic(); }, 5000);
      });
  }

  var audioNext = 0, audioGen = 0, audioSrcs = [];
  function playAudio(b64) {
    var bin = atob(b64), buf = new Uint8Array(bin.length);
    for (var i = 0; i < bin.length; i++) buf[i] = bin.charCodeAt(i);
    var c = ctx(), gen = audioGen;
    c.decodeAudioData(buf.buffer, function (decoded) {
      if (gen !== audioGen) return;                       /* "Jarvis" was said while this was decoding */
      var s = c.createBufferSource();
      s.buffer = decoded;
      s.connect(c.destination);
      var at = Math.max(c.currentTime + 0.05, audioNext);   /* sentences arrive one by one: play in a row */
      s.start(at);
      audioNext = at + decoded.duration;
      audioSrcs.push(s);
      s.onended = function () { var k = audioSrcs.indexOf(s); if (k >= 0) audioSrcs.splice(k, 1); };
    }, function () {});
  }
  function stopAudio() {          /* barge-in: the user said "Jarvis" while he was talking */
    audioGen++;
    for (var i = 0; i < audioSrcs.length; i++) { try { audioSrcs[i].stop(); } catch (e) {} }
    audioSrcs = [];
    audioNext = 0;
  }

  /* The Cloud reacts to voice state and speech on either output. */
  var talking = false, talkTimer = null;
  function setTalking(ms) {
    talking = ms > 0;
    clearTimeout(talkTimer);
    if (talking) talkTimer = setTimeout(function () { setTalking(0); }, ms);
    panelMood();
  }
  function panelMood() {
    var m = offline ? "alert" : nightOn ? "sleep"
          : talking ? "talk"
          : (voiceState === "recording" || voiceState === "dictating" || voiceState === "call") ? "listen"
          : voiceState === "thinking" ? "think"
          : (voiceState === "off" || voiceState === "loading") ? "sleep" : "idle";
    $("panel-cloud").setAttribute("class", "cloud m-" + m);
    $("mic").classList.toggle("talking", m === "talk");
  }
  function setVoice(state) {
    voiceState = state;
    var mic = $("mic");
    mic.className = "jv " + state;
    $("voice").classList.toggle("call", state === "call");   /* the red LIVE tag in the Jarvis box */
    mic.setAttribute("aria-label", state === "dictating" ? "Stop dictation" : state === "call" ? "Hang up the live call"
      : state === "off" ? "Turn on Jarvis listening" : "Turn off Jarvis listening");
    panelMood();
    $("listen").className = "listen" + (state === "recording" || state === "thinking" || state === "dictating" ? " " + state : "");
    if (state === "dictating") { wake(); hideBig(); finishReply(); setReply(""); $("heard").textContent = VOICE_TEXT.dictating; return; }
    if (state === "call") { wake(); $("heard").textContent = VOICE_TEXT.call; setReply(""); return; }
    if (state === "recording" || state === "thinking") {
      wake();
      $("heard").textContent = VOICE_TEXT[state];
      if (state === "recording") setReply("");
    } else if (!$("reply").textContent) {
      $("heard").textContent = offline ? OFFLINE_TEXT : state === "idle" && micWanted && micError ? micError : VOICE_TEXT[state] || state;
    }
    /* Some voice actions finish silently (for example turning on night mode). */
    if ((state === "idle" || state === "off") && waitingForReply) {
      var pending = replyTimer;
      setTimeout(function () {
        if (voiceState !== state || !waitingForReply || replyTimer !== pending) return;
        finishReply();
        hideBig();
        setReply("");
        $("heard").textContent = VOICE_TEXT[state];
      }, 4000);
    }
  }

  /* the last question + answer stay in the voice bar for 3 min, then it goes back to the hint
     (no text sitting in one place for hours: AMOLED) */
  var exchangeTimer = null;
  function keepExchange() {
    clearTimeout(exchangeTimer);
    exchangeTimer = setTimeout(function () {
      if (voiceState === "recording" || voiceState === "thinking" || voiceState === "dictating" || voiceState === "call" || offline) return;
      setReply("");
      $("heard").textContent = VOICE_TEXT[voiceState] || voiceState;
    }, 180000);
  }

  $("mic").addEventListener("click", function () {
    if (offline) { noPc(); return; }
    if (voiceState === "dictating") { post("/api/dictation/off").catch(noPc); return; }
    if (voiceState === "call") { post("/api/live_call/off").catch(noPc); return; }
    post("/api/voice/" + (voiceState === "off" ? "on" : "off")).catch(noPc);
  });

  /* ------------------------------------------------------------ big answer on screen */
  var replyMode = "big", bigTimer = null, bigQ = "";
  var sourceTimer, waitingForReply = false, replyTimer;
  var REPLY_SOURCE = { custom: "Custom provider", gemma: "Local", local: "Local", claude: "Claude", haiku: "Claude", groq: "Groq",
    codex: "Codex", gemini: "Gemini", quick: "Quick", command: "Quick", button: "Quick", repeat: "Quick", speaker: "Quick",
    "pc sound": "Quick", power: "Quick", approval: "Quick" };
  function setReply(text, route, error) {
    $("reply").textContent = text;
    $("reply").className = "reply" + (error ? " problem" : "");
    var source = Object.prototype.hasOwnProperty.call(REPLY_SOURCE, route) ? REPLY_SOURCE[route] : "";
    $("reply-source").textContent = $("big-source").textContent = source;
    clearTimeout(sourceTimer);
    if (source) sourceTimer = setTimeout(function () {
      $("reply-source").textContent = $("big-source").textContent = "";
    }, 6500);
  }
  function finishReply() {
    waitingForReply = false;
    clearTimeout(replyTimer);
  }
  function startReply() {
    finishReply();
    waitingForReply = true;
    setReply("Waiting for Jarvis…");
    replyTimer = setTimeout(function () {
      finishReply();
      hideBig();
      setReply("No reply received. Try asking again.", "", true);
      keepExchange();
    }, 120000);
  }
  function setScreenLook(active) {
    if (active && !$("screen-look").textContent) wake();
    $("screen-look").textContent = $("big-look").textContent = active ? "Looking at the screen" : "";
    if ($("big").className === "big on") fitBig();
  }
  function fitBig() {
    var a = $("big-a"), length = a.textContent.length;
    a.style.fontSize = length > 200 ? "22px" : length > 80 ? "30px" : "min(60px, 8vw)";
  }
  function showBig(q, answer, error) {
    if (replyMode !== "big") return;
    var bar = $("big-bar");
    clearTimeout(bigTimer);
    $("big-q").textContent = q ? "“" + q + "”" : "";
    $("big-a").className = "big-a" + (error ? " problem" : answer ? "" : " wait");
    $("big-a").textContent = answer || "Waiting for Jarvis…";
    $("big").className = "big on";
    fitBig();
    bar.style.transition = "none"; bar.style.transform = "scaleX(1)";
    if (!answer) { bigTimer = setTimeout(hideBig, 30000); return; }
    var ms = Math.max(6000, Math.min(25000, 4000 + answer.length * 65));
    bar.offsetWidth;   /* restart the countdown bar */
    bar.style.transition = "transform " + ms + "ms linear"; bar.style.transform = "scaleX(0)";
    bigTimer = setTimeout(hideBig, ms);
  }
  function hideBig() { clearTimeout(bigTimer); $("big").className = "big"; }
  /* a tap anywhere on the answer closes it, as before; the close button is the visible, named way to do the same */
  $("big-close").innerHTML = svg("close");
  $("big").addEventListener("click", hideBig);

  /* ------------------------------------------------------------ prayer times (hub computes, phone counts down) */
  var prayerCfg = { show: false, upcoming: [] }, prayerTimer = null;
  function nextPrayer() {
    var now = pcNow(), list = prayerCfg.upcoming || [];
    for (var i = 0; i < list.length; i++) if (list[i][2] > now) return list[i];
    return null;
  }
  /* "1h 05m" / "12 min" until prayer p */
  function prayerLeft(p) {
    var mins = Math.ceil((p[2] - pcNow()) / 60000), h = Math.floor(mins / 60), m = mins % 60;
    return h ? h + "h " + (m < 10 ? "0" : "") + m + "m" : mins + " min";
  }
  /* the PC runs hot / RAM stays full / a drive is almost full (hub pctools.Alerts, 2026-12-07): a card that goes
     away by itself after a minute; a toast instead when another card (a confirm, files) is open */
  var pcAlertTimer = null;
  function showPcAlert(m) {
    if (panelKind && panelKind !== "pc_alert") { wake(); toast("PC: " + m.title + ". " + m.text); return; }
    openPanel("PC: " + m.title, esc(m.text) + "<br><small>Admin → PC → System has the details and fixes.</small>");
    panelKind = "pc_alert";
    clearTimeout(pcAlertTimer);
    pcAlertTimer = setTimeout(function () { if (panelKind === "pc_alert") dismissPanel(); }, 60000);
  }
  function showPrayer(m) {
    wake(); hideBig();
    $("pr-ar").textContent = m.ar ? "حان وقت صلاة " + m.ar : "";
    $("pr-en").textContent = m.name + " · " + m.time;
    $("prayer").className = "prayer on";
    var a = $("pr-audio");
    if (m.audio) {
      a.src = m.audio;
      try { var pr = a.play(); if (pr && pr.catch) pr.catch(function () {}); } catch (e) {}
    }
    var ms = Math.max(60, (m.seconds || 0) + 10) * 1000, bar = $("pr-bar");
    bar.style.transition = "none"; bar.style.transform = "scaleX(1)";
    bar.offsetWidth;
    bar.style.transition = "transform " + ms + "ms linear"; bar.style.transform = "scaleX(0)";
    clearTimeout(prayerTimer);
    prayerTimer = setTimeout(hidePrayer, ms);
  }
  function hidePrayer() {
    clearTimeout(prayerTimer);
    $("prayer").className = "prayer";
    var a = $("pr-audio");
    try { a.pause(); } catch (e) {}
    a.removeAttribute("src");
  }
  /* a tap anywhere stops the adhan (as before); "Dismiss prayer" inside it is the named target */
  $("prayer").addEventListener("click", function () { hidePrayer(); post("/api/prayer/stop").catch(noPc); });

  /* ------------------------------------------------------------ night mode (dim style): black + tiny dim clock */
  var nightOn = false, nightUntil = "", nightTimer = null;
  function moveClock(el) {
    var x = Math.round(Math.random() * Math.max(0, window.innerWidth - el.offsetWidth));
    var y = Math.round(Math.random() * Math.max(0, window.innerHeight - el.offsetHeight));
    el.style.transform = "translate(" + x + "px," + y + "px)";
  }
  function tickDim() {
    if ($("sleep").className === "on") moveClock($("dclock"));
  }
  setInterval(tickDim, 60000);
  function tickNight() {
    if (!nightOn) return;
    var d = new Date(pcNow()), h = d.getHours(), m = d.getMinutes();
    $("n-time").textContent = (h % 12 || 12) + ":" + (m < 10 ? "0" : "") + m;
    $("n-sub").textContent = (nightUntil ? "Night mode · until " + nightUntil : "Night mode") + " · tap to turn off";
    /* a new random spot every minute: nothing stays lit in one place (AMOLED) */
    moveClock($("nclock"));
  }
  function setNight(m) {
    nightOn = !!m.on && m.style === "dim";
    nightUntil = m.until || "";
    $("night").className = nightOn ? "night on" : "night";
    setRest();
    panelMood();
    clearInterval(nightTimer);
    if (nightOn) { hideBig(); hideSaver(); tickNight(); nightTimer = setInterval(tickNight, 60000); }
  }
  /* tap = night mode off; with the hub gone the hub can't answer, so the panel lifts it itself */
  $("night-stop").addEventListener("click", function () {
    post("/api/night/off").catch(function (err) { setNight({ on: false }); noPc(err); });
  });

  /* ------------------------------------------------------------ timers: countdown next to the clock */
  /* Show the two soonest events across prayer, timers and reminders. */
  var timers = [], rems = [];
  function tickTimers() {
    var now = pcNow(), t = null, r = null, events = [];
    for (var i = 0; i < timers.length; i++) if (timers[i][1] > now) { t = timers[i]; break; }
    for (var j = 0; j < rems.length; j++) if (rems[j][1] > now && rems[j][1] - now < 12 * 3600000) { r = rems[j]; break; }
    var p = prayerCfg.show ? nextPrayer() : null;
    if (p) events.push({ at: p[2], text: p[0] + " " + p[3] + " · in " + prayerLeft(p) });
    if (r) {
      var d = new Date(r[1]), rh = d.getHours(), rm = d.getMinutes();
      events.push({ at: r[1], icon: "bell", text: (rh % 12 || 12) + (rm ? ":" + (rm < 10 ? "0" : "") + rm : "") +
        (rh < 12 ? " AM" : " PM") + (r[0] ? " " + r[0] : "") });
    }
    if (t) {
      var s = Math.ceil((t[1] - now) / 1000), h = Math.floor(s / 3600), mm = Math.floor(s % 3600 / 60), ss = s % 60;
      events.push({ at: t[1], icon: "timer", text: (h ? h + ":" + (mm < 10 ? "0" : "") : "") +
        mm + ":" + (ss < 10 ? "0" : "") + ss + (t[0] ? " " + t[0] : "") +
        (timers.length > 1 ? " +" + (timers.length - 1) : "") });
    }
    events.sort(function (a, b) { return a.at - b.at; });
    ["event-next", "event-secondary"].forEach(function (id, k) {
      var el = $(id), e = events[k], html = e ? (e.icon ? svg(e.icon) : "") + esc(e.text) : "";
      if (el._h !== html) { el._h = html; el.innerHTML = html; }
    });
  }
  /* a running timer counts seconds; otherwise (prayer "in 12 min", reminders) every 15 s is enough */
  function timerRunning() {
    var now = pcNow();
    for (var i = 0; i < timers.length; i++) if (timers[i][1] > now) return true;
    return false;
  }

  /* ------------------------------------------------------------ webcam: rear camera -> PC virtual camera */
  var camStream = null, camRec = null, camWs = null, camCfg = null, camWanted = false;
  var camRequest = 0, camStarting = false, camResetTimer, camRetry, camSeen = false;

  function startCam(cfg) {
    camSeen = true;
    clearTimeout(camResetTimer);
    if (camCfg && ["camera", "width", "height", "fps", "bitrate"].some(function (key) { return cfg[key] !== camCfg[key]; })) stopCam();
    camCfg = cfg;
    camWanted = true;
    if (camStream) { connectCam(); return; }
    if (camStarting) return;
    $("cam").className = "cam on";
    $("cam-status").textContent = "Starting camera…";
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      $("cam-status").textContent = "This browser can't use the camera";
      return;
    }
    camStarting = true;
    var request = ++camRequest;
    navigator.mediaDevices.getUserMedia({
      audio: false,
      video: { facingMode: cfg.camera === "front" ? "user" : "environment",
               width: { ideal: cfg.width }, height: { ideal: cfg.height }, frameRate: { ideal: cfg.fps } }
    }).then(function (stream) {
      if (request !== camRequest) { stream.getTracks().forEach(function (t) { t.stop(); }); return; }
      camStarting = false;
      camStream = stream;
      stream.getVideoTracks().forEach(function (track) {
        track.onended = function () {
          if (camStream !== stream) return;
          disconnectCam(); camStream = null; $("cam-preview").srcObject = null;
          $("cam-status").textContent = "Camera disconnected · retrying…";
          camRetry = setTimeout(function () { if (camWanted && linkUp) startCam(camCfg); }, 2000);
        };
      });
      var v = $("cam-preview");
      v.srcObject = stream;
      try { var pv = v.play(); if (pv && pv.catch) pv.catch(function () {}); } catch (e) {}
      connectCam();
    }).catch(function (err) {
      if (request !== camRequest) return;
      camStarting = false;
      $("cam-status").textContent = err && err.name === "NotAllowedError" ? "Camera blocked · allow it for this page"
        : "Camera error: " + (err && err.name || "unknown");
    });
  }

  function startCamRecorder() {
    if (camRec && camRec.state !== "inactive") { try { camRec.stop(); } catch (e) {} }
    var ws = camWs;
    var types = ["video/webm;codecs=vp8", "video/webm"];
    var mime = window.MediaRecorder && MediaRecorder.isTypeSupported && types.filter(function (t) { return MediaRecorder.isTypeSupported(t); })[0];
    var rec;
    try { rec = new MediaRecorder(camStream, { mimeType: mime, videoBitsPerSecond: camCfg.bitrate }); }
    catch (e) { $("cam-status").textContent = "This phone can't record video for the webcam"; return; }
    camRec = rec;
    rec.ondataavailable = function (e) {
      if (rec === camRec && e.data && e.data.size && ws.readyState === 1) ws.send(e.data);
    };
    try { rec.start(100); }
    catch (e) { $("cam-status").textContent = "Couldn't start webcam recording"; return; }
    var s = camStream.getVideoTracks()[0].getSettings ? camStream.getVideoTracks()[0].getSettings() : {};
    $("cam-status").textContent = "Webcam live " + (s.width ? s.width + "×" + s.height : "") + " → PC";
  }

  function connectCam() {
    if (!linkUp || !camStream || (camWs && camWs.readyState <= 1)) return;
    var w = camWs = socket("/ws/cam");
    w.binaryType = "arraybuffer";
    w.onopen = function () { if (camWs === w) startCamRecorder(); };
    w.onmessage = function (e) { if (camWs === w && e.data === "restart") startCamRecorder(); };
    w.onclose = function () {
      if (camWs !== w || !camWanted) return;
      if (camRec && camRec.state !== "inactive") { try { camRec.stop(); } catch (e) {} }
      $("cam-status").textContent = "Webcam paused · reconnecting to the PC…";
      clearTimeout(camRetry); camRetry = setTimeout(connectCam, 2000);
    };
    w.onerror = function () { try { w.close(); } catch (e) {} };
  }

  function disconnectCam() {
    clearTimeout(camRetry);
    if (camRec && camRec.state !== "inactive") { try { camRec.stop(); } catch (e) {} }
    camRec = null;
    if (camWs) { try { camWs.close(); } catch (e) {} camWs = null; }
  }
  function stopCam() {
    camWanted = camStarting = false;
    camRequest++;
    disconnectCam();
    if (camStream) { camStream.getTracks().forEach(function (t) { t.stop(); }); camStream = null; }
    $("cam-preview").srcObject = null;
    $("cam").className = "cam";
  }
  /* Release the phone camera immediately, even if the hub cannot stop its end of the stream. */
  $("cam-stop").addEventListener("click", function () {
    stopCam();
    post("/api/admin/webcam/off").catch(noPc);
  });

  /* ------------------------------------------------------------ ideas from PhoneBox */
  /* Claude Code permission prompts: full screen Allow / Deny (oldest first) */
  var approvals = [], apTimer = null, apSending = null;
  function showApprovals(items) {
    var had = approvals.length ? approvals[0].id : null;
    approvals = items || [];
    if (approvals[0] !== apSending) apSending = null;
    clearInterval(apTimer);
    if (!approvals.length) { $("appr").className = "appr"; return; }
    var a = approvals[0];
    $("ap-who").textContent = "Claude" + (a.profile && a.profile !== "default" ? " · " + a.profile : "") + (a.project ? " — " + a.project : "");
    $("ap-more").textContent = approvals.length > 1 ? "+" + (approvals.length - 1) + " more" : "";
    $("ap-title").textContent = a.title;
    $("ap-desc").textContent = a.description || "";
    $("ap-always").className = "ap-btn always" + (a.always ? " on" : "");
    $("ap-always-l").textContent = a.always || "";
    apHint();
    $("ap-detail").textContent = a.detail || "";
    if (had !== a.id) $("ap-detail").scrollTop = 0;
    $("appr").className = "appr on";
    hideBig();
    wake();
    var total = Math.max(1, a.expires - a.created);
    function bar() {
      var left = Math.max(0, a.expires - pcNow() / 1000);
      if (!document.hidden) $("ap-bar").style.transform = "scaleX(" + Math.min(1, left / total).toFixed(3) + ")";
      if (!left) showApprovals(approvals.slice(1));
    }
    apTimer = setInterval(bar, 1000); bar();
  }
  /* the hint under Allow / Deny; with the hub gone it says the answer can't reach Claude yet */
  function apHint() {
    var a = approvals[0];
    if (!a) return;
    ["ap-deny", "ap-always", "ap-allow"].forEach(function (id) { $(id).disabled = !linkUp || !!apSending; });
    $("ap-hint").className = "ap-hint" + (!linkUp ? " problem" : "");
    $("ap-hint").textContent = !linkUp ? "Your answer can't reach Claude while the hub reconnects."
      : apSending ? "Sending answer…" : a.always ? "Always = allow " + a.always + " from now on, without asking. Or say “Hey Jarvis, always allow”."
      : "or say “Hey Jarvis, allow” / “deny”";
  }
  function decide(d) {
    if (!approvals.length || apSending || !linkUp) return;
    var a = apSending = approvals[0];
    apHint();
    post("/api/approval/" + encodeURIComponent(a.id) + "/" + d).then(function (r) {
      if (approvals[0] !== a) return;
      if (!r.ok) toast("That request is no longer waiting for an answer.");
      showApprovals(approvals.slice(1));
    }).catch(noPc).then(function () {
      if (apSending === a) { apSending = null; apHint(); }
    });
  }
  $("ap-allow").addEventListener("click", function () { decide("allow"); });
  $("ap-deny").addEventListener("click", function () { decide("deny"); });
  $("ap-always").addEventListener("click", function () { decide("always"); });

  /* a fact Jarvis learned by himself (hub learn.py): Keep / Skip. Hidden after 2 min (burn-in); comes back with
     the next one or a reload. The list also lives in /admin → Jarvis → Memory. */
  var learned = [], lnTimer = null, lnSending = null;
  function showLearned(items) {
    learned = items || [];
    clearTimeout(lnTimer);
    if (!learned.length) { $("learn").className = "learn"; return; }
    $("ln-text").textContent = learned[0].text;
    $("ln-more").textContent = learned.length > 1 ? "+" + (learned.length - 1) + " more" : "";
    $("learn").className = "learn on";
    lnTimer = setTimeout(function () { $("learn").className = "learn"; }, 120000);
  }
  function decideLearned(d) {
    if (!learned.length) return;
    if (lnSending || !linkUp) { if (!linkUp) noPc(); return; }
    var fact = lnSending = learned[0];
    $("ln-keep").disabled = $("ln-skip").disabled = true;
    post("/api/learned/" + encodeURIComponent(fact.id) + "/" + d).then(function (r) {
      if (learned[0] !== fact) return;
      if (!r.ok) toast("That fact is no longer waiting for review.");
      showLearned(learned.slice(1));
    }).catch(noPc).then(function () {
      lnSending = null; $("ln-keep").disabled = $("ln-skip").disabled = false;
    });
  }
  $("ln-keep").addEventListener("click", function () { decideLearned("keep"); });
  $("ln-skip").addEventListener("click", function () { decideLearned("skip"); });

  /* AI usage (5-hour / weekly) per account: Claude Code profiles, Codex (hub/aitools/quota.py, Check for AI) */
  function untilText(ms) {
    if (!ms) return "";
    var m = Math.max(0, Math.round((ms - pcNow()) / 60000));
    if (m < 60) return m + "m";
    if (m < 48 * 60) return Math.floor(m / 60) + "h" + (m % 60 ? " " + (m % 60) + "m" : "");
    return Math.round(m / 1440) + "d";
  }
  var quotaData = [];
  function renderQuota() {
    var html = "";
    quotaData.forEach(function (p) {
      if (!p.limits || !p.limits.length) {
        html += '<div class="q err' + (p.error ? "" : " note") + '"><span class="qn">' + esc(p.profile) + '</span><span class="qe">' + esc(p.error || p.note || "") + "</span></div>";
        return;
      }
      html += '<div class="q"><span class="qn">' + esc(p.profile) + "</span>";
      p.limits.slice(0, 2).forEach(function (l) {
        /* 2026-12-07 (user): amber from 50 %, red from 75 % of the limit */
        var pct = Math.round(l.pct), cls = pct >= 75 ? " hot" : pct >= 50 ? " warm" : "";
        html += '<span class="ql' + cls + '"><span class="qk">' + esc(l.label) + '</span><span class="qb"><b style="width:' + Math.min(100, pct) + '%"></b></span>' +
          '<span class="qv">' + pct + '%</span><span class="qr">' + untilText(l.resets) + "</span></span>";
      });
      html += "</div>";
    });
    $("quota").innerHTML = html;
    quotaKey = "";
    renderAI();   /* the usage rows take room from the session cards */
    fitQuota();
  }
  /* Buttons off: Claude usage has the right column. Biggest size that shows every profile (2026-12-07, user: "if I
     have more it will fit all of them"): big two-line rows → smaller two-line → one line each → app chips hidden →
     smallest one-line. Re-fit only when the room or the rows change (quotaKey). */
  var QUOTA_FITS = ["", "q-m", "q-s", "q-s", "q-s q-xs"], quotaKey = "";
  function fitQuota() {
    var q = $("quota"), side = $("side"), apps = $("apps");
    if (!document.body.classList.contains("nobtn")) {
      if (q.className) q.className = "";
      quotaKey = "";
      return;
    }
    if (document.hidden) return;
    var key = side.clientWidth + "x" + side.clientHeight + "|" + $("media").className + "|" + $("pc").className + "|" +
      q.childNodes.length + "|" + apps.childNodes.length;
    if (key === quotaKey) return;
    quotaKey = key;
    for (var i = 0; i < QUOTA_FITS.length; i++) {
      q.className = QUOTA_FITS[i];
      apps.style.display = i >= 3 ? "none" : "";
      if (q.scrollHeight <= q.clientHeight + 1) break;
    }
  }
  setInterval(function () { if (!document.hidden && quotaData.length) renderQuota(); }, 60000);

  /* Now playing on the PC */
  var media = null;
  function renderMedia(m) {
    media = m;
    if (!RO) queueResize();
    if (!m) { $("media").className = "media hidden"; fitQuota(); return; }
    $("media").className = "media" + (m.playing ? "" : " paused");
    fitQuota();
    $("md-title").textContent = m.title;
    $("md-sub").textContent = (m.artist ? m.artist + " · " : "") + m.app;
    $("md-play").innerHTML = svg(m.playing ? "pause" : "play");
    $("md-play").setAttribute("aria-label", m.playing ? "Pause" : "Play");
    $("md-prev").innerHTML = svg("prev"); $("md-prev").className = "md-btn" + (m.prev ? "" : " off"); $("md-prev").disabled = !m.prev;
    $("md-next").innerHTML = svg("next"); $("md-next").className = "md-btn" + (m.next ? "" : " off"); $("md-next").disabled = !m.next;
  }
  function mediaCmd(c) {
    post("/api/media/" + c).then(function (r) { if (r && r.ok === false) toast("The PC player didn't answer"); }, noPc);
  }
  $("md-play").addEventListener("click", function () { mediaCmd("toggle"); });
  $("md-prev").addEventListener("click", function () { mediaCmd("prev"); });
  $("md-next").addEventListener("click", function () { mediaCmd("next"); });

  /* On air: an app uses the PC mic / camera (renderOnair, below) */
  /* ---------------------------------------------------------------- soundboard (Safi's sounds -> Discord) */
  var sb = { list: [], playing: [], krispOff: false, note: "", timer: null, closeTimer: null };
  function fmtMs(ms) { var s = Math.round(ms / 1000); return Math.floor(s / 60) + ":" + ("0" + s % 60).slice(-2); }
  function sbPlaying(id) {
    for (var i = 0; i < sb.playing.length; i++) if (sb.playing[i].id === id) return sb.playing[i];
    return null;
  }
  function sbOpen() { return panelKind === "sounds" && $("panel").className === "panel on"; }
  function sbStatus() {
    var el = $("sb-status");
    if (!el) return;
    el.className = "sb-status" + (sb.note || sb.error ? " warn" : "");
    el.textContent = !linkUp ? "Sound controls will be available when the PC hub reconnects." : sb.loading ? "Loading sounds…"
      : sb.error ? "Couldn't refresh the sounds · retrying…" : sb.note ? sb.note
      : sb.krispOff ? "Discord noise suppression is off until the sound ends"
      : sb.playing.length || !sb.list.length ? "" : 'Tap a sound, or say "Hey Jarvis, play sound 2"';
  }
  function sbTick() {
    if (!sbOpen() || document.hidden) return;
    var now = pcNow(), any = false;
    Array.prototype.forEach.call(document.querySelectorAll(".snd"), function (el) {
      var p = sbPlaying(el.getAttribute("data-id")), bar = el.querySelector(".snd-bar b");
      el.className = "snd" + (p ? " on" : "");
      if (p) {
        any = true;
        bar.style.width = Math.min(100, (now - p.started) / Math.max(1, p.ms) * 100) + "%";
        el.querySelector(".snd-t").textContent = fmtMs(Math.max(0, p.ms - (now - p.started)));
      } else {
        bar.style.width = "0";
        el.querySelector(".snd-t").textContent = fmtMs(+el.getAttribute("data-ms"));
      }
    });
    var st = $("sb-stop");     /* one button: Stop while a sound plays, Close when nothing does */
    if (st && st._any !== any) { st._any = any; st.className = "pbtn" + (any ? " no" : ""); st.innerHTML = svg(any ? "stop" : "close") + (any ? "Stop" : "Close"); }
    if (!any && sb.timer) { clearInterval(sb.timer); sb.timer = null; }
  }
  function sbKeepOpen() {   /* closes by itself after 3 min without a tap (AMOLED) */
    clearTimeout(sb.closeTimer);
    sb.closeTimer = setTimeout(function () { if (sbOpen() && !sb.playing.length) closePanel(); }, 180000);
  }
  function showSounds(m, refresh) {
    if (m.sounds) sb.list = m.sounds;
    var html = '<div class="sb-grid">';
    if (!sb.list.length) html = '<div class="sb-empty">No sounds yet. The soundboard plays the sounds of Safi (a mic app for Windows): add sounds in Safi → Soundboard.';
    sb.list.forEach(function (s, i) {        /* the number = what to say: "Hey Jarvis, play sound 3" */
      html += '<button type="button" class="snd" data-id="' + esc(s.id) + '" data-ms="' + (+s.ms || 0) + '">' +
        '<span class="snd-n" dir="auto">' + esc(s.name) + '</span><span class="snd-t"></span><span class="snd-no">' + (i + 1) + '</span>' +
        '<span class="snd-bar"><b></b></span></button>';
    });
    html += '</div><div id="sb-status" class="sb-status"></div>';
    var scroll = refresh ? $("panel-body").scrollTop : 0;
    openPanel("Soundboard", html, '<button type="button" class="pbtn" id="sb-stop">Close</button>');
    panelKind = "sounds";
    $("panel-body").className = "panel-body sb-body";
    $("panel-body").scrollTop = scroll;
    Array.prototype.forEach.call($("panel-body").querySelectorAll(".snd"), function (el) {
      el.addEventListener("click", function () {
        var id = el.getAttribute("data-id");
        if (el.disabled) return;
        el.disabled = true;
        sbKeepOpen();
        el.className = "snd press";
        post("/api/sound/" + encodeURIComponent(id)).then(function (r) {
          if (!r.ok) toast(r.text || "Couldn't play");
        }).catch(noPc).then(function () { el.disabled = false; sbTick(); });
      });
    });
    $("sb-stop").addEventListener("click", function () {
      if (!sb.playing.length) { closePanel(); return; }
      sbKeepOpen(); post("/api/sounds/stop").catch(noPc);
    });
    sbStatus(); sbTick(); sbKeepOpen();
    if (sb.playing.length && !sb.timer) sb.timer = setInterval(sbTick, 250);
  }
  function onSounds(m) {
    sb.playing = m.playing || []; sb.krispOff = !!m.krisp_off; sb.note = m.note || "";
    if (!sbOpen()) return;
    sbStatus(); sbTick();
    if (sb.playing.length && !sb.timer) sb.timer = setInterval(sbTick, 250);
  }
  function refreshSounds() {
    if (!sbOpen() || !linkUp || sb.loading) return;
    sb.loading = true; sb.error = false; sbStatus();
    requestJson("/api/sounds", 6000).then(function (m) {
      sb.loading = false;
      if (!sbOpen() || !linkUp) return;
      onSounds(m); showSounds(m, true);
    }).catch(function () {
      sb.loading = false; sb.error = true; sbStatus();
      if (sbOpen() && linkUp) setTimeout(refreshSounds, 10000);
    });
  }

  function renderOnair(m) {
    var apps = [], what = [];
    /* Discord in a call: its own badge (Mic on / Muted, from its tray icon), so it leaves the "On air" list */
    var d = m.discord, dmic = $("dmic");
    dmic.className = "dmic" + (d ? " " + d : "");
    dmic.innerHTML = d === "muted" ? svg("micoff") + "Muted" : d === "live" ? svg("mic") + "Mic on" : "";
    var mic = (m.mic || []).filter(function (a) { return !(d && /discord/i.test(a)); });
    if (m.cam && m.cam.length) { what.push("camera"); apps = apps.concat(m.cam); }
    if (mic.length) { what.push("mic"); apps = apps.concat(mic); }
    var uniq = apps.filter(function (a, i) { return apps.indexOf(a) === i; });
    $("onair").innerHTML = what.length ? "<i></i>On air · " + esc(uniq.slice(0, 2).join(", ")) : "";
  }

  /* PC sound out of the phone speaker: mono int16 PCM frames (20 ms) over /ws/pcaudio, played back to back.
     Adaptive jitter buffer (2026-12-09, user: "sometimes the sound from the phone gets glitchy"; it was a fixed 80 ms
     that a busy hub, Wi-Fi or a slow page kept running dry): it starts 150 ms ahead; each time it runs dry it
     rebuffers 60 ms deeper (up to 400 ms); after 30 s without a gap it eases back 20 ms. A restart fades in (no click);
     running far ahead (the two clocks drift) drops a 20 ms frame instead of jumping. A pause in the PC sound
     (loopback sends nothing during silence) is not a gap. */
  var PCA_MIN = 0.15, PCA_MAX = 0.4;
  var pca = { want: false, ws: null, rate: 48000, next: 0, gain: null, muted: false, target: PCA_MIN, calm: 0 };
  function pcaConnect() {
    if (!pca.want || pca.ws || !linkUp) return;      /* the hub's "pcaudio" message on reconnect tries again */
    var c = ctx();
    if (!pca.gain) { pca.gain = c.createGain(); pca.gain.connect(c.destination); }
    pca.gain.gain.value = pca.muted ? 0 : 1;
    pca.next = 0;
    var w = socket("/ws/pcaudio");
    w.binaryType = "arraybuffer";
    pca.ws = w;
    w.onmessage = function (e) {
      if (pca.ws !== w || typeof e.data === "string") return;
      var i16 = new Int16Array(e.data), n = i16.length;
      if (!n) return;
      var now = c.currentTime, ahead = pca.next - now, fresh = false;
      if (ahead < 0.01) {                                  /* ran dry, first frame, or sound after a pause */
        if (pca.next && ahead > -0.5) pca.target = Math.min(PCA_MAX, pca.target + 0.06);   /* a real gap */
        pca.next = now + pca.target; pca.calm = now; fresh = true;
      } else if (ahead > pca.target + 0.2) {
        return;                                            /* too far ahead: skip 20 ms to catch up */
      } else if (now - pca.calm > 30) {
        pca.target = Math.max(PCA_MIN, pca.target - 0.02); pca.calm = now;
      }
      var b = c.createBuffer(1, n, pca.rate), ch = b.getChannelData(0);
      for (var i = 0; i < n; i++) ch[i] = i16[i] / 32768;
      if (fresh) { var f = Math.min(n, 192); for (var k = 0; k < f; k++) ch[k] *= k / f; }   /* 4 ms fade-in */
      var s = c.createBufferSource();
      s.buffer = b; s.connect(pca.gain);
      s.start(pca.next);
      pca.next += b.duration;
    };
    w.onclose = function () { if (pca.ws !== w) return; pca.ws = null; if (pca.want) setTimeout(pcaConnect, 1500); };
    w.onerror = function () { try { w.close(); } catch (e) {} };
  }
  function setPcAudio(m) {
    pca.want = !!m.on; pca.rate = m.rate || 48000;
    $("pcaud").textContent = pca.want ? (!linkUp ? "PC sound paused" : pca.muted ? "Muted" : "PC sound") : "";
    $("pcaud").hidden = !pca.want;
    if (pca.want && linkUp) { if (audioCtx && audioCtx.state === "suspended") audioCtx.resume(); pcaConnect(); }
    else if (pca.ws) { var w = pca.ws; pca.ws = null; try { w.close(); } catch (e) {} }
  }
  $("pcaud").addEventListener("click", function () { post("/api/pcaudio/off").catch(noPc); });

  /* ------------------------------------------------------------ link to the hub (/ws/ui)
     The panel reaches the hub at location.host (adb reverse over USB, or the Wi-Fi adb fallback). What can go wrong
     and what happens then:
     - hub restart / USB unplug: the socket closes → retry after 1 s, 2 s, 4 s, 8 s, then every 10 s (backoff()).
     - Wi-Fi drop / a socket that never opens: an attempt that isn't open after 8 s is dropped and retried.
     - a dead socket that never closes (phone slept, link gone): two failed /api/state polls drop it.
     - screen back on / tab unfrozen / page back from cache / network back: try again at once (onVisible).
     - down for 3 s+: the offline banner (#offline) says so, the stale parts grey out; it goes away by itself.
     - back: the hub sends its full state on connect; the buttons are re-read and the mic / camera / PC sound
       sockets reconnect from the hub's reconnect snapshot (settings / pcaudio / webcam). Only one /ws/ui attempt is ever pending. */
  var ws = null, offline = false, offlineTimer = null, linkUp = false, everUp = false;
  var retryN = 0, retryTimer = null, openTimer = null, pollFails = 0, polling = false;
  var lastResume = -Infinity, hiddenAt = null, powerTimer;
  var OFFLINE_TEXT = "Jarvis is offline until the PC hub is back";

  function renderOfflineBar() {
    var bar = $("offline");
    if (!offline) { if (!bar.hidden) bar.hidden = true; return; }
    bar.hidden = false;
    var text = ws ? "Connecting…" : "Retrying…";
    if ($("offline-sub").textContent !== text) $("offline-sub").textContent = text;
  }
  $("offline-ico").innerHTML = svg("offline");
  $("offline-retry").addEventListener("click", function () { retryNow(true); pollState(); });

  /* link down for 3 s+ (not just a quick hub restart): say so, grey out the stale data */
  function setLink(on) {
    $("link").className = "link " + (on ? "on" : "off");
    linkUp = on;
    if (on) {
      var again = everUp;
      everUp = true;
      clearTimeout(offlineTimer); offlineTimer = null;
      $("link-t").textContent = "";
      if (offline) {
        offline = false;
        document.body.classList.remove("offline");
        panelMood();
        if ($("heard").textContent === OFFLINE_TEXT) { setReply(""); setVoice(voiceState); }
      }
      renderOfflineBar();
      if (again) { showApprovals([]); showLearned([]); resync(); }
      else if (btnStatus === "error") loadButtons();
      return;
    }
    apHint(); sbStatus();
    if (panelKind === "confirm") { dismissPanel(); toast("The connection changed. Ask Jarvis again to confirm."); }
    if (offline || offlineTimer) return;   /* retries must not restart the grace timer */
    offlineTimer = setTimeout(function () {
      offlineTimer = null;
      offline = true;
      document.body.classList.add("offline");
      panelMood();
      $("link-t").textContent = "";
      $("heard").textContent = OFFLINE_TEXT;
      finishReply();
      setReply("");
      setScreenLook(false);
      renderAI();
      hideBig();
      apHint();
      if (!allButtons.length) renderGridMsg();
      if (camWanted) $("cam-status").textContent = "Webcam paused · reconnecting to the PC…";
      renderOfflineBar();
    }, 3000);
  }
  /* after a reconnect: what the hub doesn't re-send by itself */
  function resync() {
    loadButtons();
    refreshSounds();
    if (reportedIdle) reportIdle(true, true);
    /* The reconnect snapshot only includes a webcam message when the hub's camera is on. */
    camSeen = false;
    clearTimeout(camResetTimer);
    if (camWanted) camResetTimer = setTimeout(function () { if (linkUp && !camSeen) stopCam(); }, 4000);
  }
  function recoverMic() {
    if (!micWanted) return;
    if (!micStream) startMic();
    else if (!micWs || micWs.readyState > 1) {
      if (micProc) connectMic(); else if (canRecord()) connectMicWebm();
    }
  }

  function connect() {
    clearTimeout(retryTimer); retryTimer = null;
    if (ws) return;                             /* one attempt at a time: open or opening */
    var sock;
    try { sock = socket("/ws/ui"); }
    catch (e) { setLink(false); scheduleRetry(); return; }
    ws = sock;
    clearTimeout(openTimer);
    openTimer = setTimeout(function () { if (!linkUp) linkDown(sock); }, 8000);
    sock.onopen = function () { if (ws === sock && window.sanadTryFullscreen) window.sanadTryFullscreen(); };
    sock.onmessage = function (e) {
      if (ws === sock) onUiMessage(e.data);
    };
    sock.onclose = function () { linkDown(sock); };
    sock.onerror = function () { linkDown(sock); };
    renderOfflineBar();
  }
  /* the socket is gone (closed, failed, timed out or found dead): forget it and plan the next try */
  function linkDown(sock, immediate) {
    if (!sock || sock !== ws) return;           /* an older socket closing late */
    sock.onopen = sock.onmessage = sock.onclose = sock.onerror = null;
    try { sock.close(); } catch (e) {}
    ws = null;
    clearTimeout(openTimer);
    setLink(false);
    clearTimeout(btnTimer);
    disconnectMic(); disconnectCam();
    if (pca.ws) { var audio = pca.ws; pca.ws = null; audio.close(); }
    setPcAudio({ on: pca.want, rate: pca.rate });
    stopAudio(); setTalking(0);
    if (immediate) connect(); else scheduleRetry();
  }
  function scheduleRetry() {
    clearTimeout(retryTimer);
    var ms = backoff(retryN++);
    retryTimer = setTimeout(connect, ms);
    renderOfflineBar();
  }
  function retryNow(replace) {
    if (Date.now() - lastResume < 1000) return;
    lastResume = Date.now();
    if (replace && ws) linkDown(ws, true);
    else if (!ws) connect();
  }

  function onUiMessage(data) {
    var m;
    try { m = JSON.parse(data); } catch (e) { return; }   /* never let one bad message stop the panel */
    if (!m || typeof m !== "object") return;
    try { handleUi(m); } catch (e) { if (window.console) console.error("ui message", m.type, e); }
  }
  function handleUi(m) {
    if (m.type === "state") {
      if (!linkUp && Array.isArray(m.sessions)) {
        clearTimeout(openTimer);
        retryN = pollFails = 0;
        setLink(true);
      }
      onState(m);
    }
    else if (m.type === "toast") {
      wake();
      if ($("big-a").className.indexOf("wait") >= 0) hideBig();
      if (m.route) { finishReply(); setReply(m.text, m.source || m.route); keepExchange(); }
      toast(m.text);
    }
    else if (m.type === "voice") setVoice(m.state);
    else if (m.type === "heard") {
      wake(); $("heard").textContent = (m.dictation ? "Typed: " : "") + "“" + m.text + "”"; setReply(""); keepExchange();
      if (!m.dictation) { startReply(); bigQ = m.text; showBig(bigQ, null); }
    }
    else if (m.type === "reply") {
      wake();
      var text = m.text || "";
      var failed = !text || /^(Screen look failed|Sorry, I didn't catch)/i.test(text);
      setReply(text || "No reply received. Try asking again.", m.source || m.route, failed);
      if (text) showBig(bigQ, text, failed);
      else hideBig();
      if (!m.partial) { finishReply(); bigQ = ""; }
      keepExchange();
    }
    else if (m.type === "screen_look") setScreenLook(m.active);
    else if (m.type === "audio") playAudio(m.data);
    else if (m.type === "audio_stop") { stopAudio(); hideBig(); setTalking(0); if (waitingForReply) { finishReply(); setReply(""); } }
    else if (m.type === "talking") setTalking(+m.ms || 0);
    else if (m.type === "files") showFiles(m);
    else if (m.type === "confirm") showConfirm(m);
    else if (m.type === "confirm_done") { if (panelConfirmId === m.id) dismissPanel(); }
    else if (m.type === "agent_result") openPanel(m.who + " answered", esc(m.text));
    else if (m.type === "buttons") loadButtons();
    else if (m.type === "button_states") setButtonStates(m.states || {});
    else if (m.type === "vars") { hubVars = m.vars || {}; updateVars(); }
    else if (m.type === "open_folder") {           /* "Hey Jarvis, <folder's phrase>" */
      var fp = findPath(rootButtons, m.id);
      if (fp) { wake(); openFolder(fp.concat([m.id])); }
    }
    else if (m.type === "settings") {
      var oldMotion = saverCfg.motion;
      saverCfg = m.screensaver || saverCfg; gifs = m.gifs || []; replyMode = m.reply_display || "big"; if (replyMode !== "big") hideBig();
      if (saverOn && oldMotion !== saverCfg.motion) {
        $("saver").classList.toggle("dvd", saverCfg.motion === "bounce");
        $("sclock").style.transform = "";
        if (saverCfg.motion === "bounce") startBounce();
      }
      setButtonsShown(!(m.phone_ui && m.phone_ui.buttons === false));
      pcOn = !!(m.phone_ui && m.phone_ui.pc_stats === true);
      if (!pcOn) { pcSeen = 0; $("pc").className = "pc hidden"; }
      if (!RO) queueResize();
      if (m.prayer) prayerCfg = m.prayer;
      timers = m.timers || []; rems = m.reminders || []; tickTimers();
      if (m.night) setNight(m.night);
      if (m.mic === "pc") { stopMic(); if (micError) { micError = ""; setVoice(voiceState); } }
      else { micWanted = true; recoverMic(); }     /* older hubs send no "mic": phone */
    }
    else if (m.type === "night") setNight(m);
    else if (m.type === "mic_restart") {
      /* the hub got no audio for a while: new socket = new recorder (or ask for the mic again) */
      if (!micStream) startMic();
      else if (micWs) { try { micWs.close(); } catch (e) {} }   /* its onclose reconnects (micWanted) */
    }
    else if (m.type === "prayer") showPrayer(m);
    else if (m.type === "prayer_done") hidePrayer();
    else if (m.type === "pc") onPc(m);
    else if (m.type === "pc_alert") showPcAlert(m);
    else if (m.type === "approvals") showApprovals(m.items);
    else if (m.type === "learned") { if ((m.items || []).length > learned.length) wake(); showLearned(m.items); }
    else if (m.type === "power") {
      openPanel((m.kind === "restart" ? "Restarting" : "Shutting down") + " the PC in " + m.seconds + " s",
        "Say “cancel” or tap Cancel to keep it on.", '<button type="button" class="pbtn no" id="pw-cancel">Cancel</button>');
      panelKind = "power";
      clearTimeout(powerTimer);
      powerTimer = setTimeout(function () { if (panelKind === "power") dismissPanel(); }, (+m.seconds || 0) * 1000 + 1000);
      var cancel = $("pw-cancel");
      cancel.addEventListener("click", function () {
        cancel.disabled = true;
        post("/api/power/abort").then(function (r) {
          if (panelKind === "power" && $("pw-cancel") === cancel) dismissPanel();
          toast(r.text || "Cancelled");
        }, function (err) { cancel.disabled = false; noPc(err); });
      });
    }
    else if (m.type === "power_done") { if (panelKind === "power") dismissPanel(); }
    else if (m.type === "pcaudio") setPcAudio(m);
    else if (m.type === "pcaudio_mute") {
      pca.muted = !pca.muted;
        if (pca.want) $("pcaud").textContent = pca.muted ? "Muted" : "PC sound";
      if (pca.gain) pca.gain.gain.value = pca.muted ? 0 : 1;
      setPcAudio({ on: pca.want, rate: pca.rate });
    }
    else if (m.type === "quota") { quotaData = m.profiles || []; renderQuota(); }
    else if (m.type === "media") renderMedia(m.media);
    else if (m.type === "onair") renderOnair(m);
    else if (m.type === "soundboard") { onSounds(m); showSounds(m); }
    else if (m.type === "sounds") onSounds(m);
    else if (m.type === "saver_now") showSaver(15);
    else if (m.type === "webcam") { if (m.on) startCam(m); else stopCam(); }
    else if (m.type === "reload") location.reload();
  }

  /* /api/state every 20 s: the PC clock, a voice state we missed, and a check that the hub is still there */
  function pollState() {
    if (polling || document.hidden) return;
    polling = true;
    var t0 = Date.now();
    var polledSocket = ws;
    requestJson("/api/state", 6000).then(function (s) {
      pollFails = 0;
      var t1 = Date.now();
      if (s.now_ms && t1 - t0 < 2000) {            /* PC time at the midpoint of the request */
        var was = clockSkew;
        clockSkew = s.now_ms - (t0 + t1) / 2;
        if (Math.abs(clockSkew - was) > 1000) { tick(); tickTimers(); }
      }
      /* self-heal: if a voice-state message was missed (page opened while the hub was starting) */
      var want = s.voice_enabled === false ? "off" : s.voice;
      if (linkUp && want && want !== voiceState && voiceState !== "recording" && voiceState !== "thinking") setVoice(want);
      /* the AI list never came (or failed): this answer carries it too */
      if (linkUp && aiStatus !== "ready" && Array.isArray(s.sessions)) onState({ sessions: s.sessions, apps: s.apps || [] });
      if (!ws) retryNow();
    }, function () {
      if (linkUp && ws === polledSocket && ++pollFails >= 2) linkDown(ws);
    }).then(function () { polling = false; }, function () { polling = false; });
  }
  function ping(sock) { if (sock && sock.readyState === 1) { try { sock.send("ping"); } catch (e) {} } }
  setInterval(function () {
    ping(ws); ping(pca.ws); pollState();
  }, 20000);

  /* screen back on, a frozen tab resumed, the page back from the cache, the network back: check the link now */
  function onVisible(e) {
    setRest();
    if (document.hidden) {
      hiddenAt = Date.now();
      disconnectMic();
      $("saver-vid").pause();
      cancelAnimationFrame(bounceFrame);
      return;
    }
    var resumed = hiddenAt !== null || e && (e.persisted || e.type === "resume" || e.type === "online");
    hiddenAt = null;
    if (resumed) retryNow(true); else retryNow(false);
    if (linkUp) recoverMic();
    tick(); tickTimers(); tickSessionAges(); queueResize();
    if (saverOn) {
      tickSaverClock();
      if (saverCfg.motion === "bounce") startBounce();
      var video = $("saver-vid");
      if (video.hasAttribute("src")) { var play = video.play(); if (play) play.catch(function () {}); }
    }
    pollState();
  }
  document.addEventListener("visibilitychange", onVisible);
  document.addEventListener("resume", onVisible);            /* Chrome's page lifecycle: the tab was frozen */
  window.addEventListener("pageshow", function (e) { if (e.persisted) onVisible(); });
  window.addEventListener("online", onVisible);

  /* one 1 s heartbeat for everything that counts seconds; it sleeps while the screen is off */
  var slowTick = 0;
  setInterval(function () {
    if (document.hidden) return;
    if (++slowTick >= 15 || timerRunning()) { slowTick = 0; tickTimers(); }
    if (varEls.length && !document.body.classList.contains("rest") && (timerRunning() || !slowTick)) updateVars();
  }, 1000);

  /* the sky (2026-12-05): the same Cloud pattern as the Windows app (admin/17-look.js skyPattern), laid out once per
     screen size from a fixed seed, then copied one screen to the right so style.css can slide it left forever.
     Plain ES2017 (tests/test_source.py).
     2026-12-08 (user: "in the middle there is no cloud pattern"): the J6 is only 740x360 CSS px, so the board's
     170x150 cells gave a 4x3 grid (~10 clouds) and one gap left a bare patch sliding through the middle. The phone
     uses ~110x95 cells (7x4, ~24 clouds) and a gap never touches another gap. */
  function skyPattern() {
    var track = $("sky-track");
    if (!track) return;
    var w = window.innerWidth, h = window.innerHeight, seed = 7;
    function rnd() { seed = (seed * 16807) % 2147483647; return (seed - 1) / 2147483646; }
    var cols = Math.max(5, Math.round(w / 110)), rows = Math.max(3, Math.round(h / 95));
    var cw = w / cols, rh = h / rows, one = [], gap = {};
    for (var r = 0; r < rows; r++) for (var c = 0; c < cols; c++) {
      if (rnd() < 0.15 && !gap[(r - 1) + "," + c] && !gap[r + "," + (c - 1)]) { gap[r + "," + c] = 1; continue; }
      var size = Math.round(24 + rnd() * rnd() * 52), pop = rnd() < 0.11;
      one.push({ x: c * cw + rnd() * Math.max(0, cw - size), y: r * rh + rnd() * Math.max(0, rh - size), size: size,
        pop: pop, op: pop ? 0.55 + rnd() * 0.2 : 0.12 + rnd() * 0.12, dur: 5 + rnd() * 5, delay: -rnd() * 10 });
    }
    function svg(k, dx) {
      return '<svg class="sky-c' + (k.pop ? " pop" : "") + '" viewBox="0 0 64 64" width="' + k.size + '" height="' + k.size +
        '" style="left:' + (k.x + dx).toFixed(0) + "px;top:" + k.y.toFixed(0) + "px;opacity:" + k.op.toFixed(2) +
        ";animation-duration:" + k.dur.toFixed(1) + "s;animation-delay:" + k.delay.toFixed(1) + 's">' +
        '<use class="bl" href="#sky-blob"/>' + (k.pop ? '<use class="hp" href="#sky-happy"/>' : '<use class="ey" href="#sky-eyes"/>') + "</svg>";
    }
    track.innerHTML = one.map(function (k) { return svg(k, 0); }).join("") + one.map(function (k) { return svg(k, w); }).join("");
  }
  skyPattern();
  var skyResize = 0;
  window.addEventListener("resize", function () { clearTimeout(skyResize); skyResize = setTimeout(skyPattern, 300); });

  loadButtons();
  setLink(false);  /* not linked yet: if the first try hangs, the offline banner still comes after 3 s */
  aiLoadTimer = setTimeout(function () { aiStatus = "error"; renderAI(); }, 5000);
  setRest();
  connect();       /* the hub's "settings" message (sent on connect) starts the phone mic, or not with a PC mic */
  pollState();
})();
