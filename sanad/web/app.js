/* Sanad (سند) phone UI. Must run on Chrome 64: no ?. / ??, no modules, no Object.fromEntries. */
(function () {
  "use strict";

  var SLEEP_AFTER_MS = 10 * 60 * 1000;
  var SHIFT_EVERY_MS = 60 * 1000;

  var ICONS = window.SANAD_ICONS || {};   /* icons.js */

  var STATE_LABEL = { working: "Working", waiting: "Waiting for input", done: "Done", idle: "Idle" };
  var STATE_ORDER = { waiting: 0, working: 1, done: 2, idle: 3 };

  function $(id) { return document.getElementById(id); }
  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"]/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c];
    });
  }
  function svg(name) {
    return '<svg viewBox="0 0 24 24">' + (ICONS[name] || ICONS.dot) + "</svg>";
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
  /* body.rest = an overlay covers the whole panel (screensaver, dim, night): the background pattern stops moving
     (style.css), so the J6's GPU only draws what is seen */
  function setRest() {
    var rest = saverOn || $("sleep").className === "on" || nightOn;
    if (document.body.classList.contains("rest") !== rest) document.body.classList.toggle("rest", rest);
  }

  /* idle (screensaver / dimmed) -> the hub lowers the screen brightness a little; active -> back to normal */
  var reportedIdle = false;
  function reportIdle(idle) {
    if (idle === reportedIdle) return;
    reportedIdle = idle;
    try {
      fetch("/api/phone/idle", { method: "POST", headers: { "Content-Type": "application/json" },
                                 body: JSON.stringify({ idle: idle }) }).catch(function () {});
    } catch (e) {}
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
    var x = Math.random() * Math.max(0, saver.clientWidth - clock.offsetWidth);
    var y = Math.random() * Math.max(0, saver.clientHeight - clock.offsetHeight);
    var vx = (Math.random() < 0.5 ? -1 : 1) * sp, vy = (Math.random() < 0.5 ? -1 : 1) * sp * 0.75;
    function frame(now) {
      if (!saverOn || saverCfg.motion !== "bounce") return;
      var dt = last ? Math.min((now - last) / 1000, 0.1) : 0;
      last = now;
      var w = Math.max(0, saver.clientWidth - clock.offsetWidth);
      var h = Math.max(0, saver.clientHeight - clock.offsetHeight);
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
      img.src = url;
    }
  }
  function nextMedia() { showMedia(gifs[gifIndex++ % gifs.length]); }
  $("saver-vid").addEventListener("ended", function () { if (saverOn) nextMedia(); });

  /* optional clock over the screensaver (saverCfg.clock: off | small | big) */
  var DAYS = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];
  var MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
  function tickSaverClock() {
    if (!saverOn) return;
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
    if (gifs.length) nextMedia();
    saverOn = true;
    setRest();
    tickSaverClock();
    $("sclock").style.transform = "";
    saverUntil = seconds ? Date.now() + seconds * 1000 : 0;
    lastSaverAt = Date.now();
    $("saver").classList.toggle("dvd", saverCfg.motion === "bounce");
    if (saverCfg.motion === "bounce") startBounce();
    clearInterval(driftTimer);
    driftTimer = setInterval(function () {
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
  $("saver").addEventListener("click", wake);

  setInterval(function () {
    var now = Date.now(), idle = now - lastActivity;
    if (nightOn) return;                       /* the night overlay covers everything anyway */
    if (aiBusy()) { wake(); return; }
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
  }, 5000);
  /* the tap that wakes the screensaver or the dimmed screen must not also press the button under it: touchstart
     hides the overlay, so the click that follows would land on the panel. Swallow that one click (capture phase). */
  var swallowClickUntil = 0;
  function userWake() {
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
    /* ±10/±8 CSS px (= ±20/±16 real px on the J6) stays inside #shift's 10-12 px padding; ±4 left the button
       edges on almost the same pixels all day (user saw light burn-in over most of the panel, 2026-11-22) */
    var x = Math.round(Math.random() * 20 - 10), y = Math.round(Math.random() * 16 - 8);
    $("shift").style.transform = "translate(" + x + "px," + y + "px)";
  }, SHIFT_EVERY_MS);

  /* fullscreen needs a user gesture */
  document.addEventListener("click", function goFull() {
    var d = document.documentElement;
    var fn = d.requestFullscreen || d.webkitRequestFullscreen;
    if (fn && !(document.fullscreenElement || document.webkitFullscreenElement)) {
      try { var p = fn.call(d); if (p && p.catch) p.catch(function () {}); } catch (e) {}
    }
  });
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
    var d = new Date(pcNow());
    var h = d.getHours(), m = d.getMinutes();
    $("clock").textContent = (h % 12 || 12) + ":" + (m < 10 ? "0" : "") + m + (h < 12 ? " AM" : " PM");
    $("d-time").textContent = $("clock").textContent;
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
      '<div class="body"><div class="name" dir="auto"><b>' + who + esc(profile) + '</b>' +
      (s.project ? ' · <bdi dir="auto">' + esc(s.project) + '</bdi>' : '') + '</div>' +
      (s.prompt ? '<div class="sub" dir="auto">' + esc(s.prompt) + "</div>" : "") + "</div>" +
      '<div class="state">' + STATE_LABEL[state] + '<time class="ago" title="Since the last session update">' + agoLabel(s.ts) + "</time></div>" +
      "</div>";
  }

  function sessionEmpty() {
    var label = offline ? "PC not reachable · reconnecting…" : aiStatus === "loading" ? "Loading AI sessions…" :
      aiStatus === "error" ? "AI session status unavailable" : "No AI sessions right now";
    return '<div class="empty' + (aiStatus === "error" || offline ? ' problem' : '') + '">' + label + '</div>';
  }
  function updateRestStatus(sessions) {
    var state = !offline && sessions[0] && sessions[0].state;
    ["sc-ai", "d-ai", "n-ai"].forEach(function (id) {
      $(id).textContent = state === "waiting" ? "! Waiting for input" : state === "working" ? "● AI working" :
        state === "done" ? "✓ AI done" : offline ? "PC not reachable" : "";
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
    $("apps").style.display = "none";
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
  setInterval(renderAI, 15000); /* keep the "ago" labels fresh */
  var aiHeight = 0;   /* re-fit when the left column changes (now playing / PC stats shown or hidden) */
  setInterval(function () { if ($("ai").clientHeight !== aiHeight) renderAI(); }, 1000);

  function onState(msg) {
    clearTimeout(aiLoadTimer);
    if (!Array.isArray(msg.sessions)) { aiStatus = "error"; renderAI(); return; }
    aiStatus = "ready";
    var alert = false;
    msg.sessions = msg.sessions || []; msg.apps = msg.apps || [];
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
  var PER_PAGE = 12, rootButtons = [], allButtons = [], folderPath = [], page = 0, pageTimer = null;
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
    setTimeout(function () { page = 0; renderPage(); tiles.className = ""; }, 180);
    clearTimeout(pageTimer);   /* back to the first screen after 2 min */
    if (path.length) pageTimer = setTimeout(function () { openFolder([]); }, 120000);
  }

  /* live values in labels */
  var MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  var DAYS = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];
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
    if (k === "date") return d.getDate() + " " + MONTHS[d.getMonth()];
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
  setInterval(function () { if (varEls.length) updateVars(); }, 1000);

  /* how a tile looks now: its own label / icon / colour, or the "on" look while a two-state button is on */
  function tileLook(b) {
    var on = b.state !== undefined && !!btnStates[b.id], o = (on && b.on) || {};
    var color = o.color || (on ? b.color || "green" : b.color);
    return { on: on, label: o.label || b.label, icon: o.icon || b.icon,
             cls: "btn" + (color ? " tc-" + color : "") + (on ? " lit" : "") + (b.buttons ? " fold" : "") +
                  (b.hold ? " hashold" : "") + (b.back ? " back" : "") };
  }

  function pages() { return Math.max(1, Math.ceil(allButtons.length / PER_PAGE)); }

  function renderPage() {
    var tiles = $("tiles"), n = pages();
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
    var L = window.SANAD_LAYOUT(n > 1 ? PER_PAGE : list.length, tiles.clientWidth, tiles.clientHeight, gapPx(tiles));
    tiles.style.gridTemplateColumns = "repeat(" + L.cols + ", minmax(0, 1fr))";
    tiles.style.gridTemplateRows = "repeat(" + L.rows + ", minmax(0, 1fr))";
    var metrics = window.SANAD_TILE_METRICS(L);
    tiles.style.setProperty("--ico", metrics.icon + "px");
    tiles.style.setProperty("--fs", metrics.label + "px");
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
      if (/\{[a-z_]+\}/.test(look.label || "")) varEls.push([span, look.label]);
      el.addEventListener("click", function () {
        if (swiped) return;
        if (el._held) { el._held = false; return; }       /* the long press already ran */
        press(b, el, false);
      });
      if (b.hold) holdable(b, el);
      tiles.appendChild(el);
    });
    tilesSize = tiles.clientWidth + "x" + tiles.clientHeight;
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
  setInterval(function () {
    var t = $("tiles");
    if (allButtons.length && t.clientWidth && t.clientWidth + "x" + t.clientHeight !== tilesSize) renderPage();
  }, 1000);
  window.addEventListener("resize", function () { if (allButtons.length) renderPage(); });

  function goPage(p) {
    var n = pages();
    if (n < 2) return;
    p = (p + n) % n;
    if (p === page) return;
    var tiles = $("tiles"), dir = p > page ? "out-l" : "out-r";
    tiles.className = dir;
    setTimeout(function () { page = p; renderPage(); tiles.className = ""; }, 180);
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

  function loadButtons() {
    fetch("/api/buttons").then(function (r) { return r.json(); }).then(function (list) {
      rootButtons = list;
      btnStates = {};
      (function walk(l) { l.forEach(function (b) { if (b.state !== undefined) btnStates[b.id] = b.state; if (b.buttons) walk(b.buttons); }); })(list);
      allButtons = levelButtons();      /* stays in the open folder if it still exists */
      renderPage();
    }).catch(function () { setTimeout(loadButtons, 3000); });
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
    $("pc").className = "pc";
    meter("m-cpu", m.cpu, m.cpu + "<small>%</small>", "");
    meter("m-ram", m.ram, m.ram_used + "<small> GB</small>", "of " + m.ram_total + " GB");
    if (m.gpu != null) {
      var hotTemp = m.gpu_temp >= 83;
      meter("m-gpu", hotTemp ? 95 : m.gpu, m.gpu + "<small>%</small>", m.gpu_temp + "°C" + (m.gpu_name ? " · " + m.gpu_name : ""));
      meter("m-vram", m.vram_used / m.vram_total * 100, m.vram_used + "<small> GB</small>", "of " + m.vram_total + " GB");
    }
    $("m-gpu").style.display = $("m-vram").style.display = m.gpu == null ? "none" : "";
  }
  setInterval(function () {   /* hub stopped sending: grey out, then hide */
    if (!pcSeen || !pcOn) return;
    var age = Date.now() - pcSeen;
    if (age > 60000) $("pc").className = "pc hidden";
    else if (age > 12000) $("pc").className = "pc stale";
  }, 5000);

  function press(b, el, hold) {
    if (b.back) { openFolder(folderPath.slice(0, -1)); return; }
    if (b.buttons && !hold) { openFolder(folderPath.concat([b.id])); return; }   /* folders open here, no hub call */
    if (b.buttons) return;
    el.className = el._cls + " pressed";

    fetch("/api/button/" + encodeURIComponent(b.id) + (hold ? "?hold=1" : ""), { method: "POST" })
      .then(function (r) { return r.json(); })
      .then(function (res) {
        el.className = el._cls + " " + (res.ok ? "ok" : "fail");
        if (res.text) toast(res.text);
      })
      .catch(function () { el.className = el._cls + " fail"; toast(NO_PC); })
      .then(function () { setTimeout(function () { el.className = el._cls; }, 600); });
  }
  /* the hub: a two-state button changed (webcam went on, a toggle flipped) → re-draw only those tiles' looks */
  function setButtonStates(states) {
    var changed = false;
    for (var k in states) if (states.hasOwnProperty(k) && !!btnStates[k] !== !!states[k]) changed = true;
    btnStates = states;
    if (changed && allButtons.length) renderPage();
  }

  /* ------------------------------------------------------------ panel (files / confirm / results) */
  var panelConfirmId = null, panelKind = null;
  function openPanel(title, bodyHtml, actionsHtml) {
    panelKind = null;
    $("panel-body").className = "panel-body";
    $("panel-title").textContent = title;
    $("panel-body").innerHTML = bodyHtml;
    $("panel-actions").innerHTML = actionsHtml || "";
    $("panel-close").style.display = "";     /* the soundboard hides it (its Stop button closes too) */
    $("panel").className = "panel on";
    wake();
  }
  function closePanel() {
    $("panel").className = "panel";
    if (panelConfirmId) { post("/api/confirm/" + panelConfirmId + "?ok=0"); panelConfirmId = null; }
  }
  $("panel-close").addEventListener("click", closePanel);

  function post(url, body) {
    return fetch(url, {
      method: "POST",
      headers: body ? { "Content-Type": "application/json" } : {},
      body: body ? JSON.stringify(body) : undefined
    }).then(function (r) { return r.json(); });
  }

  function showFiles(m) {
    if (!m.files.length) { toast("No files found for " + m.query); return; }
    var html = "";
    m.files.forEach(function (f, i) {
      html += '<div class="file" data-i="' + i + '" dir="auto"><b>' + esc(f.name) + "</b><span>" + esc(f.path) + "</span></div>";
    });
    openPanel("Files: " + m.query, html);
    Array.prototype.forEach.call($("panel-body").querySelectorAll(".file"), function (el) {
      el.addEventListener("click", function () {
        var f = m.files[+el.getAttribute("data-i")];
        post("/api/open-file", { path: f.path }).then(function (r) { toast(r.text || "Opened"); });
        $("panel").className = "panel";
      });
    });
  }

  function showConfirm(m) {
    panelConfirmId = m.id;
    openPanel(m.title, esc(m.text),
      '<div class="pbtn no" id="c-no">Cancel</div><div class="pbtn yes" id="c-yes">' + esc(m.ok || "Send") + "</div>");

    $("c-yes").addEventListener("click", function () {
      var id = panelConfirmId; panelConfirmId = null;
      $("panel").className = "panel";
      post("/api/confirm/" + id + "?ok=1");
    });
    $("c-no").addEventListener("click", closePanel);
  }

  /* ------------------------------------------------------------ voice: mic out, audio in */
  var audioCtx = null, micStream = null, micProc = null, micWs = null;
  /* micWanted: Jarvis listens through this phone (hub setting mic = "phone"). With a PC mic the page lets go of
     the phone mic, so Chrome drops its "A site is using your microphone" notification. */
  var micWanted = false, micAsking = false;
  var VOICE_TEXT = { idle: 'Say "Hey Jarvis"', recording: "Listening…", thinking: "Thinking…",
                     dictating: "⌨ Typing what you say… say “stop” to finish",
                     loading: "Starting voice…", off: "Voice off (tap mic)" };
  var voiceState = "loading";

  function ctx() {
    if (!audioCtx) audioCtx = new (window.AudioContext || window.webkitAudioContext)();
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
    var ws = micWs = new WebSocket("ws://" + location.host + "/ws/mic-webm");
    micWs.binaryType = "arraybuffer";
    micWs.onopen = startRecorder;
    micWs.onmessage = function (e) { if (e.data === "restart") startRecorder(); };
    micWs.onclose = function () {
      if (micWs !== ws) return;                 /* stopMic() dropped it */
      stopRecorder(); setTimeout(function () { if (micWs === ws && micWanted) connectMicWebm(); }, 2000);
    };
    micWs.onerror = function () { try { micWs.close(); } catch (e) {} };
  }

  /* background tab: stop sending; visible again: new socket + recorder (fresh header) */
  document.addEventListener("visibilitychange", function () {
    if (!canRecord() || !micWs) return;
    if (document.hidden) stopRecorder();
    else { try { micWs.close(); } catch (e) {} }
  });

  function connectMic() {
    var ws = micWs = new WebSocket("ws://" + location.host + "/ws/mic");
    micWs.binaryType = "arraybuffer";
    micWs.onclose = function () { setTimeout(function () { if (micWs === ws && micWanted) connectMic(); }, 2000); };
    micWs.onerror = function () { try { micWs.close(); } catch (e) {} };
  }

  function stopMic() {
    micWanted = false;
    stopRecorder();
    var ws = micWs; micWs = null;
    if (ws) { try { ws.close(); } catch (e) {} }
    if (micProc) { try { micProc.disconnect(); } catch (e) {} micProc = null; }
    if (micStream) { micStream.getTracks().forEach(function (t) { t.stop(); }); micStream = null; }
  }

  function startMic() {
    micWanted = true;
    if (micStream || micAsking) return;
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) { $("heard").textContent = "No mic API"; return; }
    micAsking = true;
    navigator.mediaDevices.getUserMedia({ audio: true })
      .then(function (stream) {
        micAsking = false;
        if (!micWanted) { stream.getTracks().forEach(function (t) { t.stop(); }); return; }   /* switched to a PC mic meanwhile */
        micStream = stream;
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
        $("heard").textContent = "Mic blocked: " + (err && err.name);
        setTimeout(function () { if (micWanted) startMic(); }, 5000);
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
          : (voiceState === "recording" || voiceState === "dictating") ? "listen"
          : talking ? "talk"
          : voiceState === "thinking" ? "think"
          : (voiceState === "off" || voiceState === "loading") ? "sleep" : "idle";
    $("panel-cloud").setAttribute("class", "cloud m-" + m);
    $("mic").classList.toggle("talking", m === "talk");
  }
  function setVoice(state) {
    voiceState = state;
    var mic = $("mic");
    mic.className = "jv " + state;
    mic.setAttribute("aria-label", state === "dictating" ? "Stop dictation"
      : state === "off" ? "Turn on Jarvis listening" : "Turn off Jarvis listening");
    panelMood();
    $("listen").className = "listen" + (state === "recording" || state === "thinking" || state === "dictating" ? " " + state : "");
    if (state === "dictating") { wake(); hideBig(); finishReply(); setReply(""); $("heard").textContent = VOICE_TEXT.dictating; return; }
    if (state === "recording" || state === "thinking") {
      wake();
      $("heard").textContent = VOICE_TEXT[state];
      if (state === "recording") setReply("");
    } else if (!$("reply").textContent) {
      $("heard").textContent = VOICE_TEXT[state] || state;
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
      if (voiceState === "recording" || voiceState === "thinking" || voiceState === "dictating" || offline) return;
      setReply("");
      $("heard").textContent = VOICE_TEXT[voiceState] || voiceState;
    }, 180000);
  }

  $("mic").addEventListener("click", function () {
    if (voiceState === "dictating") { post("/api/dictation/off"); return; }
    post("/api/voice/" + (voiceState === "off" ? "on" : "off"));
  });

  /* ------------------------------------------------------------ big answer on screen */
  var replyMode = "big", bigTimer = null, bigQ = "";
  var sourceTimer, waitingForReply = false, replyTimer;
  var REPLY_SOURCE = { custom: "Custom provider", gemma: "Local", local: "Local", claude: "Claude", haiku: "Claude", groq: "Groq",
    codex: "Codex", quick: "Quick", command: "Quick", button: "Quick", repeat: "Quick", speaker: "Quick",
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
    var a = $("big-a"), box = $("big"), size = 64;
    var room = box.clientHeight - $("big-q").offsetHeight - $("big-look").offsetHeight - $("big-source").offsetHeight - 76;
    a.style.fontSize = size + "px";
    while (a.scrollHeight > room && size > 22) { size -= 4; a.style.fontSize = size + "px"; }
  }
  function showBig(q, answer, error) {
    if (replyMode !== "big") return;
    var bar = $("big-bar");
    clearTimeout(bigTimer);
    $("big-q").textContent = q ? "“" + q + "”" : "";
    $("big-a").className = "big-a" + (error ? " problem" : answer ? "" : " wait");
    $("big-a").textContent = answer || "• • •";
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
  $("prayer").addEventListener("click", function () { hidePrayer(); post("/api/prayer/stop"); });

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
    $("n-sub").textContent = nightUntil ? "Night mode · until " + nightUntil : "Night mode";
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
  $("night").addEventListener("click", function () { post("/api/night/off"); });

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
      events.push({ at: r[1], text: "🔔 " + (rh % 12 || 12) + (rm ? ":" + (rm < 10 ? "0" : "") + rm : "") +
        (rh < 12 ? " AM" : " PM") + (r[0] ? " " + r[0] : "") });
    }
    if (t) {
      var s = Math.ceil((t[1] - now) / 1000), h = Math.floor(s / 3600), mm = Math.floor(s % 3600 / 60), ss = s % 60;
      events.push({ at: t[1], text: "⏱ " + (h ? h + ":" + (mm < 10 ? "0" : "") : "") +
        mm + ":" + (ss < 10 ? "0" : "") + ss + (t[0] ? " " + t[0] : "") +
        (timers.length > 1 ? " +" + (timers.length - 1) : "") });
    }
    events.sort(function (a, b) { return a.at - b.at; });
    ["event-next", "event-secondary"].forEach(function (id, k) {
      var el = $(id), text = events[k] ? events[k].text : "";
      if (el.textContent !== text) el.textContent = text;
    });
  }
  setInterval(tickTimers, 1000);

  /* ------------------------------------------------------------ webcam: rear camera -> PC virtual camera */
  var camStream = null, camRec = null, camWs = null, camCfg = null, camWanted = false;

  function startCam(cfg) {
    camCfg = cfg;
    camWanted = true;
    if (camStream) { connectCam(); return; }
    $("cam").className = "cam on";
    $("cam-status").textContent = "Starting camera…";
    navigator.mediaDevices.getUserMedia({
      audio: false,
      video: { facingMode: cfg.camera === "front" ? "user" : "environment",
               width: { ideal: cfg.width }, height: { ideal: cfg.height }, frameRate: { ideal: cfg.fps } }
    }).then(function (stream) {
      if (!camWanted) { stream.getTracks().forEach(function (t) { t.stop(); }); return; }
      camStream = stream;
      var v = $("cam-preview");
      v.srcObject = stream;
      v.play();
      connectCam();
    }).catch(function (err) {
      $("cam-status").textContent = "Camera error: " + (err && err.name);
    });
  }

  function startCamRecorder() {
    if (camRec && camRec.state !== "inactive") { try { camRec.stop(); } catch (e) {} }
    var ws = camWs;
    var types = ["video/webm;codecs=vp8", "video/webm"];
    var mime = types.filter(function (t) { return MediaRecorder.isTypeSupported(t); })[0];
    var rec = new MediaRecorder(camStream, { mimeType: mime, videoBitsPerSecond: camCfg.bitrate });
    camRec = rec;
    rec.ondataavailable = function (e) {
      if (rec === camRec && e.data && e.data.size && ws.readyState === 1) ws.send(e.data);
    };
    rec.start(100);
    var s = camStream.getVideoTracks()[0].getSettings ? camStream.getVideoTracks()[0].getSettings() : {};
    $("cam-status").textContent = "Webcam live " + (s.width ? s.width + "×" + s.height : "") + " → PC";
  }

  function connectCam() {
    if (camWs && camWs.readyState <= 1) return;
    camWs = new WebSocket("ws://" + location.host + "/ws/cam");
    camWs.binaryType = "arraybuffer";
    camWs.onopen = startCamRecorder;
    camWs.onmessage = function (e) { if (e.data === "restart") startCamRecorder(); };
    camWs.onclose = function () { if (camWanted) setTimeout(connectCam, 2000); };
  }

  function stopCam() {
    camWanted = false;
    if (camRec && camRec.state !== "inactive") { try { camRec.stop(); } catch (e) {} }
    camRec = null;
    if (camWs) { try { camWs.close(); } catch (e) {} camWs = null; }
    if (camStream) { camStream.getTracks().forEach(function (t) { t.stop(); }); camStream = null; }
    $("cam-preview").srcObject = null;
    $("cam").className = "cam";
  }
  $("cam-stop").addEventListener("click", function () { post("/api/admin/webcam/off"); });

  /* ------------------------------------------------------------ ideas from PhoneBox */
  /* Claude Code permission prompts: full screen Allow / Deny (oldest first) */
  var approvals = [], apTimer = null;
  function showApprovals(items) {
    var had = approvals.length ? approvals[0].id : null;
    approvals = items || [];
    clearInterval(apTimer);
    if (!approvals.length) { $("appr").className = "appr"; return; }
    var a = approvals[0];
    $("ap-who").textContent = "Claude" + (a.profile && a.profile !== "default" ? " · " + a.profile : "") + (a.project ? " — " + a.project : "");
    $("ap-more").textContent = approvals.length > 1 ? "+" + (approvals.length - 1) + " more" : "";
    $("ap-title").textContent = a.title;
    $("ap-desc").textContent = a.description || "";
    $("ap-always").className = "ap-btn always" + (a.always ? " on" : "");
    $("ap-always-l").textContent = a.always || "";
    $("ap-hint").textContent = a.always ? "Always = allow " + a.always + " from now on, without asking. Or say “Hey Jarvis, always allow”."
                                        : "or say “Hey Jarvis, allow” / “deny”";
    $("ap-detail").textContent = a.detail || "";
    if (had !== a.id) $("ap-detail").scrollTop = 0;
    $("appr").className = "appr on";
    hideBig();
    wake();
    var total = Math.max(1, a.expires - a.created);
    function bar() {
      var left = Math.max(0, a.expires - pcNow() / 1000);
      $("ap-bar").style.transform = "scaleX(" + (left / total).toFixed(3) + ")";
    }
    bar(); apTimer = setInterval(bar, 1000);
  }
  function decide(d) {
    if (!approvals.length) return;
    var id = approvals[0].id;
    showApprovals(approvals.slice(1));          /* the hub confirms with a fresh list */
    post("/api/approval/" + id + "/" + d).catch(function () { toast(NO_PC); });
  }
  $("ap-allow").addEventListener("click", function () { decide("allow"); });
  $("ap-deny").addEventListener("click", function () { decide("deny"); });
  $("ap-always").addEventListener("click", function () { decide("always"); });

  /* a fact Jarvis learned by himself (hub learn.py): Keep / Skip. Hidden after 2 min (burn-in); comes back with
     the next one or a reload. The list also lives in /admin → Jarvis → Memory. */
  var learned = [], lnTimer = null;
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
    var id = learned[0].id;
    showLearned(learned.slice(1));
    post("/api/learned/" + id + "/" + d).catch(function () { toast(NO_PC); });
  }
  $("ln-keep").addEventListener("click", function () { decideLearned("keep"); });
  $("ln-skip").addEventListener("click", function () { decideLearned("skip"); });

  /* Claude usage (5-hour / weekly) per profile */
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
        html += '<div class="q err"><span class="qn">' + esc(p.profile) + '</span><span class="qe">' + esc(p.error || "") + "</span></div>";
        return;
      }
      html += '<div class="q"><span class="qn">' + esc(p.profile) + "</span>";
      p.limits.slice(0, 2).forEach(function (l) {
        var pct = Math.round(l.pct), cls = pct >= 90 ? " hot" : pct >= 70 ? " warm" : "";
        html += '<span class="ql' + cls + '">' + esc(l.label) + '<span class="qb"><b style="width:' + Math.min(100, pct) + '%"></b></span>' +
          '<span class="qv">' + pct + '%</span><span class="qr">' + untilText(l.resets) + "</span></span>";
      });
      html += "</div>";
    });
    $("quota").innerHTML = html;
    renderAI();   /* the usage rows take room from the session cards */
  }
  setInterval(renderQuota, 60000);   /* reset countdowns */

  /* Now playing on the PC */
  var media = null;
  function renderMedia(m) {
    media = m;
    if (!m) { $("media").className = "media hidden"; return; }
    $("media").className = "media" + (m.playing ? "" : " paused");
    $("md-title").textContent = m.title;
    $("md-sub").textContent = (m.artist ? m.artist + " · " : "") + m.app;
    $("md-play").innerHTML = svg(m.playing ? "pause" : "play");
    $("md-prev").innerHTML = svg("prev"); $("md-prev").className = "md-btn" + (m.prev ? "" : " off");
    $("md-next").innerHTML = svg("next"); $("md-next").className = "md-btn" + (m.next ? "" : " off");
  }
  function mediaCmd(c) { post("/api/media/" + c).catch(function () {}); }
  $("md-play").addEventListener("click", function () { mediaCmd("toggle"); });
  $("md-prev").addEventListener("click", function () { mediaCmd("prev"); });
  $("md-next").addEventListener("click", function () { mediaCmd("next"); });

  /* On air: an app uses the PC mic / camera */
  var MIC_OFF = '<rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3"/><path d="M4 4l16 16"/>';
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
    el.className = "sb-status" + (sb.note ? " warn" : "");
    el.textContent = sb.note ? sb.note
      : sb.krispOff ? "Discord noise suppression is off until the sound ends"
      : sb.playing.length ? "" : 'Tap a sound, or say "Hey Jarvis, play sound 2"';
  }
  function sbTick() {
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
    if (st) { st.className = "pbtn" + (any ? " no" : ""); st.textContent = any ? "■ Stop" : "✕ Close"; }
    if (!any && sb.timer) { clearInterval(sb.timer); sb.timer = null; }
  }
  function sbKeepOpen() {   /* closes by itself after 3 min without a tap (AMOLED) */
    clearTimeout(sb.closeTimer);
    sb.closeTimer = setTimeout(function () { if (sbOpen() && !sb.playing.length) closePanel(); }, 180000);
  }
  function showSounds(m) {
    if (m.sounds) sb.list = m.sounds;
    var html = '<div class="sb-grid">';
    if (!sb.list.length) html = '<div class="sb-empty">No sounds yet. The soundboard plays the sounds of Safi (a mic app for Windows): add sounds in Safi → Soundboard.';
    sb.list.forEach(function (s, i) {        /* the number = what to say: "Hey Jarvis, play sound 3" */
      html += '<div class="snd" data-id="' + esc(s.id) + '" data-ms="' + (s.ms || 0) + '">' +
        '<div class="snd-n" dir="auto">' + esc(s.name) + '</div><div class="snd-t"></div><div class="snd-no">' + (i + 1) + '</div>' +
        '<div class="snd-bar"><b></b></div></div>';
    });
    html += '</div><div id="sb-status" class="sb-status"></div>';
    openPanel("Soundboard", html, '<div class="pbtn" id="sb-stop">✕ Close</div>');
    panelKind = "sounds";
    $("panel-close").style.display = "none";
    $("panel-body").className = "panel-body sb-body";
    Array.prototype.forEach.call($("panel-body").querySelectorAll(".snd"), function (el) {
      el.addEventListener("click", function () {
        var id = el.getAttribute("data-id");
        sbKeepOpen();
        el.className = "snd press";
        post("/api/sound/" + encodeURIComponent(id)).then(function (r) {
          if (!r.ok) toast(r.text || "Couldn't play");
        }).catch(function () { toast(NO_PC); }).then(sbTick);
      });
    });
    $("sb-stop").addEventListener("click", function () {
      if (!sb.playing.length) { closePanel(); return; }
      sbKeepOpen(); post("/api/sounds/stop").catch(function () {});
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

  function renderOnair(m) {
    var apps = [], what = [];
    /* Discord in a call: its own badge (Mic on / Muted, from its tray icon), so it leaves the "On air" list */
    var d = m.discord, dmic = $("dmic");
    dmic.className = "dmic" + (d ? " " + d : "");
    dmic.innerHTML = d === "muted" ? '<svg viewBox="0 0 24 24">' + MIC_OFF + "</svg>Muted"
      : d === "live" ? '<svg viewBox="0 0 24 24">' + ICONS.mic + "</svg>Mic on" : "";
    var mic = (m.mic || []).filter(function (a) { return !(d && /discord/i.test(a)); });
    if (m.cam && m.cam.length) { what.push("camera"); apps = apps.concat(m.cam); }
    if (mic.length) { what.push("mic"); apps = apps.concat(mic); }
    var uniq = apps.filter(function (a, i) { return apps.indexOf(a) === i; });
    $("onair").innerHTML = what.length ? "<i></i>On air · " + esc(uniq.slice(0, 2).join(", ")) : "";
  }

  /* PC sound out of the phone speaker: mono int16 PCM frames (20 ms) over /ws/pcaudio, played back to back.
     ~80 ms jitter buffer; if it drifts (two clocks) past 350 ms or runs dry, it restarts at 80 ms. */
  var pca = { want: false, ws: null, rate: 48000, next: 0, gain: null, muted: false };
  function pcaConnect() {
    if (!pca.want || pca.ws) return;
    var c = ctx();
    if (!pca.gain) { pca.gain = c.createGain(); pca.gain.connect(c.destination); }
    pca.gain.gain.value = pca.muted ? 0 : 1;
    var w = new WebSocket("ws://" + location.host + "/ws/pcaudio");
    w.binaryType = "arraybuffer";
    pca.ws = w;
    w.onmessage = function (e) {
      if (typeof e.data === "string") return;
      var i16 = new Int16Array(e.data), n = i16.length;
      if (!n) return;
      var b = c.createBuffer(1, n, pca.rate), ch = b.getChannelData(0);
      for (var i = 0; i < n; i++) ch[i] = i16[i] / 32768;
      var s = c.createBufferSource();
      s.buffer = b; s.connect(pca.gain);
      var now = c.currentTime;
      if (pca.next < now + 0.02 || pca.next > now + 0.35) pca.next = now + 0.08;
      s.start(pca.next);
      pca.next += b.duration;
    };
    w.onclose = function () { if (pca.ws === w) pca.ws = null; if (pca.want) setTimeout(pcaConnect, 1500); };
    w.onerror = function () { try { w.close(); } catch (e) {} };
  }
  function setPcAudio(m) {
    pca.want = !!m.on; pca.rate = m.rate || 48000;
    $("pcaud").textContent = pca.want ? (pca.muted ? "Muted" : "PC sound") : "";
    $("pcaud").hidden = !pca.want;
    if (pca.want) { if (audioCtx && audioCtx.state === "suspended") audioCtx.resume(); pcaConnect(); }
    else if (pca.ws) { var w = pca.ws; pca.ws = null; try { w.close(); } catch (e) {} }
  }
  setInterval(function () { if (pca.ws && pca.ws.readyState === 1) pca.ws.send("ping"); }, 20000);
  $("pcaud").addEventListener("click", function () { post("/api/pcaudio/off"); });

  /* ------------------------------------------------------------ websocket */
  var ws, offline = false, offlineTimer = null;
  var OFFLINE_TEXT = "PC not reachable · reconnecting…";
  /* link down for 3 s+ (not just a quick hub restart): say so, grey out the stale data */
  function setLink(on) {
    $("link").className = "link " + (on ? "on" : "off");
    if (on) {
      clearTimeout(offlineTimer); offlineTimer = null;
      $("link-t").textContent = "";
      if (offline) {
        offline = false;
        document.body.classList.remove("offline");
        panelMood();
        if ($("heard").textContent === OFFLINE_TEXT) { setReply(""); setVoice(voiceState); }
      }
      aiStatus = "loading";
      renderAI();
      clearTimeout(aiLoadTimer);
      aiLoadTimer = setTimeout(function () { aiStatus = "error"; renderAI(); }, 5000);
      return;
    }
    if (offline || offlineTimer) return;   /* retries every 2 s must not restart the grace timer */
    offlineTimer = setTimeout(function () {
      offlineTimer = null;
      offline = true;
      document.body.classList.add("offline");
      panelMood();
      $("link-t").textContent = "PC not reachable";
      $("heard").textContent = OFFLINE_TEXT;
      finishReply();
      setReply("");
      setScreenLook(false);
      renderAI();
      hideBig();
    }, 3000);
  }
  function connect() {
    ws = new WebSocket("ws://" + location.host + "/ws/ui");
    ws.onopen = function () { setLink(true); };
    ws.onmessage = function (e) {
      var m = JSON.parse(e.data);
      if (m.type === "state") onState(m);
      else if (m.type === "toast") {
        wake();
        if ($("big-a").className.indexOf("wait") >= 0) hideBig();
        if (m.route) { finishReply(); setReply(m.text, m.source || m.route); keepExchange(); }
        toast(m.text);
      }
      else if (m.type === "voice") setVoice(m.state);
      else if (m.type === "heard") {
        wake(); $("heard").textContent = (m.dictation ? "⌨ " : "") + "“" + m.text + "”"; setReply(""); keepExchange();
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
      else if (m.type === "confirm_done") { if (panelConfirmId === m.id) { panelConfirmId = null; $("panel").className = "panel"; } }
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
        saverCfg = m.screensaver; gifs = m.gifs || []; replyMode = m.reply_display || "big"; if (replyMode !== "big") hideBig();
        if (saverOn && oldMotion !== saverCfg.motion) {
          $("saver").classList.toggle("dvd", saverCfg.motion === "bounce");
          $("sclock").style.transform = "";
          if (saverCfg.motion === "bounce") startBounce();
        }
        pcOn = !!(m.phone_ui && m.phone_ui.pc_stats === true);
        if (!pcOn) { pcSeen = 0; $("pc").className = "pc hidden"; }
        if (m.prayer) prayerCfg = m.prayer;
        timers = m.timers || []; rems = m.reminders || []; tickTimers();
        if (m.night) setNight(m.night);
        if (m.mic === "pc") stopMic(); else startMic();     /* older hubs send no "mic": phone */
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
      else if (m.type === "approvals") showApprovals(m.items);
      else if (m.type === "learned") { if ((m.items || []).length > learned.length) wake(); showLearned(m.items); }
      else if (m.type === "power") {
        openPanel((m.kind === "restart" ? "Restarting" : "Shutting down") + " the PC in " + m.seconds + " s",
          "Say “cancel” or tap Cancel to keep it on.", '<div class="pbtn no" id="pw-cancel">Cancel</div>');
        $("pw-cancel").addEventListener("click", function () {
          $("panel").className = "panel";
          post("/api/power/abort").then(function (r) { toast(r.text || "Cancelled"); });
        });
      }
      else if (m.type === "power_done") $("panel").className = "panel";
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
    };
    ws.onclose = function () { setTalking(0); setLink(false); setTimeout(connect, 2000); };
    ws.onerror = function () { try { ws.close(); } catch (e) {} };
  }
  function pollState() {
    var t0 = Date.now();
    fetch("/api/state").then(function (r) { return r.json(); }).then(function (s) {
      var t1 = Date.now();
      if (s.now_ms && t1 - t0 < 2000) {            /* PC time at the midpoint of the request */
        var was = clockSkew;
        clockSkew = s.now_ms - (t0 + t1) / 2;
        if (Math.abs(clockSkew - was) > 1000) { tick(); tickTimers(); }
      }
      /* self-heal: if a voice-state message was missed (page opened while the hub was starting) */
      var want = s.voice_enabled === false ? "off" : s.voice;
      if (want && want !== voiceState && voiceState !== "recording" && voiceState !== "thinking") setVoice(want);
    }, function () {});
  }
  setInterval(function () {
    if (ws && ws.readyState === 1) ws.send("ping");
    pollState();
  }, 20000);
  pollState();

  loadButtons();
  connect();       /* the hub's "settings" message (sent on connect) starts the phone mic, or not with a PC mic */
})();
