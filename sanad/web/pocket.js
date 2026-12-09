"use strict";
/* Sanad Pocket (2026-12-03, polished 2026-12-04): the S22's app. Share = a shelf of files and notes shared with the PC
   (/api/share*), Jarvis = a typed chat with Jarvis (pocket-chat.js, 2026-12-08), AI = Claude & Codex (/api/pocket/ai;
   was "Control" with Ask Jarvis, media keys and the deck buttons until 2026-12-08), Network (pocket-net.js).
   Runs in a browser tab or inside the Android app (its WebView adds "SanadPocket/<version>" to the user agent: then
   the header shows the app's menu, a "sanad-pocket:menu" link the app catches). Plain ES2017, no alert()/confirm().
   Connection (2026-12-06): one poll loop that stops while the page is hidden, backs off while the PC doesn't answer
   (4 → 8 → 16 → 30 s) and wakes up at once on return (visibilitychange / pageshow / "online"); every list has a
   loading, empty, error and offline state. Icons come only from icons.js (window.SANAD_ICONS). */
(function () {
  var $ = function (id) { return document.getElementById(id); };
  var inApp = /\bSanadPocket\//.test(navigator.userAgent);
  var cloud = $("cloud"), moodTimer = 0, items = [], seen = null, loaded = false;
  var deleting = {}, curTab = "share";
  if (inApp) { document.documentElement.classList.add("in-app"); $("menu").hidden = false; }
  /* /pocket?embed=pc (2026-12-08): the PC's /admin → Jarvis shows this page's chat, so the PC and the phone have the
     same chats and look (user: "make the chat like Claude, the same from the phone"). Only the Jarvis tab; pocket.css
     html.embed keeps the chat list open on the left on a wide screen. */
  var embed = /[?&]embed=pc\b/.test(location.search);
  if (embed) document.documentElement.classList.add("embed");

  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }
  function linkify(s) {
    return esc(s).replace(/\bhttps?:\/\/[^\s<]+/g, function (u) {
      return '<a href="' + u + '" target="_blank" rel="noopener noreferrer">' + u + "</a>";
    });
  }
  /* every request: a timeout (a dead Tailscale route hangs, it doesn't fail), and errors that say what happened:
     e.unreachable = no answer at all (Wi-Fi gone, hub restarting), e.timedOut = asked but no answer in time */
  function api(method, url, body, opts) {
    opts = opts || {};
    var opt = { method: method, headers: {}, cache: "no-store" };
    if (body !== undefined) { opt.headers["Content-Type"] = "application/json"; opt.body = JSON.stringify(body); }
    if (opts.keepalive) opt.keepalive = true;
    var ctl = window.AbortController ? new AbortController() : null, timedOut = false;
    var timer;
    if (ctl) opt.signal = ctl.signal;
    var request = fetch(url, opt).then(function (r) {
      return r.json().catch(function () { return null; }).then(function (j) {
        if (!r.ok || (j && j.ok === false)) {
          var e = new Error((j && j.text) || ("The PC said no (" + r.status + ")"));
          e.http = r.status;
          e.refused = r.ok && j && j.ok === false;
          throw e;
        }
        if (!j || typeof j !== "object") throw new Error("The PC returned an unreadable response.");
        return j;
      });
    });
    function unavailable() {
      var e = new Error(timedOut ? "The PC took too long to answer." : "The PC didn't answer. Check that it is awake and running Sanad.");
      e.unreachable = true;
      e.timedOut = timedOut;
      return e;
    }
    var deadline = new Promise(function (_, reject) {
      timer = setTimeout(function () {
        timedOut = true;
        reject(unavailable());
        if (ctl) ctl.abort();
      }, opts.timeout || 15000);
    });
    return Promise.race([request, deadline]).then(function (j) { clearTimeout(timer); return j; }, function (e) {
      clearTimeout(timer);
      throw e instanceof TypeError ? unavailable() : e;
    });
  }
  /* a poll's wait: 4 s normally, then 4 / 8 / 16 / 30 s after 1, 2, 3, 4+ misses in a row */
  function backoff(misses) { return misses <= 1 ? 4000 : Math.min(30000, 4000 * Math.pow(2, misses - 1)); }

  /* ------------------------------------------------------------ icons: only the shared set (icons.js, 24×24 stroked) */
  var IC = window.SANAD_ICONS || {}, UI = window.SANAD_UI_ICONS || {};
  var ALIAS = { audio: "music", pdf: "file", zip: "file", note: "chat", dl: "download", pc: "monitor", copy: "clipboard",
    del: "trash", retry: "refresh", open: "eye" };
  function svg(name) { return '<svg viewBox="0 0 24 24" aria-hidden="true">' + (IC[ALIAS[name] || name] || UI[name] || IC.file || "") + "</svg>"; }
  Array.prototype.forEach.call(document.querySelectorAll("svg[data-icon]"), function (el) {
    el.innerHTML = IC[el.getAttribute("data-icon")] || UI[el.getAttribute("data-icon")] || IC.file || "";
  });

  /* ------------------------------------------------------------ toast (with an optional action, e.g. Undo) */
  var toastTimer = 0, toastAction = null;
  function toast(msg, err, action, ms) {
    var t = $("toast"), a = $("toast-act");
    $("toast-text").textContent = msg;
    toastAction = action || null;
    a.hidden = !action;
    if (action) a.textContent = action.label;
    t.className = "toast show" + (err ? " err" : "");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(hideToast, ms || (action ? 5000 : 2600));
  }
  function hideToast() { $("toast").className = $("toast").className.replace(" show", ""); toastAction = null; }
  $("toast-act").addEventListener("click", function () {
    var act = toastAction;
    hideToast();
    if (act) act.run();
  });

  /* ------------------------------------------------------------ Back */
  /* the sheet, the preview and every layer (the Jarvis chat list and its sheets, the Claude & Codex panel) add a history
     entry, so Android's Back closes the top one instead of the app. layer(close) when one opens; unlayer(close) when it
     closes by a tap (that history entry is taken back; the popstate it causes is skipped). */
  var layers = [], skipPop = 0;
  function goBack() { skipPop++; try { history.back(); } catch (e) { skipPop--; } }
  function layer(close) {
    layers.push(close);
    try { history.pushState({ layer: layers.length }, ""); } catch (e) { /* old browser */ }
  }
  function unlayer(close) {
    var i = layers.indexOf(close);
    if (i < 0) return;
    layers.splice(i, 1);
    goBack();
  }

  /* ------------------------------------------------------------ confirm sheet */
  var sheetYes = null, sheetOpen = false;
  function ask(title, text, yes, run) {
    $("sheet-title").textContent = title;
    $("sheet-text").textContent = text;
    $("sheet-yes").textContent = yes;
    sheetYes = run;
    sheetOpen = true;
    $("sheet").hidden = false;
    try { history.pushState({ sheet: 1 }, ""); } catch (e) { /* old browser */ }
    setTimeout(function () { $("sheet").classList.add("on"); $("sheet-no").focus(); }, 10);
  }
  function closeSheet(fromHistory) {
    if (!sheetOpen) return;
    sheetOpen = false;
    $("sheet").classList.remove("on"); sheetYes = null;
    setTimeout(function () { if (!sheetOpen) $("sheet").hidden = true; }, 180);
    if (fromHistory !== true) goBack();
  }
  $("sheet-no").addEventListener("click", function () { closeSheet(); });
  $("sheet").addEventListener("click", function (ev) { if (ev.target === $("sheet")) closeSheet(); });
  $("sheet-yes").addEventListener("click", function () { var run = sheetYes; closeSheet(); if (run) run(); });

  function mood(name, ms) {
    cloud.setAttribute("class", "cloud m-" + name);
    clearTimeout(moodTimer);
    if (ms) moodTimer = setTimeout(function () { mood(online === false ? "off" : "idle"); }, ms);
  }
  function size(n) {
    var u = ["bytes", "KB", "MB", "GB"], i = 0;
    n = +n || 0;
    while (n >= 1024 && i < 3) { n /= 1024; i++; }
    return (i ? n.toFixed(1) : n) + " " + u[i];
  }
  function when(t) {
    var s = (Date.now() - t) / 1000;
    if (s < 60) return "just now";
    if (s < 3600) return Math.floor(s / 60) + " min ago";
    var d = new Date(t), now = new Date();
    /* always English (the app is in English): an Arabic phone gave "٣٠ نوفمبر ٠٤:٠٨ م" next to English words */
    var hm = d.toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" });
    return d.toDateString() === now.toDateString() ? hm : d.toLocaleDateString("en-US", { day: "numeric", month: "short" }) + ", " + hm;
  }
  function kindOf(name) {
    var e = (String(name).split(".").pop() || "").toLowerCase();
    if (/^(png|jpe?g|gif|webp|avif|bmp)$/.test(e)) return "image";
    if (/^(mp4|webm|m4v|mov)$/.test(e)) return "video";
    if (/^(mkv|avi|3gp)$/.test(e)) return "video-nopreview";
    if (/^(mp3|m4a|wav|ogg|opus|flac|aac)$/.test(e)) return "audio";
    if (e === "pdf") return "pdf";
    if (/^(zip|rar|7z|tar|gz)$/.test(e)) return "zip";
    return "file";
  }
  function iconFor(k) { return k === "video-nopreview" ? "video" : k; }

  /* ------------------------------------------------------------ connection + shelf */
  var online = null, cached = false, shelfError = "", cacheTime = 0, misses = 0, pollTimer = 0, pageAway = false;
  var host = location.hostname, parts = host.split(".");
  var away = (parts.length === 4 && parts[0] === "100" && +parts[1] >= 64 && +parts[1] <= 127) || /\.ts\.net\.?$/i.test(host);
  $("reload").title = "Refresh · " + location.host;
  var cacheKey = "sanad-pocket-shelf-v1";
  function setOnline(ok) {
    var changed = ok !== online, back = ok && online === false;
    online = ok;
    var phoneOff = navigator.onLine === false;
    var state = ok ? (away ? "Connected over Tailscale" : "Connected at home") : phoneOff ? "Your phone is offline" : "PC not reachable";
    if ($("status-text").textContent !== state) {
      $("status").className = "status " + (ok ? "ok" : "off");
      $("status-text").textContent = state;
      $("banner-title").textContent = state;
      $("banner-text").textContent = (phoneOff ? "Check Wi-Fi or mobile data." :
        away ? "Check Tailscale and that Sanad is running on the PC." :
          "Check that Sanad is running on the PC. Outside home, connect through the app over Tailscale.") +
        " Sanad will retry automatically.";
      $("banner").hidden = ok;
    }
    if (changed && !ok) mood("off");
    else if (changed && /m-off/.test(cloud.getAttribute("class"))) mood("idle");
    if (back) reconnected();
    return changed;
  }
  /* A new origin is loaded by the app. Within this origin, refresh the visible data after reconnecting. */
  function reconnected() {
    toast("Connected to the PC again");
    if (!pageVisible()) return;
    if (curTab === "share") loadDrive();
    aiMisses = 0; loadAI();
    if (curTab === "jarvis" && window.SanadChat) window.SanadChat.show(true);
    if (viewerOpen && previewFailed) loadPreview();
  }
  function saveShelf() {
    cacheTime = Date.now();
    try {
      // Keep a listing only. File contents and notes stay on the PC.
      localStorage.setItem(cacheKey, JSON.stringify({ time: cacheTime, items: items.map(function (i) {
        return { id: i.id, kind: i.kind, name: i.kind === "text" ? "Note" : i.name, from: i.from, size: i.size, t: i.t, shelf: i.shelf };
      }) }));
    } catch (e) { /* storage is optional */ }
  }
  try {
    var saved = JSON.parse(localStorage.getItem(cacheKey));
    if (saved && Array.isArray(saved.items)) { cached = true; cacheTime = saved.time; items = saved.items; }
  } catch (e) { /* start with an empty listing */ }
  var refreshing = null;
  /* always resolves: the state lands on the page (banner, shelf notice), never in an unhandled rejection */
  function refresh() {
    if (refreshing) return refreshing;
    refreshing = api("GET", "/api/share", undefined, { timeout: 8000 }).then(function (j) {
      if (!Array.isArray(j.items)) throw new Error("The PC returned an unreadable shelf.");
      misses = 0;
      var changed = setOnline(true) || !!shelfError;
      shelfError = "";
      var fresh = j.items;
      if (seen) {
        var news = fresh.filter(function (i) { return !seen[i.id] && i.from === "pc"; });
        if (news.length) { toast("New from the PC: " + (news[0].kind === "text" ? "a note" : news[0].name)); mood("happy", 2600); }
      }
      seen = {}; fresh.forEach(function (i) { seen[i.id] = 1; });
      var sig = JSON.stringify(fresh), old = JSON.stringify(items);
      if (sig !== old) driveNext = 0;
      items = fresh;
      if (sig !== old || !loaded || changed) { loaded = true; saveShelf(); renderShelf(); }
    }).catch(function (e) {
      misses++;
      var message = e.message;
      var changed = setOnline(!(e.unreachable || e.http === 503)) || shelfError !== message;
      shelfError = message;
      if (changed) renderShelf();
    }).then(function () { refreshing = null; });
    return refreshing;
  }
  function pageVisible() { return !document.hidden && !pageAway; }
  function schedule() {
    clearTimeout(pollTimer);
    pollTimer = 0;
    if (!pageVisible()) return;
    pollTimer = setTimeout(tick, backoff(misses));
  }
  function tick() {
    pollTimer = 0;
    if (!pageVisible()) return;
    refresh().then(function () {
      if (pageVisible() && online) {
        if (curTab === "share" && Date.now() >= driveNext) loadDrive();
      }
      schedule();
    });
  }
  /* back from sleep / the network is back / Retry: ask now, with the backoff reset */
  function wake() {
    if (!pageVisible()) return Promise.resolve();
    misses = 0;
    clearTimeout(pollTimer);
    pollTimer = 0;
    var work = [refresh().then(schedule)];
    if (curTab === "share") work.push(loadDrive());
    else if (curTab === "network") { if (window.SanadNet) work.push(window.SanadNet.show(true)); }
    else if (curTab === "jarvis") { if (window.SanadChat) work.push(window.SanadChat.show(true)); }
    aiMisses = 0; loadAI();
    return Promise.all(work);
  }
  function visible() { return items.filter(function (i) { return !deleting[i.id]; }); }
  /* one list (2026-12-07, same as /admin -> Files): the shelf (notes + files on the PC) and the files kept on the desk
     phone (Drive, /api/admin/drive), newest first. Keys: "s:<shelf id>" / "p:<Drive key>" (ticks, "⋯" drawers).
     Multi-select (2026-12-07): the tick boxes only appear once you long-press a row, then stay until Cancel. */
  var picked = {}, moreOpen = {}, selMode = false;
  function phoneFiles() {
    return drv ? (drv.files || []).filter(function (f) { return f.where === "phone" && !f.dir && !deleting["p:" + f.key]; }) : [];
  }
  function rows() {
    var out = visible().map(function (i) { return { key: "s:" + i.id, t: +i.t || 0, item: i }; });
    phoneFiles().forEach(function (f) { out.push({ key: "p:" + f.key, t: (f.mtime || 0) * 1000, phone: f }); });
    return out.sort(function (a, b) { return b.t - a.t; });
  }
  function pickedKeys() {
    var live = {};
    rows().forEach(function (r) { live[r.key] = 1; });
    return Object.keys(picked).filter(function (k) { return live[k]; });
  }
  function renderSelbar() {
    var keys = pickedKeys();
    if (!keys.length) selMode = false;
    $("shelf").classList.toggle("selecting", selMode);
    $("selbar").hidden = !selMode;
    $("selcount").textContent = keys.length ? keys.length + " selected" : "Tap to pick, hold a row to add";
  }
  function pickBox(key, label) {
    if (!selMode) return "";
    return '<input type="checkbox" class="pick" data-pick="' + esc(key) + '"' + (picked[key] ? " checked" : "") + ' aria-label="Select ' + esc(label) + '">';
  }
  function moreBtn(key, label) {
    return '<button class="b icon" data-act="more" type="button" aria-expanded="' + (moreOpen[key] ? "true" : "false") + '" aria-label="More for ' + esc(label) + '">' + svg("more") + "</button>";
  }
  function renderShelf() {
    var list = rows();
    var offline = online === false, hasListing = loaded || cached;
    var readOnly = offline || !loaded;
    if (!hasListing && !offline && !shelfError) return;          // still the first load: the skeleton stays
    $("shelf").setAttribute("aria-busy", "false");
    /* nothing to show yet: one clear box (waiting for the PC, or what went wrong) with Retry */
    $("shelf-error").hidden = hasListing;
    $("shelf-error-title").textContent = offline ? "Waiting for the PC" : "Couldn't load your files";
    $("shelf-error-text").textContent = offline ? "Your files and notes show here as soon as it answers." : shelfError;
    /* a listing from before: shown read-only, with when it was saved */
    $("shelf-offline").hidden = !hasListing || !(readOnly || shelfError);
    $("shelf-offline").textContent = (offline ? "Offline · saved list " + when(cacheTime) :
      shelfError ? "Couldn't update (" + shelfError + ") · list from " + when(cacheTime) :
        "Checking connection · saved list " + when(cacheTime)) + (list.length ? "" : " · no items in the last update");
    $("empty").hidden = !loaded || readOnly || list.length > 0;
    $("count").textContent = list.length ? String(list.length) : "";
    $("shelf").innerHTML = list.map(function (r) {
      return r.phone ? phoneRow(r.key, r.phone, readOnly) : shelfRow(r.key, r.item, readOnly);
    }).join("");
    renderSelbar();
  }
  function shelfRow(key, i, readOnly) {
    var who = '<span class="from ' + (i.from === "pc" ? "pc" : "phone") + '">' + (i.from === "pc" ? "PC" : "Phone") + "</span>";
    var open = moreOpen[key] && !readOnly, on = picked[key] ? " sel" : "";
    if (i.kind === "text") {
      return '<div class="item' + on + '" data-key="' + esc(key) + '"><div class="head">' + (readOnly ? "" : pickBox(key, "this note")) +
        '<div class="thumb">' + svg("note") + '</div>' +
        '<div class="meta"><span class="name">Note</span><small>' + who + when(i.t) + "</small></div></div>" +
        '<div class="text" dir="auto">' + (i.text == null ? "Reconnect to read this note." : linkify(i.text)) + "</div>" +
        (readOnly ? "" : '<div class="acts"><button class="b" data-act="copyhere" type="button">' + svg("copy") + "Copy</button>" +
        '<button class="b icon" data-act="delete" type="button" aria-label="Delete note">' + svg("del") + "</button>" + moreBtn(key, "this note") + "</div>" +
        (open ? '<div class="acts more"><button class="b" data-act="copy" type="button">' + svg("pc") + "Copy on the PC</button></div>" : "")) + "</div>";
    }
    var k = kindOf(i.name), src = "/api/share/file/" + encodeURIComponent(i.id), view = /^(image|video|audio)$/.test(k) && !readOnly;
    var thumb = !readOnly && k === "image" ? '<img loading="lazy" alt="" src="' + src + '">' : svg(iconFor(k));
    if (!readOnly && k === "video") thumb += '<span class="play">' + svg("play") + "</span>";
    var f = driveFile(i);
    var tag = f && f.off ? ' <span class="tag">Private</span>' : f && !f.expired && f.url ? ' <span class="tag on">Link on</span>' : "";
    return '<div class="item' + on + '" data-key="' + esc(key) + '"><div class="head">' + (readOnly ? "" : pickBox(key, i.name)) +
      '<div class="hv' + (view ? ' viewable" data-act="view" role="button" tabindex="0" aria-label="Preview ' + esc(i.name) + '"' : '"') + '>' +
      '<div class="thumb">' + thumb + "</div>" +
      '<div class="meta"><span class="name" dir="auto">' + esc(i.name) + "</span><small>" + who + size(i.size) + " · " + when(i.t) + tag + "</small></div></div></div>" +
      (readOnly ? "" : '<div class="acts">' +
      '<a class="b icon" href="' + src + '?dl=1" download="' + esc(i.name) + '" aria-label="Save ' + esc(i.name) + ' to this phone">' + svg("dl") + "</a>" +
      linkButton(f) +
      '<button class="b icon" data-act="delete" type="button" aria-label="Delete ' + esc(i.name) + '">' + svg("del") + "</button>" + moreBtn(key, i.name) + "</div>" +
      (open ? '<div class="acts more"><button class="b" data-act="open" type="button">' + svg("pc") + "Open on the PC</button></div>" : "")) + "</div>";
  }
  /* a file kept on the desk phone (Drive): preview / save through the PC's own routes, its link like any Drive file */
  function phoneRow(key, f, readOnly) {
    var k = kindOf(f.name), view = /^(image|video|audio)$/.test(k) && !readOnly, open = moreOpen[key] && !readOnly;
    var live = !f.off && !f.expired && f.url, on = picked[key] ? " sel" : "";
    var tag = ' <span class="tag">On the desk phone</span>' + (f.off ? ' <span class="tag">Private</span>' : live ? ' <span class="tag on">Link on</span>' : "");
    return '<div class="item' + on + '" data-key="' + esc(key) + '"><div class="head">' + (readOnly ? "" : pickBox(key, f.name)) +
      '<div class="hv' + (view ? ' viewable" data-act="view" role="button" tabindex="0" aria-label="Preview ' + esc(f.name) + '"' : '"') + '>' +
      '<div class="thumb">' + svg(iconFor(k)) + "</div>" +
      '<div class="meta"><span class="name" dir="auto">' + esc(f.name) + "</span><small>" + size(f.size) + (f.mtime ? " · " + when(f.mtime * 1000) : "") + tag + "</small></div></div></div>" +
      (readOnly ? "" : '<div class="acts">' +
      '<a class="b icon" href="/api/share/download?key=' + encodeURIComponent(f.key) + '" download="' + esc(f.name) + '" aria-label="Save ' + esc(f.name) + ' to this phone">' + svg("dl") + "</a>" +
      linkButton(f) +
      '<button class="b icon" data-act="delete" type="button" aria-label="Delete ' + esc(f.name) + '">' + svg("del") + "</button>" + moreBtn(key, f.name) + "</div>" +
      (open ? '<div class="acts more">' + (live ? openLink(f) + svg("open") + "Open its page</a>" : '<span class="hint">Get link first to open its page.</span>') + "</div>" : "")) + "</div>";
  }
  /* a shelf file is a Drive file (2026-12-05): its link. Private until Get link. */
  function driveFile(i) {
    return drv && (drv.files || []).filter(function (f) { return f.where === "pc" && f.key === i.name; })[0];
  }
  function linkButton(f) {
    if (!f || f.dir) return "";
    if (f.off) return '<button class="b" data-act="getlink" type="button" title="Make a link other people can open">' + svg("link") + "Get link</button>";
    return f.expired || !f.url ? "" : '<button class="b primary" type="button" data-copy="' + esc(shareText(f)) + '">' + svg("link") + "Copy link</button>";
  }
  function getLink(name, btn) {
    btn.disabled = true;
    api("POST", "/api/admin/drive/link", { name: name, on: true }).then(function () {
      return driveAfterChange();
    }).then(function () {
      var f = drv && (drv.files || []).filter(function (x) { return x.key === name; })[0];
      if (f && !f.off && !f.expired && f.url) toast("Link ready", false, { label: "Copy link", run: function () { copyHere(shareText(f)); } }, 8000);
      else toast("Link enabled. Refresh Drive to see it.");
      renderShelf();
    }).catch(function (e) { toast(e.message, true); }).then(function () { btn.disabled = false; });
  }
  function itemById(id) { return items.filter(function (i) { return i.id === id; })[0]; }
  function phoneByKey(key) { return phoneFiles().filter(function (f) { return f.key === key; })[0]; }
  function onShelfAct(ev) {
    var btn = ev.target.closest("[data-act]");
    if (!btn) return;
    var row = btn.closest(".item");
    if (!row) return;
    var key = row.getAttribute("data-key") || "", act = btn.getAttribute("data-act");
    /* in select mode a tap on the viewable header picks the row instead of opening the viewer.
       Only the one row is updated (not a full re-render) so the item-in animation doesn't blink. */
    if (selMode && act === "view" && !ev.target.closest(".acts")) {
      ev.preventDefault();
      if (picked[key]) delete picked[key]; else picked[key] = 1;
      row.classList.toggle("sel", !!picked[key]);
      var box = row.querySelector("input.pick");
      if (box) box.checked = !!picked[key];
      renderSelbar();
      return;
    }
    if (act === "more") { moreOpen[key] = !moreOpen[key]; renderShelf(); return; }
    if (key.indexOf("p:") === 0) {
      var f = phoneByKey(key.slice(2));
      if (!f) return;
      if (act === "view") { openViewer({ name: f.name, src: "/api/admin/drive/view?key=" + encodeURIComponent(f.key), dl: "/api/share/download?key=" + encodeURIComponent(f.key) }); return; }
      if (act === "getlink") { getLink(f.key, btn); return; }
      if (act === "delete") {
        ask("Delete " + f.name + "?", "It's on the desk phone. It goes to the PC's trash (its link stops working).", "Delete", function () {
          deletePhone([f.key]).then(function (bad) { if (!bad) toast("Deleted " + f.name); });
        });
      }
      return;
    }
    var id = key.slice(2), item = itemById(id);
    if (!item) return;
    if (act === "copyhere") { copyHere(item.text || ""); return; }
    if (act === "view") { openViewer(item); return; }
    if (act === "delete") { removeLater(item); return; }
    if (act === "open") { openOnPC(id, btn); return; }
    if (act === "getlink") { getLink(item.name, btn); return; }
    btn.disabled = true;
    api("POST", "/api/share/" + act, { id: id }).then(function (j) { toast(j.text || "Done"); })
      .catch(function (e) { toast(e.message, true); }).then(function () { btn.disabled = false; });
  }
  $("shelf").addEventListener("click", onShelfAct);
  $("shelf").addEventListener("click", function (e) {
    var b = e.target.closest("[data-copy]");
    if (b) copyHere(b.getAttribute("data-copy"));
  });
  $("shelf").addEventListener("keydown", function (ev) { if (ev.key === "Enter" || ev.key === " ") { if (ev.target.getAttribute("data-act") === "view") { ev.preventDefault(); onShelfAct(ev); } } });
  /* long-press on a row = enter select mode and tick that row. From there every tap on the row's header
     toggles its tick (onShelfAct catches the data-act="view" click, selMode branch). The click that
     follows the finger's release after a long-press is swallowed so the same row isn't un-ticked
     right away. 2026-12-07. */
  (function () {
    var timer = 0, armedKey = "", startX = 0, startY = 0, swallow = false;
    function cancel() { clearTimeout(timer); timer = 0; armedKey = ""; }
    $("shelf").addEventListener("pointerdown", function (ev) {
      if (ev.pointerType === "mouse" && ev.button !== 0) return;
      var row = ev.target.closest(".item"); if (!row) return;
      if (ev.target.closest(".acts, .pick, button, a, input, textarea, .text")) return;
      var key = row.getAttribute("data-key") || ""; if (!key) return;
      armedKey = key; startX = ev.clientX; startY = ev.clientY;
      timer = setTimeout(function () {
        if (navigator.vibrate) { try { navigator.vibrate(12); } catch (e) { /* ignored */ } }
        selMode = true;
        picked[armedKey] = 1;
        swallow = true;
        armedKey = "";
        renderShelf();
      }, 420);
    });
    $("shelf").addEventListener("pointermove", function (ev) {
      if (!timer) return;
      if (Math.abs(ev.clientX - startX) > 8 || Math.abs(ev.clientY - startY) > 8) cancel();
    });
    ["pointerup", "pointercancel", "pointerleave"].forEach(function (name) { $("shelf").addEventListener(name, cancel); });
    /* capture-phase click: eat exactly one click that is the release of a long-press */
    $("shelf").addEventListener("click", function (ev) {
      if (!swallow) return;
      swallow = false;
      ev.stopPropagation();
      ev.preventDefault();
    }, true);
  })();
  $("shelf").addEventListener("change", function (ev) {
    var c = ev.target.closest("input.pick");
    if (!c) return;
    var key = c.getAttribute("data-pick");
    if (c.checked) picked[key] = 1; else delete picked[key];
    var row = c.closest(".item");
    if (row) row.classList.toggle("sel", c.checked);
    renderSelbar();
  });
  /* select many + Delete (replaces Clear shelf): asks once, then the PC deletes them (files to its trash) */
  function deletePhone(keys) {
    var bad = 0, chain = Promise.resolve();
    keys.forEach(function (k) {
      deleting["p:" + k] = -1;
      chain = chain.then(function () {
        return api("POST", "/api/admin/drive/delete", { name: k }).catch(function () { bad++; delete deleting["p:" + k]; });
      });
    });
    renderShelf();
    return chain.then(function () {
      if (bad) toast(bad + (bad === 1 ? " file" : " files") + " on the desk phone couldn't be deleted.", true);
      return driveAfterChange();
    }).then(function () {
      keys.forEach(function (k) { delete deleting["p:" + k]; });
      renderShelf();
      return bad;
    });
  }
  $("sel-none").addEventListener("click", function () { picked = {}; selMode = false; renderShelf(); });
  $("sel-del").addEventListener("click", function () {
    var keys = pickedKeys(), n = keys.length;
    if (!n) return;
    ask("Delete " + n + (n === 1 ? " item?" : " items?"), "Notes are removed; files go to the PC's trash (their links stop working).", "Delete", function () {
      var shelfIds = keys.filter(function (k) { return k.indexOf("s:") === 0; }).map(function (k) { return k.slice(2); });
      var phoneKeys = keys.filter(function (k) { return k.indexOf("p:") === 0; }).map(function (k) { return k.slice(2); });
      picked = {};
      var bad = 0, chain = Promise.resolve();
      shelfIds.forEach(function (id) {
        deleting[id] = -1;
        chain = chain.then(function () {
          return api("POST", "/api/share/delete", { id: id }).then(function () {
            items = items.filter(function (i) { return i.id !== id; });
          }).catch(function () { bad++; }).then(function () { delete deleting[id]; });
        });
      });
      renderShelf();
      chain.then(function () { return phoneKeys.length ? deletePhone(phoneKeys) : 0; }).then(function (b) {
        bad += b || 0;
        saveShelf();
        renderShelf();
        toast(bad ? (n - bad) + " deleted, " + bad + " couldn't be deleted." : n + (n === 1 ? " item deleted" : " items deleted"), !!bad);
        refresh();
      });
    });
  });

  /* delete = gone from the list at once, with Undo for 5 s; then the PC deletes it (also if the page closes) */
  function removeLater(item) {
    var timer = setTimeout(function () { reallyDelete(item.id); }, 5000);
    deleting[item.id] = timer;
    renderShelf();
    toast(item.kind === "text" ? "Note deleted" : "Deleted " + item.name, false, {
      label: "Undo", run: function () { clearTimeout(deleting[item.id]); delete deleting[item.id]; renderShelf(); }
    });
  }
  function reallyDelete(id, keepalive) {
    if (!(deleting[id] > 0)) return;
    clearTimeout(deleting[id]);
    deleting[id] = -1;
    api("POST", "/api/share/delete", { id: id }, { keepalive: !!keepalive }).then(function () {
      delete deleting[id];
      items = items.filter(function (i) { return i.id !== id; });
      saveShelf();
      renderShelf();
    }).catch(function (e) {
      delete deleting[id];
      if (pageVisible()) toast(e.message, true);
      renderShelf();
    });
  }
  function flushDeletes() { Object.keys(deleting).forEach(function (id) { reallyDelete(id, true); }); }
  window.addEventListener("pagehide", flushDeletes);

  function copyHere(text) {
    if (navigator.clipboard && window.isSecureContext) {
      navigator.clipboard.writeText(text).then(function () { toast("Copied"); }, function () { copyOld(text); });
    } else copyOld(text);
  }
  function copyOld(text) {            // plain http on the LAN: no Clipboard API, the old way still works
    var t = document.createElement("textarea");
    t.value = text; t.setAttribute("readonly", ""); t.style.position = "fixed"; t.style.opacity = "0";
    document.body.appendChild(t); t.select();
    var ok = false;
    try { ok = document.execCommand("copy"); } catch (e) { ok = false; }
    document.body.removeChild(t);
    toast(ok ? "Copied" : "Couldn't copy here", !ok);
  }
  $("shelf-retry").addEventListener("click", function () { wake(); });

  /* ------------------------------------------------------------ preview */
  var viewerOpen = false, previewItem = null, previewFailed = false;
  /* item: a shelf item ({id, name}) or a desk-phone Drive file ({name, src, dl}: no "Open on PC") */
  function viewSrc(item) { return item.src || "/api/share/file/" + encodeURIComponent(item.id); }
  function openViewer(item) {
    var dl = item.dl || viewSrc(item) + "?dl=1";
    previewItem = item;
    $("viewer-name").textContent = item.name;
    $("viewer-acts").innerHTML = '<a class="b" href="' + esc(dl) + '" download="' + esc(item.name) + '">' + svg("dl") + "Save to phone</a>" +
      (item.src ? "" : '<button class="b" type="button" id="viewer-open">' + svg("pc") + "Open on PC</button>");
    if (!item.src) $("viewer-open").addEventListener("click", function () { openOnPC(item.id, this); });
    $("viewer").hidden = false;
    viewerOpen = true;
    loadPreview();
    try { history.pushState({ viewer: 1 }, ""); } catch (e) { /* old browser */ }
    setTimeout(function () { if (viewerOpen) { $("viewer").classList.add("on"); $("viewer-close").focus(); } }, 10);
  }
  function loadPreview() {
    var k = kindOf(previewItem.name), src = viewSrc(previewItem);
    var body = $("viewer-body"), status = $("preview-status");
    previewFailed = false;
    status.hidden = false;
    $("preview-retry").hidden = true;
    $("preview-text").textContent = "Loading preview…";
    if (k === "image") body.innerHTML = '<img alt="' + esc(previewItem.name) + '">';
    else if (k === "video") body.innerHTML = '<video controls playsinline preload="metadata"></video>';
    else body.innerHTML = '<div class="viewer-audio">' + svg("audio") + '<audio controls preload="metadata"></audio></div>';
    var media = body.querySelector("img, video, audio");
    media.hidden = true;
    media.addEventListener(k === "image" ? "load" : "loadedmetadata", function () {
      status.hidden = true;
      media.hidden = false;
    });
    media.addEventListener("error", function () {
      media.hidden = true;
      previewFailed = true;
      status.hidden = false;
      $("preview-text").textContent = online === false ? "Preview will retry when the PC reconnects." : "Couldn't load this preview. You can still try saving the file.";
      $("preview-retry").hidden = false;
    });
    if (online === false) media.dispatchEvent(new Event("error"));
    else media.src = src;
  }
  $("preview-retry").addEventListener("click", loadPreview);
  function closeViewer(fromHistory) {
    if (!viewerOpen) return;
    viewerOpen = false;
    $("viewer").classList.remove("on");
    var media = $("viewer-body").querySelector("video, audio");
    if (media) media.pause();
    setTimeout(function () { if (!viewerOpen) { $("viewer").hidden = true; $("viewer-body").innerHTML = ""; } }, 180);
    if (!fromHistory) goBack();
  }
  $("viewer-close").addEventListener("click", function () { closeViewer(false); });
  window.addEventListener("popstate", function () {
    if (skipPop) { skipPop--; return; }
    if (viewerOpen) closeViewer(true);
    else if (sheetOpen) closeSheet(true);
    else if (layers.length) layers.pop()(true);
  });
  document.addEventListener("keydown", function (ev) {
    if (ev.key !== "Escape") return;
    if (viewerOpen) closeViewer(false);
    else if (sheetOpen) closeSheet();
    else if (layers.length) layers[layers.length - 1](false);
  });

  /* ------------------------------------------------------------ send */
  function openOnPC(id, button) {
    button.disabled = true;
    api("POST", "/api/share/open", { id: id }).then(function (j) { toast(j.text || "Opened on the PC"); })
      .catch(function (e) { toast(e.message, true); }).then(function () { button.disabled = false; });
  }
  /* Measure inactivity so a large, steadily progressing transfer can finish. */
  function uploadWatch(xhr, progress) {
    var idle;
    function arm() {
      clearTimeout(idle);
      idle = setTimeout(function () { xhr.abort(); }, 90000);
    }
    xhr.upload.onprogress = function (event) { arm(); progress(event); };
    xhr.addEventListener("loadend", function () { clearTimeout(idle); });
    arm();
  }
  function upload(file, row) {
    return new Promise(function (resolve) {
      if (!row) {
        row = document.createElement("div");
        $("uploads").appendChild(row);
      }
      row.className = "up";
      row.innerHTML = '<div class="row"><span class="up-name" dir="auto">' + esc(file.name) +
        '</span><span class="up-pct">Sending…</span></div><progress max="100" aria-label="Upload progress for ' + esc(file.name) + '"></progress>';
      var pct = row.querySelector(".up-pct"), bar = row.querySelector("progress");
      var x = new XMLHttpRequest();
      x.open("POST", "/api/share/upload?side=phone&name=" + encodeURIComponent(file.name));
      x.setRequestHeader("Content-Type", "application/octet-stream");
      uploadWatch(x, function (e) {
        if (!e.lengthComputable) return;
        var p = Math.round(e.loaded * 100 / e.total);
        bar.value = p; pct.textContent = p < 100 ? p + "%" : "Saving…";
      });
      function failed(msg) {
        row.className = "up fail";
        pct.textContent = msg || "Didn't send";
        bar.hidden = true;
        if (online !== false) mood("alert", 2400);
        var acts = document.createElement("div");
        acts.className = "up-acts";
        acts.innerHTML = '<button class="b sm" type="button" data-up="retry">' + svg("retry") + 'Retry</button>' +
          '<button class="b sm ghost" type="button" data-up="drop">Dismiss</button>';
        row.appendChild(acts);
        acts.querySelector('[data-up="retry"]').addEventListener("click", function () {
          upload(file, row).then(function (ok) { if (ok) { toast("Sent to the PC"); mood("happy", 2000); refresh(); } });
        });
        acts.querySelector('[data-up="drop"]').addEventListener("click", function () { row.remove(); });
        resolve(false);
      }
      x.onload = function () {
        var reply = {};
        try { reply = JSON.parse(x.responseText) || {}; } catch (e) { /* unexpected response */ }
        if (x.status < 200 || x.status >= 300 || !reply.item || !reply.item.id) {
          failed(reply.text || ("Couldn't confirm the upload (" + x.status + "). Check the shelf before retrying.")); return;
        }
        row.className = "up done";
        pct.textContent = "Sent";
        bar.value = 100;
        var acts = document.createElement("div");
        acts.className = "up-acts";
        acts.innerHTML = '<button class="b sm" type="button">' + svg("pc") + 'Open on PC</button>' +
          '<button class="b sm ghost" type="button">Dismiss</button>';
        acts.firstElementChild.onclick = function () { openOnPC(reply.item.id, this); };
        acts.lastElementChild.onclick = function () { row.remove(); };
        row.appendChild(acts);
        resolve(true);
      };
      x.onerror = function () { failed("Lost connection to the PC"); refresh(); };
      x.onabort = function () { failed("Upload stalled. Check the shelf before retrying."); if (pageVisible()) refresh(); };
      x.send(file);
    });
  }
  $("pick").addEventListener("change", function () {
    var pick = $("pick"), files = Array.prototype.slice.call(pick.files || []);
    pick.value = "";
    if (!files.length) return;
    mood("think");
    var ok = 0, chain = Promise.resolve();
    files.forEach(function (f) { chain = chain.then(function () { return upload(f).then(function (r) { ok += r ? 1 : 0; }); }); });
    chain.then(function () {
      var bad = files.length - ok;
      if (ok && !bad) { mood("happy", 2400); toast(ok === 1 ? "Sent to the PC" : ok + " files sent to the PC"); }
      else { mood(online === false ? "off" : "alert", 2400); toast(bad + (bad === 1 ? " upload failed. " : " uploads failed. ") + "Tap Retry to resend.", true); }
      refresh();
    });
  });
  function sendNote() {
    var value = $("note").value, t = value.trim(), btn = $("note-send");
    if (btn.disabled) return;
    if (!t) { $("note").focus(); return; }
    btn.disabled = true;
    api("POST", "/api/share/text", { text: t, side: "phone" }).then(function () {
      if ($("note").value === value) { $("note").value = ""; growNote(); }
      toast("Sent to the PC"); mood("happy", 2000); refresh();
    }).catch(function (e) { toast(e.message + (e.unreachable ? " Your note is still here." : ""), true); })
      .then(function () { btn.disabled = false; });
  }
  function growNote() {                // the note box grows with what's typed (up to 40% of the screen)
    var n = $("note");
    n.style.height = "auto";
    n.style.height = Math.min(n.scrollHeight + 2, window.innerHeight * 0.4) + "px";
  }
  $("note-btn").addEventListener("click", function () {
    var box = $("note-box"), open = box.hidden;
    box.hidden = !open;
    this.setAttribute("aria-expanded", open ? "true" : "false");
    this.classList.toggle("on", open);
    if (open) { $("note").focus(); growNote(); }
  });
  $("note").addEventListener("input", growNote);
  $("note-send").addEventListener("click", sendNote);
  $("note").addEventListener("keydown", function (ev) { if (ev.key === "Enter" && (ev.ctrlKey || ev.metaKey)) { ev.preventDefault(); sendNote(); } });
  $("grab").addEventListener("click", function () {
    var b = $("grab");
    b.disabled = true;
    api("POST", "/api/share/clipboard", {}).then(function () { toast("Got the PC's clipboard"); refresh(); })
      .catch(function (e) { toast(e.message, true); }).then(function () { b.disabled = false; });
  });

  /* ------------------------------------------------------------ Claude & Codex (2026-12-05, user: "make the question
     in the control in the S22 so I can see everything there for the AI"). GET /api/pocket/ai while the page is visible:
     every 4 s while the panel is open, every 10 s behind it (for the ✦ badge and the "needs you" banner), backing off
     while the PC doesn't answer: requests waiting for the user (Allow / Deny / Always, or a question's answers) and each
     session's state. The PC shows its own prompt too; whichever is answered first wins.
     2026-12-08 (user: "find where we should put the AI section because it only has one thing to do"): no tab any more,
     a panel over any tab (#aip). */
  var aiTimer = 0, aiIds = [], aiMisses = 0, aiBusy = false, aiLoaded = false, aiRevision = 0, sessionsHtml = "";
  var aiPanel = false, aiCount = 0;
  var AI_STATE = { working: "Working", waiting: "Needs you", done: "Done, waiting for you", idle: "Idle" };
  function aiOpen() { return pageVisible(); }
  function aiLater() {
    clearTimeout(aiTimer);
    aiTimer = aiOpen() ? setTimeout(loadAI, aiPanel ? backoff(aiMisses) : Math.max(10000, backoff(aiMisses))) : 0;
  }
  function openAI() {
    if (!aiPanel) {
      aiPanel = true;
      $("aip").hidden = false;
      layer(closeAI);
      setTimeout(function () { $("aip").classList.add("on"); }, 10);
    }
    aiMisses = 0;
    loadAI();
  }
  function closeAI(fromHistory) {
    if (!aiPanel) return;
    aiPanel = false;
    $("aip").classList.remove("on");
    setTimeout(function () { if (!aiPanel) $("aip").hidden = true; }, 180);
    if (fromHistory !== true) unlayer(closeAI);
    aiLater();
  }
  $("aip-close").addEventListener("click", function () { closeAI(); });
  $("ai-open").addEventListener("click", openAI);
  $("ai-wait").addEventListener("click", openAI);
  /* the ✦ badge, the banner on every tab and the Jarvis chat list's row: how many requests wait for the user */
  function aiWaiting(asks) {
    aiCount = asks.length;
    $("ai-badge").hidden = !aiCount;
    var who = asks.length ? (asks[0].profile === "codex" ? "Codex" : "Claude") : "";
    $("ai-wait").hidden = !aiCount || aiPanel;
    $("ai-wait-text").textContent = !aiCount ? "" : aiCount > 1 ? aiCount + " requests from Claude & Codex wait for you"
      : who + (asks[0].kind === "question" ? " asks you something" : " needs your OK");
    if (window.SanadChat && window.SanadChat.ai) window.SanadChat.ai(aiCount);
  }
  function loadAI() {
    clearTimeout(aiTimer);
    aiTimer = 0;
    if (!aiOpen() || aiBusy) return;
    aiBusy = true;
    var revision = aiRevision;
    api("GET", "/api/pocket/ai", undefined, { timeout: 8000 }).then(function (d) {
      if (revision !== aiRevision) return;
      if (!Array.isArray(d.asks) || !Array.isArray(d.sessions)) throw new Error("The PC returned an unreadable AI list.");
      aiMisses = 0;
      $("ai-note").hidden = true;
      renderAI(d);
      aiLoaded = true;
      aiWaiting(d.asks);
    }).catch(function (e) {
      if (revision !== aiRevision) return;
      aiMisses++;
      aiProblem(e);
    }).then(function () {
      aiBusy = false;
      if (revision !== aiRevision) loadAI(); else aiLater();
    });
  }
  function aiProblem(e) {
    if (aiLoaded) {                            // keep what was there, and say it may be old
      $("ai-note").hidden = false;
      $("ai-note").textContent = e.unreachable ? "Can't reach the PC right now. This updates by itself when it answers."
        : "Couldn't update: " + e.message;
      return;
    }
    $("ai-asks").innerHTML = '<div class="ai-none"><p>' + (e.unreachable ? "Waiting for the PC. Requests from Claude and Codex show here as soon as it answers."
      : "Couldn't load the AI requests: " + esc(e.message)) + '</p><button class="b sm" type="button" data-ai-retry>' + svg("retry") + "Try again</button></div>";
    $("ai-sessions").innerHTML = "";
  }
  function aiAgo(ts) {
    var s = Date.now() / 1000 - ts;
    return s < 60 ? "now" : s < 3600 ? Math.floor(s / 60) + " min ago" : Math.floor(s / 3600) + " h ago";
  }
  function aiWho(x) { return x.agent_name || (x.kind === "codex" || x.profile === "codex" ? "Codex" : "Claude"); }
  function renderAI(d) {
    var asks = d.asks, sessions = d.sessions, root = $("ai-asks");
    var ids = asks.map(function (a) { return a.id; });
    if (!aiLoaded || !aiIds.length || !ids.length) {
      if (!aiLoaded || aiIds.length || ids.length) root.innerHTML = asks.length ? asks.map(aiAsk).join("") :
        '<p class="ai-none">Nothing is waiting for you.</p>';
    } else {
      // The hub returns oldest first. Keep existing cards mounted, including draft answers and focus.
      Array.prototype.forEach.call(root.querySelectorAll("[data-aid]"), function (card) {
        if (ids.indexOf(card.getAttribute("data-aid")) < 0) card.remove();
      });
      asks.forEach(function (a) { if (aiIds.indexOf(a.id) < 0) root.insertAdjacentHTML("beforeend", aiAsk(a)); });
    }
    aiIds = ids;
    var html = sessions.length ? sessions.map(function (s) {
      return '<div class="ai-sess"><span class="ai-dot ' + esc(s.state) + '"></span><div class="ai-sess-t"><b>' +
        esc(aiWho(s) + (s.project ? " · " + s.project : "")) + "</b><small>" +
        esc((AI_STATE[s.state] || s.state || "") + " · " + aiAgo(s.ts) + (s.prompt ? " · " + s.prompt : "")) +
        "</small></div></div>";
    }).join("") : '<p class="ai-none">No active sessions. Connect an agent in Sanad → Skills &amp; MCP on your PC.</p>';
    if (sessionsHtml !== html) { $("ai-sessions").innerHTML = html; sessionsHtml = html; }
  }
  function aiAsk(a) {
    var who = a.profile === "codex" ? "Codex" : "Claude";
    var head = '<div class="ai-ask" data-aid="' + esc(a.id) + '" data-who="' + esc(who) + '"><div class="ai-ask-h"><b>' + esc(who) +
      (a.kind === "question" ? " asks you" : " wants to " + esc(String(a.title || "do something").toLowerCase())) + "</b><small>" +
      esc(a.project || "") + "</small></div>";
    if (a.kind === "question") {
      return head + (a.questions || []).map(function (q, qi) {
        return '<div class="ai-q" data-q="' + qi + '"><p>' + esc(q.question) + "</p>" +
          '<div class="ai-opts">' + (q.options || []).map(function (o) {
            return '<button type="button" class="b ai-opt" data-multi="' + (q.multi ? 1 : 0) + '" aria-pressed="false">' + esc(o) + "</button>";
          }).join("") + "</div>" +
          '<label class="sr" for="ai-own-' + esc(a.id) + "-" + qi + '">Your own answer</label>' +
          '<input type="text" class="ai-own" id="ai-own-' + esc(a.id) + "-" + qi + '" placeholder="Or type your own answer" autocomplete="off"></div>';
      }).join("") + '<div class="acts"><button type="button" class="b" data-ai="skip">Answer on PC</button>' +
        '<button type="button" class="b primary" data-ai="answer">Send answer</button></div></div>';
    }
    return head + (a.detail ? '<pre class="ai-detail">' + esc(a.detail) + "</pre>" : "") +
      (a.description ? '<p class="ai-why">' + esc(a.description) + "</p>" : "") +
      '<div class="acts"><button type="button" class="b" data-ai="deny">Deny</button>' +
      (a.always ? '<button type="button" class="b" data-ai="always" title="' + esc(a.always) + '">Always</button>' : "") +
      '<button type="button" class="b primary" data-ai="allow">Allow</button></div>' +
      (a.always ? '<small class="ai-why">Always = also allow ' + esc(a.always) + " from now on.</small>" : "") + "</div>";
  }
  $("ai-asks").addEventListener("click", function (ev) {
    if (ev.target.closest("[data-ai-retry]")) { aiMisses = 0; loadAI(); return; }
    var opt = ev.target.closest(".ai-opt");
    if (opt) {                                   // pick an answer (one, or several for a multi-choice question)
      var box = opt.parentNode;
      if (opt.getAttribute("data-multi") !== "1") {
        var all = box.querySelectorAll(".ai-opt");
        for (var i = 0; i < all.length; i++) if (all[i] !== opt) { all[i].classList.remove("on"); all[i].setAttribute("aria-pressed", "false"); }
      }
      opt.classList.toggle("on");
      opt.setAttribute("aria-pressed", opt.classList.contains("on") ? "true" : "false");
      return;
    }
    var b = ev.target.closest("[data-ai]");
    if (!b || b.disabled) return;
    var card = b.closest(".ai-ask"), aid = card.getAttribute("data-aid"), op = b.getAttribute("data-ai");
    var who = card.getAttribute("data-who") || "Claude", body;
    if (op === "answer") {
      var answers = Object.create(null), missing = false, qs = card.querySelectorAll(".ai-q");
      for (var k = 0; k < qs.length; k++) {
        var text = qs[k].querySelector("p").textContent, own = qs[k].querySelector(".ai-own").value.trim();
        var on = qs[k].querySelectorAll(".ai-opt.on"), picked = [];
        for (var m = 0; m < on.length; m++) picked.push(on[m].textContent);
        var ans = own || picked.join(", ");
        if (!ans) missing = true; else answers[text] = ans;
      }
      if (missing) { toast("Pick or type an answer for each question", true); return; }
      body = { answers: answers };
    }
    var btns = card.querySelectorAll("[data-ai]");
    for (var n = 0; n < btns.length; n++) btns[n].disabled = true;   // one answer per card, no double taps
    api("POST", "/api/approval/" + encodeURIComponent(aid) + "/" + op, body).then(function () {
      toast(op === "deny" ? "Told " + who + " no" : op === "answer" ? "Sent to " + who : op === "skip" ? "Continue on the PC" : "Allowed");
      card.hidden = true;
      aiRevision++;
      loadAI();
    }, function (e) {
      for (var n2 = 0; n2 < btns.length; n2++) btns[n2].disabled = false;
      if (e.unreachable) { toast("Couldn't reach the PC. Try again.", true); return; }   // still waiting: keep the card
      toast(e.refused ? "This request may have expired or been answered already." : e.message, true);
      if (e.refused) { aiRevision++; loadAI(); }
    });
  });

  /* ------------------------------------------------------------ pull down to refresh */
  var ptr = $("ptr"), startY = -1, pulled = 0;
  document.addEventListener("touchstart", function (ev) {
    startY = (window.scrollY <= 0 && ev.touches.length === 1 && !viewerOpen && !sheetOpen && !layers.length &&
      curTab !== "jarvis") ? ev.touches[0].clientY : -1;          /* the Jarvis chat scrolls by itself: no pull-to-refresh */
    pulled = 0;
  }, { passive: true });
  document.addEventListener("touchmove", function (ev) {
    if (startY < 0) return;
    pulled = Math.max(0, Math.min(120, (ev.touches[0].clientY - startY) * 0.5));
    if (window.scrollY > 0) pulled = 0;
    ptr.style.transform = "translate(-50%," + (pulled - 48) + "px) rotate(" + (pulled * 3) + "deg)";
    ptr.classList.toggle("ready", pulled >= 64);
  }, { passive: true });
  document.addEventListener("touchend", function () {
    if (startY < 0) return;
    startY = -1;
    if (pulled >= 64) {
      ptr.classList.add("spin");
      ptr.style.transform = "translate(-50%,16px)";
      wake().then(function () {
        setTimeout(function () { ptr.classList.remove("spin", "ready"); ptr.style.transform = ""; }, 300);
      });
    } else { ptr.classList.remove("ready"); ptr.style.transform = ""; }
  });
  $("reload").addEventListener("click", function () {
    var b = $("reload");
    b.classList.add("spin");
    wake().then(function () {
      setTimeout(function () { b.classList.remove("spin"); }, 300);
    });
  });
  $("banner-retry").addEventListener("click", function () {
    var b = $("banner-retry");
    b.disabled = true;
    b.textContent = "Trying…";
    wake().then(function () { b.disabled = false; b.textContent = "Retry"; });
  });

  /* ------------------------------------------------------------ Drive (2026-12-04, user: "give me access to the drive
     in my phone so I can open it, and make the links too"): /api/admin/drive, the same as /admin -> Files -> Drive links.
     Open = the file or folder page in the phone's browser, with the owner pass (?a=, the server's own cookie value) so
     no password is asked. Copy link = only the public link (and its password): the owner pass never leaves the phone. */
  var drv = null, drvBusy = null, driveNext = 0, driveMisses = 0, driveLinksSig = "", driveRowsHtml = {};
  function phoneOk() { return !!(drv && drv.phone && drv.phone.ok); }
  /* New shared folder: "Kept on the desk phone" is greyed out while the desk phone isn't connected (2026-12-07: the
     Keep on switch moved into the form, the same choice as /admin's form) */
  function renderKeep() {
    var ok = phoneOk(), opt = $("dv-to").querySelector('option[value="phone"]');
    opt.disabled = !ok;
    if (!ok && $("dv-to").value === "phone") $("dv-to").value = "pc";
    $("dv-new").disabled = !drv || !drv.enabled || !drv.running;
  }
  function linkPath(u) { return String(u || "").replace(/^https?:\/\/[^\/]+/, ""); }
  function ownerUrl(x) {
    var url = String(x.url), path = linkPath(url);
    var base = !away && drv && drv.port ? "http://" + location.hostname + ":" + drv.port   // at home: straight over the LAN
      : url.slice(0, url.length - path.length);                                              // away: the public https link
    return base + path + (x.auth ? (path.indexOf("?") < 0 ? "?" : "&") + "a=" + encodeURIComponent(x.auth) : "");
  }
  function shareText(x) { return x.pin ? x.url + "\nPassword: " + x.pin : x.url; }
  /* Open: inside the Sanad app the Drive page opens in the app's own Drive screen (user, 2026-12-04: "it has to be in
     the same app", it used to jump to Chrome); in a plain browser it stays a normal link in a new tab */
  var appVer = /SanadPocket\/(\d+)\.(\d+)/.exec(navigator.userAgent);
  var IN_APP = !!appVer && +appVer[1] * 100 + +appVer[2] >= 104;   /* the Drive screen came in Sanad 1.4; older: the browser */
  function openLink(x) {
    return IN_APP ? '<a class="b" href="sanad-pocket:drive?u=' + encodeURIComponent(ownerUrl(x)) + '">'
      : '<a class="b" href="' + esc(ownerUrl(x)) + '" target="_blank" rel="noopener noreferrer">';
  }
  function driveState(d) {
    if (!d.enabled) return "Links are off on the PC (Admin → Files).";
    if (!d.running) return "Drive's server isn't running on the PC" + (d.error ? ": " + d.error : ".");
    var https = d.https && d.https.on;
    return (https ? "Links work from anywhere (HTTPS)" : d.mapped ? "Links work from anywhere" :
      "Links work at home; outside needs the router port") + " · " + size(d.free) + " free on the PC";
  }
  function driveRow(x, folder) {   /* a shared folder (files are rows of the one list: shelfRow / phoneRow) */
    var tags = (x.pin ? ' <span class="tag lock">Password</span>' : "") + (x.expired ? ' <span class="tag off">Expired</span>' : "") +
      (folder && !x.open && !x.expired ? ' <span class="tag off">Closed</span>' : "") +
      (x.where === "phone" ? ' <span class="tag">On the phone</span>' : "");
    var meta = folder
      ? (x.count || 0) + (x.count === 1 ? " file" : " files") + " · " + size(x.received || 0) + (x.last ? " · " + when(x.last * 1000) : "")
      : (x.dir ? "Folder" : size(x.size)) + " · " + (x.downloads || 0) + (x.downloads === 1 ? " download" : " downloads");
    var icon = folder || x.dir ? "folder" : iconFor(kindOf(x.name));
    var dead = x.expired || x.off || !x.url;
    return '<div class="item"><div class="head"><div class="thumb">' + svg(icon) + "</div>" +
      '<div class="meta"><span class="name" dir="auto">' + esc(x.name) + "</span><small>" + esc(meta) + tags + "</small></div></div>" +
      (dead ? "" : '<div class="acts">' + openLink(x) + svg("open") + "Open</a>" +
      '<button class="b" type="button" data-copy="' + esc(shareText(x)) + '">' + svg("link") + "Copy link</button></div>") + "</div>";
  }
  function renderDrive() {
    if (!drv) return;
    $("dv-state").textContent = driveState(drv);
    $("dv-error").hidden = true;
    renderKeep();
    var reqs = (drv.requests || []).slice().sort(function (a, b) { return (b.last || b.created || 0) - (a.last || a.created || 0); });
    $("dv-fcount").textContent = reqs.length || "";
    renderDriveRows("dv-folders", reqs.length ? reqs.map(function (r) { return driveRow(r, true); }).join("")
      : '<p class="shelf-notice">No shared folders yet.</p>');
    /* the one list shows links (PC files) and the desk phone's files: redraw it when either changes */
    var sig = JSON.stringify(drv.files.filter(function (f) { return !f.dir; }).map(function (f) {
      return [f.where, f.key, f.off, f.expired, f.url, f.pin, f.size, f.mtime];
    }).sort(function (a, b) { return String(a[1]).localeCompare(String(b[1])); }));
    if (loaded && driveLinksSig !== sig) renderShelf();
    driveLinksSig = sig;
    $("dv-folders").setAttribute("aria-busy", "false");
  }
  function renderDriveRows(id, html) {
    if (driveRowsHtml[id] === html) return;
    driveRowsHtml[id] = html;
    $(id).innerHTML = html;
  }
  function driveProblem(e) {
    driveNext = Date.now() + backoff(++driveMisses);
    $("dv-folders").setAttribute("aria-busy", "false");
    if (drv) {                                 // the list from before stays (Copy link works without the PC)
      $("dv-state").textContent = e.unreachable ? "Offline · Drive list from before. It updates by itself." : "Couldn't update Drive: " + e.message;
      return;
    }
    $("dv-state").textContent = "Drive isn't reachable right now.";
    $("dv-error").hidden = false;
    $("dv-error-title").textContent = e.unreachable ? "Waiting for the PC" : "Couldn't load Drive";
    $("dv-error-text").textContent = e.unreachable ? "Your links and shared folders show here as soon as it answers." : e.message;
    renderDriveRows("dv-folders", '<p class="shelf-notice">Shared folders are unavailable.</p>');
  }
  /* returns the request in flight when one is already running, so callers (Get link, a new folder) see its result */
  function loadDrive() {
    if (drvBusy) return drvBusy;
    drvBusy = api("GET", "/api/admin/drive", undefined, { timeout: 20000 }).then(function (d) {
      if (!Array.isArray(d.files) || !Array.isArray(d.requests)) throw new Error("The PC returned an unreadable Drive list.");
      drv = d;
      driveMisses = 0;
      driveNext = Date.now() + ((d.jobs || []).some(function (job) { return job.what === "upload"; }) ? 8000 : 30000);
      renderDrive();
    }).catch(driveProblem).then(function () { drvBusy = null; });
    return drvBusy;
  }
  function driveAfterChange() { return drvBusy ? drvBusy.then(loadDrive) : loadDrive(); }
  $("dv-retry").addEventListener("click", function () { loadDrive(); });
  $("dv-folders").addEventListener("click", function (e) {
    var b = e.target.closest("[data-copy]");
    if (b) copyHere(b.getAttribute("data-copy"));
  });
  $("dv-new").addEventListener("click", function () {
    var f = $("dv-form"), open = f.hidden;
    f.hidden = !open;
    this.setAttribute("aria-expanded", open ? "true" : "false");
    if (open) $("dv-name").focus();
  });
  $("dv-form").addEventListener("submit", function (e) {
    e.preventDefault();
    var btn = this.querySelector("button[type=submit]");
    if (btn.disabled) return;
    btn.disabled = true;
    var to = $("dv-to").value === "phone" && phoneOk() ? "phone" : "pc";
    api("POST", "/api/admin/drive/req-new", { name: $("dv-name").value.trim(), max_gb: +$("dv-gb").value, to: to,
      manage: $("dv-manage").checked, pin: $("dv-pin").value.trim() }).then(function (j) {
      $("dv-form").hidden = true;
      $("dv-new").setAttribute("aria-expanded", "false");
      $("dv-name").value = "";
      $("dv-pin").value = "";
      return driveAfterChange().then(function () {
        var made = ((drv && drv.requests) || []).filter(function (r) { return r.id === j.id; })[0];
        if (made && made.url) toast("Shared folder ready", false, { label: "Copy link", run: function () { copyHere(shareText(made)); } }, 8000);
        else toast(j.text || "Shared folder created");
        mood("happy", 2000);
      });
    }).catch(function (err) { toast(err.message, true); }).then(function () { btn.disabled = false; });
  });

  /* ------------------------------------------------------------ tabs + timers */
  function showTab(name) {
    if (name === "control") { openAI(); return; }      /* a notification tap (the app clicks this button) or #control */
    name = embed ? "jarvis" : name === "network" || name === "jarvis" ? name : "share";
    curTab = name;
    document.documentElement.setAttribute("data-tab", name);
    if (window.SanadChat && window.SanadChat.tabbed) window.SanadChat.tabbed(name === "jarvis");
    Array.prototype.forEach.call(document.querySelectorAll(".tabs button"), function (x) {
      var on = x.getAttribute("data-tab") === name;
      x.classList.toggle("on", on);
      if (on) x.setAttribute("aria-current", "page"); else x.removeAttribute("aria-current");
    });
    Array.prototype.forEach.call(document.querySelectorAll(".tab"), function (s) { s.classList.toggle("on", s.id === "tab-" + name); });
    if (!embed) { try { localStorage.setItem("pocket-tab", name); } catch (e) { /* private mode */ } }
    if (!pageVisible()) return;
    if (name === "network") { if (window.SanadNet) window.SanadNet.show(); }
    else if (name === "jarvis") { if (window.SanadChat) window.SanadChat.show(); }
    else loadDrive();
  }
  /* the Network tab lives in pocket-net.js (2026-12-07) and the Jarvis tab in pocket-chat.js (2026-12-08): they borrow
     these instead of copying them */
  window.SanadPocket = { api: api, toast: toast, ask: ask, esc: esc, svg: svg, mood: mood, when: when, copy: copyHere,
    linkify: linkify, visible: pageVisible, tab: function () { return curTab; }, layer: layer, unlayer: unlayer,
    openAI: openAI, aiCount: function () { return aiCount; } };
  Array.prototype.forEach.call(document.querySelectorAll(".tabs button"), function (t) {
    t.addEventListener("click", function () { showTab(t.getAttribute("data-tab")); window.scrollTo(0, 0); });
  });
  /* a notification tap opens /pocket#control (or the app clicks the tab button itself) */
  window.addEventListener("hashchange", function () {
    if (location.hash === "#control" || location.hash === "#jarvis") showTab(location.hash.slice(1));
  });
  $("go-remote").addEventListener("click", function (e) {
    if (online !== false) return;
    e.preventDefault();
    $("banner-retry").focus();
    window.scrollTo(0, 0);
    wake();
  });
  /* asleep (screen off, app in the background): no polls, no animations; awake: ask at once */
  function onVisibility() {
    document.documentElement.classList.toggle("paused", !pageVisible());
    if (!pageVisible()) {
      clearTimeout(pollTimer); pollTimer = 0;
      clearTimeout(aiTimer); aiTimer = 0;
    } else wake();
  }
  document.addEventListener("visibilitychange", onVisibility);
  window.addEventListener("pagehide", function () { pageAway = true; onVisibility(); });
  window.addEventListener("pageshow", function (ev) { pageAway = false; if (ev.persisted) onVisibility(); });
  window.addEventListener("online", function () { wake(); });                         // Wi-Fi / mobile data is back
  window.addEventListener("offline", function () { if (setOnline(false)) renderShelf(); });

  /* the sky (2026-12-07, user: "make the same cloud patterns in the phone app"): the identity board's Cloud pattern,
     the same as the Windows app (admin/17-look.js) and the desk phone (app.js skyPattern). Laid out once per screen
     size from a fixed seed, then copied one screen to the right so pocket.css can slide it left forever. */
  function skyPattern() {
    var track = document.getElementById("sky-track");
    if (!track) return;
    var w = window.innerWidth, h = window.innerHeight, seed = 7;
    function rnd() { seed = (seed * 16807) % 2147483647; return (seed - 1) / 2147483646; }
    var cols = Math.max(3, Math.round(w / 150)), rows = Math.max(4, Math.round(h / 150));
    var cw = w / cols, rh = h / rows, one = [];
    for (var r = 0; r < rows; r++) for (var c = 0; c < cols; c++) {
      if (rnd() < 0.18) continue;                          /* gaps, like the board */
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
  var skyW = window.innerWidth, skyResize = 0;
  /* only a real width change lays it out again: the address bar and the keyboard change the height all the time */
  window.addEventListener("resize", function () {
    if (window.innerWidth === skyW) return;
    skyW = window.innerWidth; clearTimeout(skyResize); skyResize = setTimeout(skyPattern, 300);
  });

  var last = location.hash.slice(1), saved = "";
  try { saved = localStorage.getItem("pocket-tab") || ""; } catch (e) { /* private mode */ }
  if (last === "control") {                            /* opened from a notification: the panel over the last tab */
    showTab(saved === "network" || saved === "jarvis" ? saved : "share");
    openAI();
  } else showTab(last === "network" || last === "jarvis" ? last : saved === "network" || saved === "jarvis" ? saved : "share");
  if (saved === "control" && last !== "control" && !embed) openAI();   /* the AI tab was open last time (before 2026-12-08) */
  if (cached) renderShelf();
  if (pageVisible()) { refresh().then(schedule); loadAI(); }     /* loadAI: the ✦ badge / banner on every tab */
  else onVisibility();
})();
