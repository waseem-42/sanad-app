"use strict";
/* Sanad Pocket (2026-12-03, polished 2026-12-04): the S22's app. Share = a shelf of files and notes shared with the PC
   (/api/share*), Control = Ask Jarvis, media keys and the deck buttons (/api/ask, /api/media, /api/buttons).
   Runs in a browser tab or inside the Android app (its WebView adds "SanadPocket/<version>" to the user agent: then
   the header shows the app's menu, a "sanad-pocket:menu" link the app catches). Plain ES2017, no alert()/confirm(). */
(function () {
  var $ = function (id) { return document.getElementById(id); };
  var inApp = /\bSanadPocket\//.test(navigator.userAgent);
  var cloud = $("cloud"), moodTimer = 0, items = [], seen = null, loaded = false, deckStack = [], deckAll = [];
  var deleting = {};
  if (inApp) { document.documentElement.classList.add("in-app"); $("menu").hidden = false; }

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
  function api(method, url, body, opts) {
    var opt = { method: method, headers: {} };
    if (body !== undefined) { opt.headers["Content-Type"] = "application/json"; opt.body = JSON.stringify(body); }
    if (opts && opts.keepalive) opt.keepalive = true;
    var ctl = window.AbortController ? new AbortController() : null;
    var timer = ctl ? setTimeout(function () { ctl.abort(); }, (opts && opts.timeout) || 15000) : 0;
    if (ctl) opt.signal = ctl.signal;
    return fetch(url, opt).then(function (r) {
      clearTimeout(timer);
      return r.json().catch(function () { return {}; }).then(function (j) {
        if (!r.ok || j.ok === false) { var e = new Error(j.text || ("The PC said no (" + r.status + ")")); e.http = r.status; throw e; }
        return j;
      });
    }, function () {
      clearTimeout(timer);
      var e = new Error("The PC didn't answer. Check that it is awake and running Sanad.");
      e.unreachable = true;
      throw e;
    });
  }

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

  /* ------------------------------------------------------------ confirm sheet */
  /* the sheet and the preview each add a history entry, so Android's Back closes them instead of the app */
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
    if (fromHistory !== true) { try { history.back(); } catch (e) { /* nothing to go back to */ } }
  }
  $("sheet-no").addEventListener("click", function () { closeSheet(); });
  $("sheet").addEventListener("click", function (ev) { if (ev.target === $("sheet")) closeSheet(); });
  $("sheet-yes").addEventListener("click", function () { var run = sheetYes; closeSheet(); if (run) run(); });

  function mood(name, ms) {
    cloud.setAttribute("class", "cloud m-" + name);
    clearTimeout(moodTimer);
    if (ms) moodTimer = setTimeout(function () { mood(online ? "idle" : "off"); }, ms);
  }
  function size(n) {
    var u = ["bytes", "KB", "MB", "GB"], i = 0;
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
  var ICON = {
    file: '<path d="M7 3h7l5 5v13H7z"/><path d="M14 3v5h5"/>',
    video: '<rect x="3" y="6" width="13" height="12" rx="2"/><path d="M16 10l5-3v10l-5-3z"/>',
    audio: '<path d="M9 18V6l10-2v12"/><circle cx="7" cy="18" r="2.5"/><circle cx="17" cy="16" r="2.5"/>',
    pdf: '<path d="M7 3h7l5 5v13H7z"/><path d="M14 3v5h5M10 13h5M10 17h5"/>',
    zip: '<path d="M7 3h7l5 5v13H7z"/><path d="M11 3v2h2v2h-2v2h2v2h-2"/>',
    note: '<path d="M5 5h14v10l-5 5H5z"/><path d="M14 20v-5h5M8 9h8M8 12h5"/>',
    dl: '<path d="M12 4v11M7 10l5 5 5-5M5 20h14"/>',
    folder: '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/><path d="M3 11h18"/>', pc: '<rect x="3" y="4" width="18" height="12" rx="2"/><path d="M9 20h6M12 16v4"/>',
    copy: '<rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h2"/>',
    del: '<path d="M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3"/>',
    play: '<path d="M8 5l11 7-11 7z"/>', retry: '<path d="M20 12a8 8 0 1 1-2.34-5.66M20 4v5h-5"/>', x: '<path d="M6 6l12 12M18 6L6 18"/>'
  };
  function svg(name) { return '<svg viewBox="0 0 24 24" aria-hidden="true">' + ICON[name] + "</svg>"; }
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
  function iconFor(k) { return k === "video-nopreview" ? "video" : ICON[k] ? k : "file"; }

  /* ------------------------------------------------------------ connection + shelf */
  var online = null, cached = false, shelfError = "", cacheTime = 0;
  var host = location.hostname, parts = host.split(".");
  var away = (parts.length === 4 && parts[0] === "100" && +parts[1] >= 64 && +parts[1] <= 127) || /\.ts\.net\.?$/i.test(host);
  var cacheKey = "sanad-pocket-shelf-v1";
  function setOnline(ok) {
    var changed = ok !== online;
    online = ok;
    $("status").className = "status " + (ok ? "ok" : "off");
    /* plain words on the first line (2026-12-04); the address is still one long-press away, on the refresh button */
    $("status-text").textContent = ok ? (away ? "Connected from outside the home" : "Connected at home") : "PC not reachable";
    $("status-address").textContent = location.host;
    $("status-address").hidden = true;
    $("reload").title = "Refresh · " + (away ? "Tailscale " : "") + location.host;
    $("banner").hidden = ok;
    $("banner-text").textContent = navigator.onLine === false ? "Your phone is offline. Check Wi-Fi or mobile data." :
      away ? "The PC didn't answer over Tailscale. Check Tailscale and that Sanad is running on the PC." :
        "The PC didn't answer on the local network. Check Wi-Fi and that Sanad is running on the PC.";
    if (changed && !ok) mood("off");
    else if (changed && /m-off/.test(cloud.getAttribute("class"))) mood("idle");
    return changed;
  }
  function saveShelf() {
    cacheTime = Date.now();
    try {
      // Keep a listing only. File contents and notes stay on the PC.
      localStorage.setItem(cacheKey, JSON.stringify({ time: cacheTime, items: items.map(function (i) {
        return { id: i.id, kind: i.kind, name: i.kind === "text" ? "Note" : i.name, from: i.from, size: i.size, t: i.t };
      }) }));
    } catch (e) { /* storage is optional */ }
  }
  try {
    var saved = JSON.parse(localStorage.getItem(cacheKey));
    if (saved && Array.isArray(saved.items)) { cached = true; cacheTime = saved.time; items = saved.items; }
  } catch (e) { /* start with an empty listing */ }
  var refreshing = null;
  function refresh() {
    if (refreshing) return refreshing;
    refreshing = api("GET", "/api/share", undefined, { timeout: 8000 }).then(function (j) {
      if (!Array.isArray(j.items)) throw new Error("The PC returned an unreadable shelf.");
      var changed = setOnline(true) || !!shelfError;
      shelfError = "";
      var fresh = j.items;
      if (seen) {
        var news = fresh.filter(function (i) { return !seen[i.id] && i.from === "pc"; });
        if (news.length) { toast("New from the PC: " + (news[0].kind === "text" ? "a note" : news[0].name)); mood("happy", 2600); }
      }
      seen = {}; fresh.forEach(function (i) { seen[i.id] = 1; });
      var sig = JSON.stringify(fresh), old = JSON.stringify(items);
      items = fresh;
      if (sig !== old || !loaded || changed) { loaded = true; saveShelf(); renderShelf(); }
    }).catch(function (e) {
      var message = e.message;
      var changed = setOnline(!e.unreachable) || shelfError !== message;
      shelfError = message;
      if (changed) renderShelf();
    }).then(function () { refreshing = null; });
    return refreshing;
  }
  function visible() { return items.filter(function (i) { return !deleting[i.id]; }); }
  var renderedAt = 0;
  function renderShelf() {
    var list = visible();
    var offline = online === false, hasListing = loaded || cached;
    var readOnly = offline || !loaded;
    renderedAt = Date.now();
    $("shelf").setAttribute("aria-busy", "false");
    $("shelf-error").hidden = !shelfError || offline && hasListing;
    $("shelf-error-text").textContent = shelfError;
    $("shelf-offline").hidden = !hasListing || !readOnly;
    $("shelf-offline").textContent = (offline ? "Offline" : shelfError ? "Last update" : "Checking connection") +
      " · saved shelf " + when(cacheTime) + (list.length ? "" : " · no items in the last update");
    $("empty").hidden = !loaded || offline || !!shelfError || list.length > 0;
    $("clear").hidden = readOnly || !list.length;
    $("count").textContent = list.length ? String(list.length) : "";
    $("shelf").innerHTML = list.map(function (i) {
      var id = esc(i.id), who = '<span class="from ' + (i.from === "pc" ? "pc" : "phone") + '">' + (i.from === "pc" ? "PC" : "Phone") + "</span>";
      if (i.kind === "text") {
        return '<div class="item" data-id="' + id + '"><div class="head"><div class="thumb">' + svg("note") + '</div>' +
          '<div class="meta"><span class="name">Note</span><small>' + who + when(i.t) + "</small></div></div>" +
          '<div class="text" dir="auto">' + (i.text == null ? "Reconnect to read this note." : linkify(i.text)) + "</div>" +
          (readOnly ? "" : '<div class="acts"><button class="b" data-act="copyhere" type="button">' + svg("copy") + "Copy</button>" +
          '<button class="b" data-act="copy" type="button">' + svg("pc") + "Copy on PC</button>" +
          '<button class="b icon" data-act="delete" type="button" aria-label="Delete note">' + svg("del") + "</button></div>") + "</div>";
      }
      var k = kindOf(i.name), src = "/api/share/file/" + encodeURIComponent(i.id), view = /^(image|video|audio)$/.test(k);
      var thumb = !readOnly && k === "image" ? '<img loading="lazy" alt="" src="' + src + '">' : svg(iconFor(k));
      if (!readOnly && k === "video") thumb += '<span class="play">' + svg("play") + "</span>";
      view = view && !readOnly;
      return '<div class="item" data-id="' + id + '"><div class="head' + (view ? ' viewable" data-act="view" role="button" tabindex="0" aria-label="Preview ' + esc(i.name) + '"' : '"') + '>' +
        '<div class="thumb">' + thumb + "</div>" +
        '<div class="meta"><span class="name" dir="auto">' + esc(i.name) + "</span><small>" + who + size(i.size) + " · " + when(i.t) + "</small></div></div>" +
        (readOnly ? "" : '<div class="acts"><a class="b" href="' + src + '?dl=1" download="' + esc(i.name) + '">' + svg("dl") + "Save</a>" +
        linkButton(i) +
        '<button class="b" data-act="open" type="button">' + svg("pc") + "Open on PC</button>" +
        '<button class="b icon" data-act="delete" type="button" aria-label="Delete ' + esc(i.name) + '">' + svg("del") + "</button></div>") + "</div>";
    }).join("");
  }
  /* a shelf file is a Drive file (2026-12-05): its link. Sent through the shelf = private until Get link. */
  function driveFile(i) {
    return drv && (drv.files || []).filter(function (f) { return f.where === "pc" && f.key === i.name; })[0];
  }
  function linkButton(i) {
    var f = driveFile(i);
    if (!f || f.dir) return "";
    if (f.off) return '<button class="b" data-act="getlink" type="button" title="Make a link other people can open">' + svg("copy") + "Get link</button>";
    return f.expired || !f.url ? "" : '<button class="b" type="button" data-copy="' + esc(shareText(f)) + '">' + svg("copy") + "Copy link</button>";
  }
  function getLink(item, btn) {
    btn.disabled = true;
    api("POST", "/api/admin/drive/link", { name: item.name, on: true }).then(function () {
      return loadDrive();
    }).then(function () {
      var f = driveFile(item);
      if (f && !f.off) toast("The link works now.", false, { label: "Copy link", run: function () { copyHere(shareText(f)); } }, 8000);
    }).catch(function (e) { toast(e.message, true); btn.disabled = false; });
  }
  function itemById(id) { return items.filter(function (i) { return i.id === id; })[0]; }
  function onShelfAct(ev) {
    var btn = ev.target.closest("[data-act]");
    if (!btn) return;
    var row = btn.closest(".item");
    if (!row) return;
    var id = row.getAttribute("data-id"), act = btn.getAttribute("data-act"), item = itemById(id);
    if (!item) return;
    if (act === "copyhere") { copyHere(item.text || ""); return; }
    if (act === "view") { openViewer(item); return; }
    if (act === "delete") { removeLater(item); return; }
    if (act === "open") { openOnPC(id, btn); return; }
    if (act === "getlink") { getLink(item, btn); return; }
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
    if (!deleting[id]) return;
    clearTimeout(deleting[id]);
    delete deleting[id];
    api("POST", "/api/share/delete", { id: id }, { keepalive: !!keepalive }).then(function () {
      items = items.filter(function (i) { return i.id !== id; });
      saveShelf();
      if (!keepalive) renderShelf();
    }).catch(function (e) { if (!keepalive) { toast(e.message, true); renderShelf(); } });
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
  $("clear").addEventListener("click", function () {
    var n = visible().filter(function (i) { return i.kind === "text" || i.shelf; }).length;
    ask("Clear the shelf?", "This removes the " + n + (n === 1 ? " note or file" : " notes and files") + " sent between your phone and the PC. "
      + "Files uploaded with links stay. Removed files wait in the PC's trash.",
      "Clear shelf", function () {
        api("POST", "/api/share/clear", {}).then(function (j) { toast(j.text || "Cleared"); refresh(); })
          .catch(function (e) { toast(e.message, true); });
      });
  });
  $("shelf-retry").addEventListener("click", function () { refresh(); });

  /* ------------------------------------------------------------ preview */
  var viewerOpen = false;
  function openViewer(item) {
    var k = kindOf(item.name), src = "/api/share/file/" + encodeURIComponent(item.id);
    var body = $("viewer-body");
    if (k === "image") body.innerHTML = '<img alt="" src="' + src + '">';
    else if (k === "video") body.innerHTML = '<video controls playsinline preload="metadata" src="' + src + '"></video>';
    else if (k === "audio") body.innerHTML = '<div class="viewer-audio">' + svg("audio") + '<audio controls preload="metadata" src="' + src + '"></audio></div>';
    else return;
    $("viewer-name").textContent = item.name;
    $("viewer-acts").innerHTML = '<a class="b" href="' + src + '?dl=1" download="' + esc(item.name) + '">' + svg("dl") + "Save to phone</a>" +
      '<button class="b" type="button" id="viewer-open">' + svg("pc") + "Open on PC</button>";
    $("viewer-open").addEventListener("click", function () { openOnPC(item.id, this); });
    $("viewer").hidden = false;
    viewerOpen = true;
    try { history.pushState({ viewer: 1 }, ""); } catch (e) { /* old browser */ }
    setTimeout(function () { $("viewer").classList.add("on"); }, 10);
  }
  function closeViewer(fromHistory) {
    if (!viewerOpen) return;
    viewerOpen = false;
    $("viewer").classList.remove("on");
    var media = $("viewer-body").querySelector("video, audio");
    if (media) media.pause();
    setTimeout(function () { $("viewer").hidden = true; $("viewer-body").innerHTML = ""; }, 180);
    if (!fromHistory) { try { history.back(); } catch (e) { /* nothing to go back to */ } }
  }
  $("viewer-close").addEventListener("click", function () { closeViewer(false); });
  window.addEventListener("popstate", function () { if (viewerOpen) closeViewer(true); else closeSheet(true); });
  document.addEventListener("keydown", function (ev) {
    if (ev.key !== "Escape") return;
    if (viewerOpen) closeViewer(false); else closeSheet();
  });

  /* ------------------------------------------------------------ send */
  function openOnPC(id, button) {
    button.disabled = true;
    api("POST", "/api/share/open", { id: id }).then(function (j) { toast(j.text || "Opened on the PC"); })
      .catch(function (e) { toast(e.message, true); }).then(function () { button.disabled = false; });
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
      x.upload.onprogress = function (e) {
        if (!e.lengthComputable) return;
        var p = Math.round(e.loaded * 100 / e.total);
        bar.value = p; pct.textContent = p < 100 ? p + "%" : "Saving…";
      };
      function failed(msg) {
        row.className = "up fail";
        pct.textContent = msg || "Didn't send";
        bar.hidden = true;
        if (online !== false) mood("alert", 2400);
        var acts = document.createElement("div");
        acts.className = "up-acts";
        acts.innerHTML = '<button class="b sm" type="button" data-up="retry">' + svg("retry") + 'Retry</button>' +
          '<button class="b sm ghost" type="button" data-up="drop" aria-label="Dismiss">' + svg("x") + "</button>";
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
          '<button class="b sm ghost" type="button" aria-label="Dismiss">' + svg("x") + "</button>";
        acts.firstElementChild.onclick = function () { openOnPC(reply.item.id, this); };
        acts.lastElementChild.onclick = function () { row.remove(); };
        row.appendChild(acts);
        resolve(true);
      };
      x.onerror = function () { failed("Lost connection to the PC"); refresh(); };
      x.ontimeout = function () { failed("The PC took too long to answer"); refresh(); };
      x.onabort = function () { failed("Upload interrupted"); };
      x.send(file);
    });
  }
  $("pick").addEventListener("change", function () {
    var files = Array.prototype.slice.call(this.files || []);
    this.value = "";
    if (!files.length) return;
    mood("think");
    var ok = 0, chain = Promise.resolve();
    files.forEach(function (f) { chain = chain.then(function () { return upload(f).then(function (r) { ok += r ? 1 : 0; }); }); });
    chain.then(function () {
      var bad = files.length - ok;
      if (ok && !bad) { mood("happy", 2400); toast(ok === 1 ? "Sent to the PC" : ok + " files sent to the PC"); }
      else { mood(online ? "alert" : "off", 2400); toast(bad + (bad === 1 ? " upload failed. " : " uploads failed. ") + "Tap Retry to resend.", true); }
      refresh();
    });
  });
  function sendNote() {
    var t = $("note").value.trim(), btn = $("note-send");
    if (!t) { $("note").focus(); return; }
    btn.disabled = true;
    api("POST", "/api/share/text", { text: t, side: "phone" }).then(function () {
      $("note").value = ""; growNote(); toast("Sent to the PC"); mood("happy", 2000); refresh();
    }).catch(function (e) { toast(e.message, true); }).then(function () { btn.disabled = false; });
  }
  function growNote() {                // the note box grows with what's typed (up to 40% of the screen)
    var n = $("note");
    n.style.height = "auto";
    n.style.height = Math.min(n.scrollHeight + 2, window.innerHeight * 0.4) + "px";
  }
  $("note").addEventListener("input", growNote);
  $("note-send").addEventListener("click", sendNote);
  $("note").addEventListener("keydown", function (ev) { if (ev.key === "Enter" && (ev.ctrlKey || ev.metaKey)) { ev.preventDefault(); sendNote(); } });
  $("grab").addEventListener("click", function () {
    var b = $("grab");
    b.disabled = true;
    api("POST", "/api/share/clipboard", {}).then(function () { toast("Got the PC's clipboard"); refresh(); })
      .catch(function (e) { toast(e.message, true); }).then(function () { b.disabled = false; });
  });

  /* ------------------------------------------------------------ control */
  $("ask").addEventListener("submit", function (ev) {
    ev.preventDefault();
    var t = $("ask-text").value.trim(), b = this.querySelector("button");
    if (!t) { $("ask-text").focus(); return; }
    mood("think", 3000);
    b.disabled = true;
    api("POST", "/api/ask", { text: t }).then(function () { $("ask-text").value = ""; toast("Sanad is on it"); })
      .catch(function (e) { toast(e.message, true); }).then(function () { b.disabled = false; });
  });
  Array.prototype.forEach.call(document.querySelectorAll("[data-media]"), function (b) {
    b.addEventListener("click", function () {
      api("POST", "/api/media/" + b.getAttribute("data-media")).then(function (j) {
        if (j.ok === false) toast("Nothing is playing", true);
      }).catch(function (e) { toast(e.http ? "Nothing is playing" : e.message, true); });
    });
  });
  function loadDeck() {
    return api("GET", "/api/buttons").then(function (list) { deckAll = list || []; renderDeck(); }).catch(function () {
      if (deckAll.length) return;
      $("deck").setAttribute("aria-busy", "false");
      $("deck").innerHTML = '<div class="empty wide"><p><b>Couldn\'t load your buttons</b>The PC didn\'t answer.</p>' +
        '<button class="b sm" type="button" id="deck-retry">Try again</button></div>';
      $("deck-retry").addEventListener("click", loadDeck);
    });
  }
  function deckLevel() { return deckStack.length ? deckStack[deckStack.length - 1].buttons || [] : deckAll; }
  function renderDeck() {
    var lvl = deckLevel(), icons = window.SANAD_ICONS || {};
    $("deck").setAttribute("aria-busy", "false");
    $("deck-title").textContent = deckStack.length ? deckStack[deckStack.length - 1].label || "Folder" : "Buttons";
    $("deck-back").hidden = !deckStack.length;
    $("deck").innerHTML = lvl.length ? lvl.map(function (b, n) {
      var ic = icons[b.buttons ? "folder" : b.icon] || icons[b.icon] || icons.dot || "";
      return '<button class="key' + (b.color ? " k-" + esc(b.color) : "") + (b.state ? " on" : "") + '" type="button" data-n="' + n + '">' +
        '<svg viewBox="0 0 24 24" aria-hidden="true">' + ic + "</svg><span>" + esc(b.label || "") + "</span></button>";
    }).join("") : '<p class="hint wide">No buttons yet. Add them on the PC: Sanad → Buttons.</p>';
  }
  var holdTimer = 0, held = false;
  function keyOf(ev) { return ev.target.closest(".key"); }
  $("deck").addEventListener("pointerdown", function (ev) {
    var k = keyOf(ev); if (!k) return;
    held = false;
    var b = deckLevel()[+k.getAttribute("data-n")];
    if (b && b.hold) holdTimer = setTimeout(function () { held = true; press(b, true, k); }, 550);
  });
  ["pointerup", "pointerleave", "pointercancel"].forEach(function (e) {
    $("deck").addEventListener(e, function () { clearTimeout(holdTimer); });
  });
  $("deck").addEventListener("click", function (ev) {
    var k = keyOf(ev); if (!k || held) return;
    var b = deckLevel()[+k.getAttribute("data-n")];
    if (!b) return;
    if (b.buttons) { deckStack.push(b); renderDeck(); return; }
    press(b, false, k);
  });
  $("deck-back").addEventListener("click", function () { deckStack.pop(); renderDeck(); });
  function press(b, hold, key) {
    if (key) key.classList.add("busy");
    api("POST", "/api/button/" + encodeURIComponent(b.id) + (hold ? "?hold=1" : "")).then(function (j) {
      if (j.text) toast(j.text);
      setTimeout(loadDeck, 400);
    }).catch(function (e) { toast(e.message, true); }).then(function () { if (key) key.classList.remove("busy"); });
  }

  /* ------------------------------------------------------------ Claude & Codex (2026-12-05, user: "make the question
     in the control in the S22 so I can see everything there for the AI"). GET /api/pocket/ai every few seconds while
     the Control tab is open: requests waiting for the user (Allow / Deny / Always, or a question's answers) and each
     session's state. The PC shows its own prompt too; whichever is answered first wins. */
  var aiTimer = 0, aiSig = "", aiPicked = {};
  var AI_STATE = { working: "Working", waiting: "Needs you", done: "Done, waiting for you", idle: "Idle" };
  function aiOpen() { return document.querySelector(".tab.on") && document.querySelector(".tab.on").id === "tab-control" && !document.hidden; }
  function loadAI() {
    clearTimeout(aiTimer);
    if (!aiOpen()) return;
    api("GET", "/api/pocket/ai").then(renderAI, function () {}).then(function () { aiTimer = setTimeout(loadAI, 4000); });
  }
  function aiAgo(ts) {
    var s = Date.now() / 1000 - ts;
    return s < 60 ? "now" : s < 3600 ? Math.floor(s / 60) + " min ago" : Math.floor(s / 3600) + " h ago";
  }
  function renderAI(d) {
    var asks = d.asks || [], sessions = d.sessions || [];
    var sig = JSON.stringify(asks.map(function (a) { return a.id; }));
    if (sig !== aiSig) {                       // redraw the asks only when they change (keeps what's typed / picked)
      aiSig = sig;
      $("ai-asks").innerHTML = asks.length ? asks.map(aiAsk).join("") :
        '<p class="ai-none">Nothing is waiting for you.</p>';
    }
    $("ai-sessions").innerHTML = sessions.length ? sessions.map(function (s) {
      return '<div class="ai-sess"><span class="ai-dot ' + esc(s.state) + '"></span><div class="ai-sess-t"><b>' +
        esc((s.agent_name || (s.kind === "codex" ? "Codex" : "Claude")) + (s.project ? " · " + s.project : "")) + "</b><small>" +
        esc(AI_STATE[s.state] || s.state || "") + " · " + aiAgo(s.ts) + (s.prompt ? " · " + s.prompt : "") +
        "</small></div></div>";
    }).join("") : '<p class="ai-none">No active sessions. Connect an agent in Sanad → Skills &amp; MCP on your PC.</p>';
  }
  function aiAsk(a) {
    var who = a.profile === "codex" ? "Codex" : "Claude";
    var head = '<div class="ai-ask" data-aid="' + esc(a.id) + '"><div class="ai-ask-h"><b>' + esc(who) +
      (a.kind === "question" ? " asks you" : " wants to " + String(a.title || "do something").toLowerCase()) + "</b><small>" +
      esc(a.project || "") + "</small></div>";
    if (a.kind === "question") {
      return head + (a.questions || []).map(function (q, qi) {
        return '<div class="ai-q" data-q="' + qi + '"><p>' + esc(q.question) + "</p>" +
          '<div class="ai-opts">' + (q.options || []).map(function (o) {
            return '<button type="button" class="b ai-opt" data-multi="' + (q.multi ? 1 : 0) + '">' + esc(o) + "</button>";
          }).join("") + "</div>" +
          '<input type="text" class="ai-own" placeholder="Or type your own answer" autocomplete="off"></div>';
      }).join("") + '<div class="acts"><button type="button" class="b" data-ai="deny">Skip</button>' +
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
    var opt = ev.target.closest(".ai-opt");
    if (opt) {                                   // pick an answer (one, or several for a multi-choice question)
      var box = opt.parentNode;
      if (opt.getAttribute("data-multi") !== "1") {
        var all = box.querySelectorAll(".ai-opt");
        for (var i = 0; i < all.length; i++) if (all[i] !== opt) all[i].classList.remove("on");
      }
      opt.classList.toggle("on");
      return;
    }
    var b = ev.target.closest("[data-ai]");
    if (!b) return;
    var card = b.closest(".ai-ask"), aid = card.getAttribute("data-aid"), op = b.getAttribute("data-ai");
    var body;
    if (op === "answer") {
      var answers = {}, missing = false, qs = card.querySelectorAll(".ai-q");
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
    b.disabled = true;
    api("POST", "/api/approval/" + encodeURIComponent(aid) + "/" + op, body).then(function () {
      toast(op === "deny" ? "Told Claude no" : op === "answer" ? "Sent to Claude" : "Allowed");
      card.parentNode.removeChild(card);
      aiSig = "";
      loadAI();
    }, function () {
      b.disabled = false;
      toast("That one was already answered on the PC", true);
      aiSig = "";
      loadAI();
    });
  });
  document.addEventListener("visibilitychange", function () { if (aiOpen()) loadAI(); });

  /* ------------------------------------------------------------ pull down to refresh */
  var ptr = $("ptr"), startY = -1, pulled = 0;
  document.addEventListener("touchstart", function (ev) {
    startY = (window.scrollY <= 0 && ev.touches.length === 1 && !viewerOpen && !sheetOpen) ? ev.touches[0].clientY : -1;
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
      var tab = document.querySelector(".tab.on").id;
      Promise.all([refresh(), tab === "tab-control" ? loadDeck() : null]).then(function () {
        setTimeout(function () { ptr.classList.remove("spin", "ready"); ptr.style.transform = ""; }, 300);
      });
    } else { ptr.classList.remove("ready"); ptr.style.transform = ""; }
  });
  $("reload").addEventListener("click", function () {
    var b = $("reload");
    b.classList.add("spin");
    var tab = document.querySelector(".tab.on").id;
    Promise.all([refresh(), tab === "tab-control" ? loadDeck() : null]).then(function () {
      setTimeout(function () { b.classList.remove("spin"); }, 300);
    });
  });
  $("banner-retry").addEventListener("click", function () { refresh(); });

  /* ------------------------------------------------------------ Drive (2026-12-04, user: "give me access to the drive
     in my phone so I can open it, and make the links too"): /api/admin/drive, the same as /admin -> Files -> Drive links.
     Open = the file or folder page in the phone's browser, with the owner pass (?a=, the server's own cookie value) so
     no password is asked. Copy link = only the public link (and its password): the owner pass never leaves the phone. */
  var drv = null, drvBusy = false;
  /* where new uploads and shared folders keep their files: "pc" or "phone" (the desk phone's storage + card, served by
     the PC over USB), remembered on this device; the phone choice is greyed out while the desk phone isn't connected */
  var drvTo = "pc";
  try { if (localStorage.getItem("pocket-drive-to") === "phone") drvTo = "phone"; } catch (e) { /* private mode */ }
  function phoneOk() { return !!(drv && drv.phone && drv.phone.ok); }
  function keepTo() { return drvTo === "phone" && phoneOk() ? "phone" : "pc"; }
  function renderKeep() {
    var ok = phoneOk(), to = keepTo(), ph = (drv && drv.phone) || {};
    Array.prototype.forEach.call(document.querySelectorAll("#dv-to button"), function (b) {
      var v = b.getAttribute("data-to"), on = v === to;
      b.classList.toggle("on", on);
      b.setAttribute("aria-checked", on ? "true" : "false");
      b.disabled = v === "phone" && !ok;
    });
    $("dv-to-note").textContent = !drv ? "" : drvTo === "phone" && !ok
      ? "The desk phone isn't connected to the PC, so files are kept on the PC for now."
      : to === "phone" ? size(ph.free) + " free on " + (ph.phone || "the phone") + ". Files go to the PC first, then to the phone. The PC must be on for the links."
      : "";
    $("dv-drop-sub").textContent = to === "phone" ? "Kept on the phone. Each file gets its own download link."
      : "Kept on this PC. Each file gets its own download link.";
  }
  Array.prototype.forEach.call(document.querySelectorAll("#dv-to button"), function (b) {
    b.addEventListener("click", function () {
      drvTo = b.getAttribute("data-to");
      try { localStorage.setItem("pocket-drive-to", drvTo); } catch (e) { /* private mode */ }
      renderKeep();
    });
  });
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
  var FOLDER_ICON = '<path d="M3 7.5A1.5 1.5 0 0 1 4.5 6h4l2 2h9A1.5 1.5 0 0 1 21 9.5v8a1.5 1.5 0 0 1-1.5 1.5h-15A1.5 1.5 0 0 1 3 17.5z"/>';
  function driveRow(x, folder) {
    var tags = (x.pin ? ' <span class="tag lock">Password</span>' : "") + (x.expired ? ' <span class="tag off">Expired</span>' : "") +
      (folder && !x.open && !x.expired ? ' <span class="tag off">Closed</span>' : "") +
      (x.where === "phone" ? ' <span class="tag">On the phone</span>' : "");
    var meta = folder
      ? (x.count || 0) + (x.count === 1 ? " file" : " files") + " · " + size(x.received || 0) + (x.last ? " · " + when(x.last * 1000) : "")
      : (x.dir ? "Folder" : size(x.size)) + " · " + (x.downloads || 0) + (x.downloads === 1 ? " download" : " downloads");
    var icon = folder ? FOLDER_ICON : x.dir ? FOLDER_ICON : ICON[kindOf(x.name).replace("-nopreview", "")] || ICON.file;
    var dead = x.expired || !x.url;
    return '<div class="item"><div class="head"><div class="thumb"><svg viewBox="0 0 24 24" aria-hidden="true">' + icon + "</svg></div>" +
      '<div class="meta"><span class="name" dir="auto">' + esc(x.name) + "</span><small>" + esc(meta) + tags + "</small></div></div>" +
      (dead ? "" : '<div class="acts">' + openLink(x) + svg("folder") + "Open</a>" +
      '<button class="b" type="button" data-copy="' + esc(shareText(x)) + '">' + svg("copy") + "Copy link</button></div>") + "</div>";
  }
  function renderDrive() {
    if (!drv) return;
    $("dv-state").textContent = driveState(drv);
    renderKeep();
    var reqs = (drv.requests || []).slice().sort(function (a, b) { return (b.last || b.created || 0) - (a.last || a.created || 0); });
    var files = (drv.files || []).filter(function (f) { return f.where === "phone"; })
      .sort(function (a, b) { return (b.mtime || 0) - (a.mtime || 0); });
    $("dv-fcount").textContent = reqs.length || "";
    $("dv-count").textContent = files.length || "";
    $("dv-folders").innerHTML = reqs.length ? reqs.map(function (r) { return driveRow(r, true); }).join("")
      : '<p class="shelf-notice">No shared folders yet. “New shared folder” makes a link people can upload to.</p>';
    $("dv-files-head").hidden = !files.length;
    $("dv-files").innerHTML = files.map(function (f) { return driveRow(f, false); }).join("");
    if (loaded && !(document.activeElement || document.body).closest(".shelf")) renderShelf();   /* the files' link buttons */
    $("dv-folders").setAttribute("aria-busy", "false");
    $("dv-files").setAttribute("aria-busy", "false");
  }
  function loadDrive() {
    if (drvBusy) return Promise.resolve();
    drvBusy = true;
    return api("GET", "/api/admin/drive", undefined, { timeout: 20000 }).then(function (d) {
      drv = d;
      $("dv-error").hidden = true;
      renderDrive();
    }).catch(function (e) {
      $("dv-error").hidden = false;
      $("dv-error-text").textContent = e.message;
      if (!drv) {
        $("dv-state").textContent = "Drive isn't reachable right now.";
        $("dv-folders").innerHTML = "";
        $("dv-files").innerHTML = "";
      }
    }).then(function () { drvBusy = false; });
  }
  $("dv-retry").addEventListener("click", loadDrive);
  ["dv-folders", "dv-files"].forEach(function (id) {
    $(id).addEventListener("click", function (e) {
      var b = e.target.closest("[data-copy]");
      if (b) copyHere(b.getAttribute("data-copy"));
    });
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
    btn.disabled = true;
    api("POST", "/api/admin/drive/req-new", { name: $("dv-name").value.trim(), days: +$("dv-days").value,
      max_gb: +$("dv-gb").value, to: keepTo(), manage: true, pin: $("dv-pin").value.trim() }).then(function (j) {
      $("dv-form").hidden = true;
      $("dv-new").setAttribute("aria-expanded", "false");
      $("dv-name").value = "";
      $("dv-pin").value = "";
      return loadDrive().then(function () {
        var made = ((drv && drv.requests) || []).filter(function (r) { return r.id === j.id; })[0];
        if (made) {
          copyHere(shareText(made));
          toast("Link made and copied. Send it" + (made.pin ? " with its password." : "."));
          mood("happy", 2000);
        } else toast(j.text || "Link made");
      });
    }).catch(function (err) { toast(err.message, true); }).then(function () { btn.disabled = false; });
  });
  function driveUpload(file, row) {
    return new Promise(function (resolve) {
      if (!row) { row = document.createElement("div"); $("dv-uploads").appendChild(row); }
      row.className = "up";
      row.innerHTML = '<div class="row"><span class="up-name" dir="auto">' + esc(file.name) +
        '</span><span class="up-pct">Uploading…</span></div><progress max="100" aria-label="Upload progress for ' + esc(file.name) + '"></progress>';
      var pct = row.querySelector(".up-pct"), bar = row.querySelector("progress");
      var x = new XMLHttpRequest();
      var to = keepTo();
      x.open("POST", "/api/admin/drive/upload?to=" + to + "&name=" + encodeURIComponent(file.name));
      x.setRequestHeader("Content-Type", "application/octet-stream");
      x.upload.onprogress = function (ev) {
        if (!ev.lengthComputable) return;
        var p = Math.round(ev.loaded * 100 / ev.total);
        bar.value = p;
        pct.textContent = p < 100 ? p + "%" : "Saving…";
      };
      function acts(html) {
        var a = document.createElement("div");
        a.className = "up-acts";
        a.innerHTML = html;
        row.appendChild(a);
        return a;
      }
      function failed(msg) {
        row.className = "up fail";
        pct.textContent = msg;
        bar.hidden = true;
        var a = acts('<button class="b sm" type="button">' + svg("retry") + 'Retry</button>' +
          '<button class="b sm ghost" type="button" aria-label="Dismiss">' + svg("x") + "</button>");
        a.firstElementChild.onclick = function () { driveUpload(file, row); };
        a.lastElementChild.onclick = function () { row.remove(); };
        resolve(false);
      }
      x.onload = function () {
        var j = {};
        try { j = JSON.parse(x.responseText) || {}; } catch (err) { /* not JSON */ }
        if (x.status < 200 || x.status >= 300 || !j.ok) { failed(j.text || "Didn't upload (" + x.status + ")"); return; }
        row.className = "up done";
        bar.value = 100;
        pct.textContent = j.dup ? "Already in Drive" : to === "phone" ? "Uploaded · copying to the phone" : "Uploaded";
        loadDrive().then(function () {
          var f = ((drv && drv.files) || []).filter(function (it) { return it.name === j.name; })[0];
          var a = acts((f ? '<button class="b sm" type="button">' + svg("copy") + "Copy link</button>" : "") +
            '<button class="b sm ghost" type="button" aria-label="Dismiss">' + svg("x") + "</button>");
          if (f) a.firstElementChild.onclick = function () { copyHere(shareText(f)); };
          a.lastElementChild.onclick = function () { row.remove(); };
        });
        resolve(true);
      };
      x.onerror = function () { failed("Lost connection to the PC"); };
      x.ontimeout = function () { failed("The PC took too long to answer"); };
      x.onabort = function () { failed("Upload interrupted"); };
      x.send(file);
    });
  }
  $("dv-pick").addEventListener("change", function () {
    var files = Array.prototype.slice.call(this.files || []);
    this.value = "";
    var chain = Promise.resolve(), ok = 0;
    files.forEach(function (f) { chain = chain.then(function () { return driveUpload(f).then(function (r) { ok += r ? 1 : 0; }); }); });
    chain.then(function () {
      if (ok) { mood("happy", 2000); refresh(); toast(ok === 1 ? "Uploaded. Tap Copy link to share it." : ok + " files uploaded with links."); }
    });
  });

  /* ------------------------------------------------------------ tabs + timers */
  Array.prototype.forEach.call(document.querySelectorAll(".tabs button"), function (t) {
    t.addEventListener("click", function () {
      var name = t.getAttribute("data-tab");
      Array.prototype.forEach.call(document.querySelectorAll(".tabs button"), function (x) {
        x.classList.toggle("on", x === t);
        if (x === t) x.setAttribute("aria-current", "page"); else x.removeAttribute("aria-current");
      });
      Array.prototype.forEach.call(document.querySelectorAll(".tab"), function (s) { s.classList.toggle("on", s.id === "tab-" + name); });
      if (name === "control") { loadDeck(); loadAI(); }
      if (name === "share") loadDrive();
      window.scrollTo(0, 0);
      try { localStorage.setItem("pocket-tab", name); } catch (e) { /* private mode */ }
    });
  });
  var last = location.hash.slice(1);
  try { if (!last) last = localStorage.getItem("pocket-tab"); } catch (e) { /* private mode */ }
  if (last === "control") document.querySelector('.tabs button[data-tab="control"]').click();
  else loadDrive();                     /* Files (was Share + Drive) is the first tab */
  if (cached) renderShelf();
  refresh();
  setInterval(function () {
    if (document.hidden) return;
    refresh();
    if (loaded && Date.now() - renderedAt > 60000 && !(document.activeElement || document.body).closest(".shelf")) renderShelf();  // "2 min ago"
  }, 4000);
  document.addEventListener("visibilitychange", function () { if (!document.hidden) refresh(); else flushDeletes(); });
})();
