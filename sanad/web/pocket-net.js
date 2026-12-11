"use strict";
/* Sanad Pocket → Network (2026-12-07, user: "in the phone add the same thing from the PC app, make it look nice in the
   phone with the same features"). Admin → PC → Network (web/admin/10-network.js) on the S22, laid out for one hand:
   - Devices: who is on the Wi-Fi (traffic, online, block list room), search, Offline chip, Block (asks first) /
     Unblock / Finish block, rename, each device's addresses.
   - Websites: block a site for the whole home (the router's parental control), "Block anyway", Block the app too,
     Unblock.
   - Ports: the outside address, open a port (games list, TCP / UDP / Both, another device, Windows Firewall), each
     rule's state in one sentence, Copy address / Test TCP / Allow in firewall / open-closed switch / Remove.
   Devices + Websites need the router login (the hub's one session: the password never leaves the PC, "Remember"
   keeps it encrypted there). The same endpoints as /admin (hub/routes/routes_net.py), so nothing new is open to the network.
   Plain ES2017 like pocket.js (the borrowed helpers come from window.SanadPocket); confirmations use the sheet. */
(function () {
  var P = window.SanadPocket;
  if (!P) return;
  var $ = function (id) { return document.getElementById(id); };
  var esc = P.esc, svg = P.svg;
  function toast(msg, err) { P.toast(msg, !!err); }
  function each(list, fn) { Array.prototype.forEach.call(list, fn); }
  function uniq(a) { return a.filter(function (x, i) { return x && a.indexOf(x) === i; }); }
  function ago(sec) { return P.when(sec * 1000); }

  var sec = "devices", showOff = false;
  try { sec = localStorage.getItem("pocket-net-sec") || "devices"; showOff = localStorage.getItem("pocket-net-offline") === "1"; }
  catch (e) { /* private mode */ }
  var net = null, st = null, busy = false, reading = null, savedUser = null, stForce = "";
  var trafficRetry = 0, trafficRetried = false;
  var pf = null, pfBusy = false, pfReading = null, pfProto = "TCP", pfTest = {};
  var HUB_DOWN = "The PC didn't answer. Check that it is awake and running Sanad.";

  /* ------------------------------------------------------------ requests */
  /* {status, ok, j}: the router's own "no" (wrong password, locked) is an answer here, not an error */
  function call(method, url, body, ms) {
    var opt = { method: method, headers: {}, cache: "no-store" };
    if (body !== undefined) { opt.headers["Content-Type"] = "application/json"; opt.body = JSON.stringify(body); }
    var ctl = window.AbortController ? new AbortController() : null, timer = 0;
    if (ctl) opt.signal = ctl.signal;
    var deadline = new Promise(function (_, reject) {
      timer = setTimeout(function () { if (ctl) ctl.abort(); reject(new Error("The PC took too long to answer.")); }, ms || 30000);
    });
    var request = fetch(url, opt).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (j) { return { status: r.status, ok: r.ok, j: j || {} }; });
    }, function () { throw new Error(HUB_DOWN); });
    return Promise.race([request, deadline]).then(function (x) { clearTimeout(timer); return x; },
      function (e) { clearTimeout(timer); throw e; });
  }
  /* a change that must work: throws the PC's own words (e.data = its answer) */
  function post(url, body, ms) {
    return call("POST", url, body || {}, ms).then(function (x) {
      if (x.status === 401 && x.j.login) hideLists();
      if (!x.ok) { var e = new Error(x.j.text || "Request failed (" + x.status + ")."); e.data = x.j; throw e; }
      return x.j;
    });
  }

  /* ------------------------------------------------------------ sections */
  function onTab() { return P.tab() === "network" && P.visible(); }
  function setSec(s) {
    if (["devices", "sites", "ports"].indexOf(s) < 0) s = "devices";
    sec = s;
    $("tab-network").setAttribute("data-sec", s);
    each(document.querySelectorAll("#nt-sec button"), function (b) {
      b.setAttribute("aria-pressed", b.getAttribute("data-v") === s ? "true" : "false");
    });
    state("");
    try { localStorage.setItem("pocket-net-sec", s); } catch (e) { /* private mode */ }
    return load();
  }
  function load(quiet) {
    if (!onTab()) return Promise.resolve();
    return sec === "ports" ? loadPorts(quiet) : loadRouter(sec, quiet);
  }
  each(document.querySelectorAll("#nt-sec button"), function (b) {
    b.addEventListener("click", function () { setSec(b.getAttribute("data-v")); });
  });
  /* the same 30 s refresh as /admin, only while this tab is on screen (and never under an open rename) */
  setInterval(function () {
    if (!onTab() || busy) return;
    if (sec === "ports") loadPorts(true);
    else if ((sec === "devices" && net && !editing()) || (sec === "sites" && st)) loadRouter(sec, true);
  }, 30000);

  /* ------------------------------------------------------------ router login */
  function state(msg, retry) {
    $("nt-state").hidden = !msg;
    $("nt-state-text").textContent = msg || "";
    $("nt-retry").hidden = !retry;
  }
  function hideLists() {
    net = st = null;
    $("nt-dev").hidden = $("nt-sites").hidden = $("nt-who").hidden = true;
    $("nt-list").innerHTML = $("nt-st-list").innerHTML = "";
    $("nt-n-devices").textContent = $("nt-n-sites").textContent = "";
    clearTimeout(trafficRetry); trafficRetry = 0; trafficRetried = false;
    setForce(""); $("nt-st-msg").textContent = "";
  }
  function showLogin(user, form) {
    hideLists();
    savedUser = user || null;
    var quick = !!savedUser && !form;
    $("nt-login").hidden = false; $("nt-pass").value = "";
    $("nt-quick").hidden = !quick; $("nt-form").hidden = quick;
    $("nt-quick-user").textContent = savedUser || "";
    $("nt-quick-msg").textContent = $("nt-err").textContent = "";
  }
  function startAction() { reading = null; busy = true; }
  function finishAction() { busy = false; return load(true); }

  function loadRouter(section, quiet) {
    if (section !== sec || section === "ports" || busy || (reading && reading.section === section)) return Promise.resolve();
    if (section === "devices" && editing()) return Promise.resolve();
    var read = reading = { section: section }, devices = section === "devices";
    var url = "/api/admin/" + (devices ? "router" : "sites");
    function current() { return reading === read && sec === section; }
    if (!(devices ? net : st) && $("nt-login").hidden) state("Checking the router…");
    return call("GET", url).then(function (x) {
      if (!current()) return null;
      if (x.status !== 401) return x;
      hideLists(); state("Router session ended. Checking for a saved login…");   // the first 401 ends the hub's session
      return call("GET", url);
    }).then(function (x) {
      if (!x || !current()) return;
      var j = x.j;
      if (x.status === 401 || j.logged_in === false) {
        var a = $("nt-address");
        if (j.address && document.activeElement !== a && !a.getAttribute("data-edited")) a.value = j.address;
        if ($("nt-login").hidden || savedUser !== (j.saved_user || null)) showLogin(j.saved_user);
      } else {
        if (!x.ok || j.logged_in !== true) throw new Error(j.text || "Couldn't read the router.");
        $("nt-login").hidden = true; $("nt-who").hidden = false;
        if (devices) { net = j; $("nt-dev").hidden = false; renderNet(); }
        else { st = j; $("nt-sites").hidden = false; renderSites(); }
      }
      state("");
    }).catch(function (e) {
      if (!current()) return;
      if (devices ? net : st) {
        var w = $(devices ? "nt-warn" : "nt-st-warn");
        w.hidden = false; w.textContent = e.message + " Showing the last list.";
        state("Couldn't refresh the router's list. Showing the last update.", true);
      } else state(e.message, true);
      if (!quiet) toast(e.message, true);
    }).then(function () { if (reading === read) reading = null; });
  }
  $("nt-retry").addEventListener("click", function () { load(); });

  function login(body, msgEl, btn) {
    if (busy) return;
    startAction(); btn.disabled = true; msgEl.textContent = "Logging in…";
    body.address = $("nt-address").value.trim();
    post("/api/admin/router/login", body).then(function (r) {
      $("nt-pass").value = "";
      if (r.ok) { msgEl.textContent = ""; $("nt-login").hidden = true; if (r.saved) toast("Password saved on the PC."); P.mood("happy", 1600); }
      else if (r.locked_seconds > 0) msgEl.textContent = "The router locked login. Try again in " + r.locked_seconds + " s.";
      else if (body.saved && r.saved_rejected) { showLogin(null); $("nt-err").textContent = "The router refused the saved password (it was deleted). Type the current one."; }
      else if (body.saved) showLogin(null);
      else msgEl.textContent = "Wrong user name or password" + (/^\d+$/.test(r.attempts || "") && +r.attempts > 0 ? " (try " + r.attempts + " of 5)." : ".");
    }).catch(function (e) { msgEl.textContent = e.message; }).then(function () {
      $("nt-pass").value = ""; btn.disabled = false; finishAction();
    });
  }
  $("nt-form").addEventListener("submit", function (e) {
    e.preventDefault();
    if (!$("nt-pass").value) { $("nt-err").textContent = "Type the router password."; $("nt-pass").focus(); return; }
    login({ user: $("nt-user").value.trim(), password: $("nt-pass").value, remember: $("nt-remember").checked }, $("nt-err"), $("nt-go"));
  });
  $("nt-quick-go").addEventListener("click", function () { login({ saved: true }, $("nt-quick-msg"), this); });
  $("nt-other").addEventListener("click", function () { if (!busy) { showLogin(savedUser, true); $("nt-pass").focus(); } });
  $("nt-forget").addEventListener("click", function () {
    if (busy) return;
    P.ask("Forget the saved password?", "The PC deletes the router password it keeps. Next time you type it again.", "Forget", function () {
      startAction();
      post("/api/admin/router/forget").then(function (r) { showLogin(null); toast(r.text); })
        .catch(function (e) { toast(e.message, true); }).then(finishAction);
    });
  });
  $("nt-logout").addEventListener("click", function () {
    if (busy) return;
    var b = this;
    startAction(); b.disabled = true;
    post("/api/admin/router/logout").then(function (r) { hideLists(); toast(r.text); })
      .catch(function (e) { toast(e.message, true); }).then(function () { b.disabled = false; finishAction(); });
  });
  $("nt-address").addEventListener("input", function () { this.setAttribute("data-edited", "1"); });
  $("nt-address-save").addEventListener("click", function () {
    var b = this;
    b.disabled = true;
    post("/api/admin/router/address", { address: $("nt-address").value }).then(function (j) {
      $("nt-address").value = j.address || "";
      $("nt-address").removeAttribute("data-edited");
      toast("Router address saved");
      return load(true);
    }).catch(function (e) { toast(e.message, true); }).then(function () { b.disabled = false; });
  });

  /* ------------------------------------------------------------ Wi-Fi devices */
  function mbps(v) { v = +v || 0; return v >= 100 ? String(Math.round(v)) : v >= 10 ? v.toFixed(1) : v.toFixed(2); }
  function signal(dbm) { return dbm >= -55 ? ["ok", "strong"] : dbm >= -67 ? ["ok", "good"] : dbm >= -75 ? ["warn", "fair"] : ["bad", "weak"]; }
  function canBlock() { return !!(net && net.filter && net.filter.enabled && net.filter.blacklist); }
  function listed(x) { return x.status === "blocked" || x.status === "partial"; }
  function editing() { return !!$("nt-list").querySelector(".nt-rename"); }
  function openKeys(list) {
    var keys = {};
    each(list.querySelectorAll("details[open]"), function (d) { keys[d.getAttribute("data-key")] = 1; });
    return keys;
  }
  function renderNet() {
    var g = net.groups || [], cap = net.capacity || { used: {}, max: 8 };
    $("nt-online").textContent = $("nt-n-devices").textContent = g.filter(function (x) { return x.online; }).length;
    $("nt-blocked").textContent = g.filter(listed).length;
    $("nt-cap").innerHTML = ["2.4G", "5G"].map(function (b) {
      var u = cap.used[b] || 0;
      return '<span class="' + (u >= cap.max ? "full" : u >= cap.max - 1 ? "near" : "") + '"><small>' + b + "</small> " + u + "<small>/" + cap.max + "</small></span>";
    }).join("");
    var t = net.traffic;
    if (t && t.bands) {
      clearTimeout(trafficRetry); trafficRetry = 0; trafficRetried = false;
      var bands = Object.keys(t.bands);
      var sum = function (k) { return bands.reduce(function (a, b) { return a + t.bands[b][k]; }, 0); };
      $("nt-traffic").innerHTML = "↓ " + mbps(sum("down")) + " <small>↑ " + mbps(sum("up")) + " Mbps</small>";
      $("nt-traffic-sub").textContent = ["2.4G", "5G"].filter(function (b) { return t.bands[b]; }).map(function (b) {
        return b + " ↓" + mbps(t.bands[b].down) + " ↑" + mbps(t.bands[b].up);
      }).join(" · ") + " · last " + t.seconds + " s";
    } else {
      $("nt-traffic").textContent = "–";
      $("nt-traffic-sub").textContent = trafficRetried ? "Traffic data unavailable" : "Measuring…";
      if (!trafficRetry && !trafficRetried) trafficRetry = setTimeout(function () {
        trafficRetry = 0;
        if (onTab() && sec === "devices" && net && !busy && !editing()) { trafficRetried = true; loadRouter("devices", true); }
      }, 6000);
    }
    var w = $("nt-warn");
    w.hidden = canBlock();
    w.textContent = !(net.filter && net.filter.enabled)
      ? "The router's Wi-Fi MAC filter is off. Turn it on in the router before changing device blocks."
      : "The router's Wi-Fi MAC filter uses an allowlist. Switch it to Blacklist in the router before changing device blocks.";
    var open = openKeys($("nt-list"));
    $("nt-list").innerHTML = g.map(function (x, i) { return deviceRow(x, i, open[x.key]); }).join("");
    filterDevices();
  }
  function deviceRow(x, i, expanded) {
    var live = x.macs.filter(function (m) { return m.online; });
    var bands = uniq(live.map(function (m) { return m.band; })).join(" · ");
    var ips = uniq(live.map(function (m) { return m.ip; })).join(", ");
    var sub = [];
    if (x.named && x.hosts.length && !(x.hosts.length === 1 && x.hosts[0] === x.name)) sub.push(esc(x.hosts.join(", ")));
    if (bands) sub.push(esc(bands));
    if (ips) sub.push(esc(ips));
    var use = [];
    if (x.online && x.usage) use.push('<span class="nt-use">Using now ↓ ' + mbps(x.usage.down) + " ↑ " + mbps(x.usage.up) + " Mbps</span>");
    if (x.online && x.link) {
      var l = x.link, rate = Math.max(l.rx || 0, l.tx || 0);
      if (rate) use.push("<span>Link " + rate + " Mbps</span>");
      if (l.rssi != null) { var s = signal(l.rssi); use.push('<span class="nt-sig ' + s[0] + '">Signal ' + s[1] + "</span>"); }
    }
    var tags = (x.online ? '<span class="ntag on">Online</span>' : '<span class="ntag off">Offline</span>') +
      (listed(x) && !canBlock() ? '<span class="ntag off">On filter list</span>'
        : x.status === "blocked" ? '<span class="ntag blk">Blocked</span>'
        : x.status === "partial" ? '<span class="ntag part">Partly blocked</span>' : "") +
      (x.status === "wired" ? '<span class="ntag off">Wired</span>' : "");
    var acts = "";
    if (x.status !== "wired") {
      var dis = canBlock() ? "" : " disabled";
      if (x.status === "open" || x.status === "partial") {
        acts += '<button class="b danger" data-net="block" data-i="' + i + '" type="button"' + dis + ">" + (x.status === "open" ? "Block" : "Finish block") + "</button>";
      }
      if (x.status !== "open") acts += '<button class="b okb" data-net="unblock" data-i="' + i + '" type="button"' + dis + ">Unblock</button>";
    }
    var name = x.named ? x.name : "Unnamed device";
    var addrs = x.macs.map(function (m) {
      var bits = [m.ip, m.band, m.online ? "online" : "offline", m.wired ? "" : m.blocked.length ? "blocked on " + m.blocked.join(" + ") : ""];
      return '<div><b class="mono">' + esc(m.mac) + "</b><small>" + bits.filter(Boolean).map(esc).join(" · ") + "</small></div>";
    }).join("");
    return '<div class="item nt-row' + (x.status === "blocked" ? " blk" : "") + (x.online ? "" : " dim") + '">' +
      '<div class="head"><div class="thumb">' + svg(x.status === "wired" ? "monitor" : x.status === "blocked" ? "offline" : "wifi") + "</div>" +
      '<div class="meta"><span class="name" dir="auto">' + esc(name) + '</span><span class="nt-tags">' + tags + "</span></div>" +
      '<button class="b icon" data-net="rename" data-i="' + i + '" type="button" aria-label="Name ' + esc(name) + '">' + svg("pencil") + "</button></div>" +
      (sub.length || use.length ? '<p class="nt-sub" dir="auto">' + sub.concat(use).join(" · ") + "</p>" : "") +
      (acts ? '<div class="acts">' + acts + "</div>" : "") +
      '<details class="nt-addrs" data-key="' + esc(x.key) + '"' + (expanded ? " open" : "") + "><summary>Addresses (" + x.macs.length + ")</summary>" + addrs + "</details></div>";
  }
  function filterDevices() {
    if (!net) return;
    var q = $("nt-query").value.trim().toLowerCase();
    var norm = function (s) { return String(s || "").toLowerCase().replace(/[:-]/g, ""); }, macQ = norm(q);
    var offline = 0, visible = 0, rows = $("nt-list").children;
    $("nt-offline").setAttribute("aria-pressed", showOff ? "true" : "false");
    net.groups.forEach(function (x, i) {
      var hiddenOffline = !x.online && !listed(x);
      var match = !q || [x.name].concat(x.hosts).some(function (s) { return String(s || "").toLowerCase().indexOf(q) >= 0; }) ||
        x.macs.some(function (m) { return (m.ip || "").indexOf(q) >= 0 || (macQ && norm(m.mac).indexOf(macQ) >= 0); });
      var show = match && (showOff || !hiddenOffline);
      if (rows[i]) rows[i].hidden = !show;
      if (match && hiddenOffline) offline++;
      if (show) visible++;
    });
    $("nt-off-n").textContent = !showOff && offline ? " (" + offline + ")" : "";
    var empty = $("nt-empty");
    empty.hidden = !!visible;
    empty.textContent = !net.groups.length ? "The router lists no devices." : offline && !showOff
      ? "Tap Offline to see the matching devices that aren't connected." : "No devices match your search.";
  }
  $("nt-query").addEventListener("input", filterDevices);
  $("nt-offline").addEventListener("click", function () {
    showOff = !showOff;
    try { localStorage.setItem("pocket-net-offline", showOff ? "1" : "0"); } catch (e) { /* private mode */ }
    filterDevices();
  });
  $("nt-list").addEventListener("click", function (e) {
    var b = e.target.closest("button[data-net]");
    if (!b || busy || !net) return;
    var editor = $("nt-list").querySelector(".nt-rename input");
    if (editor) { editor.focus(); return; }
    var x = net.groups[+b.getAttribute("data-i")], act = b.getAttribute("data-net");
    if (!x) return;
    reading = null;
    if (act === "rename") { rename(b.closest(".item"), x); return; }
    if (!canBlock()) return;
    var name = x.named ? x.name : x.hosts[0] || "this device";
    if (act === "block") {      // the router keeps 8 addresses per Wi-Fi network: say so before trying
      var cap = net.capacity, need = { "2.4G": 0, "5G": 0 };
      x.macs.filter(function (m) { return !m.wired; }).forEach(function (m) {
        Object.keys(need).forEach(function (band) { if (m.blocked.indexOf(band) < 0) need[band]++; });
      });
      var full = Object.keys(need).filter(function (band) { return cap.used[band] + need[band] > cap.max; });
      if (full.length) {
        toast("The block list is too full for this device: " + full.map(function (band) {
          return band + " needs " + need[band] + ", " + Math.max(0, cap.max - cap.used[band]) + " left";
        }).join("; ") + ". Unblock another device first.", true);
        return;
      }
    }
    function go() {
      startAction(); b.disabled = true;
      var label = b.textContent;
      b.textContent = act === "block" ? "Blocking…" : "Unblocking…";
      var macs = x.macs.filter(function (m) { return !m.wired; }).map(function (m) { return m.mac; });
      post("/api/admin/router/" + act, { macs: macs, label: x.hosts[0] || (x.named ? x.name : ""), name: x.named ? x.name : "" })
        .then(function (r) { toast(r.text); }).catch(function (err) { toast(err.message, true); })
        .then(function () { b.disabled = false; b.textContent = label; finishAction(); });
    }
    if (act === "block") P.ask("Block " + name + "?", "Its Wi-Fi drops in a few seconds, on 2.4G and 5G. Unblock it here any time.", "Block", go);
    else go();
  });
  function rename(row, x) {
    var head = row.querySelector(".head");
    var f = document.createElement("form");
    f.className = "nt-inline nt-rename";
    f.innerHTML = '<label class="sr" for="nt-rename-in">Device name</label><input id="nt-rename-in" maxlength="40" dir="auto" placeholder="Device name">' +
      '<button class="b sm primary" type="submit">Save</button><button class="b sm ghost" type="button">Cancel</button>';
    var inp = f.querySelector("input");
    inp.value = x.named ? x.name : "";
    head.parentNode.insertBefore(f, head.nextSibling);
    inp.focus(); inp.select();
    function close() { if (f.parentNode) f.parentNode.removeChild(f); }
    f.querySelector("button[type=button]").addEventListener("click", close);
    f.addEventListener("submit", function (e) {
      e.preventDefault();
      if (busy) return;
      startAction();
      each(f.elements, function (el) { el.disabled = true; });
      post("/api/admin/router/rename", { macs: x.macs.map(function (m) { return m.mac; }), name: inp.value })
        .then(function () { close(); toast("Name saved."); })
        .catch(function (err) { toast(err.message, true); each(f.elements, function (el) { el.disabled = false; }); })
        .then(finishAction);
    });
  }

  /* ------------------------------------------------------------ blocked websites */
  function renderSites() {
    $("nt-n-sites").textContent = st.used;
    var c = $("nt-st-count");
    c.textContent = st.used + " of " + st.max + " used.";
    c.className = st.used >= st.max ? "full" : st.used >= st.max - 5 ? "near" : "";
    var w = $("nt-st-warn");
    w.textContent = st.problem || (!st.active && st.sites.length
      ? "The website block list is inactive. To turn it back on, enter an existing site and press Block." : "");
    w.hidden = !w.textContent;
    var open = openKeys($("nt-st-list"));
    $("nt-st-list").innerHTML = st.sites.length ? st.sites.map(function (s, i) {
      var added = s.added ? "Added " + ago(s.added) : "Added in the router";
      if (!s.app) {
        return '<div class="item nt-row' + (st.active ? " blk" : "") + '"><div class="head"><div class="thumb">' + svg("globe") + "</div>" +
          '<div class="meta"><span class="name" dir="ltr">' + esc(s.name) + "</span><small>" + added + (s.name !== s.host ? " · " + esc(s.host) : "") + "</small></div></div>" +
          '<div class="acts"><button class="b okb" data-st="unblock" data-i="' + i + '" type="button">Unblock</button></div></div>';
      }
      var part = s.missing > 0;
      var badge = !st.active ? '<span class="ntag off">Inactive</span>' : part ? '<span class="ntag part">Partial block</span>' : '<span class="ntag blk">Website + app</span>';
      return '<div class="item nt-row' + (st.active && !part ? " blk" : "") + '"><div class="head"><div class="thumb">' + svg("phone") + "</div>" +
        '<div class="meta"><span class="name">' + esc(s.name) + '</span><span class="nt-tags">' + badge + "</span></div></div>" +
        '<p class="nt-sub">' + (part ? s.missing + " app " + (s.missing === 1 ? "address" : "addresses") + " still missing from the block list." : added) + (s.note ? " · " + esc(s.note) : "") + "</p>" +
        '<div class="acts">' + (part ? '<button class="b danger" data-st="block" data-i="' + i + '" type="button">Block the app too</button>' : "") +
        '<button class="b okb" data-st="unblock" data-i="' + i + '" type="button">Unblock</button></div>' +
        '<details class="nt-addrs" data-key="' + esc(s.name) + '"' + (open[s.name] ? " open" : "") + "><summary>Addresses (" + s.hosts.length + ")</summary>" +
        '<p class="mono">' + s.hosts.map(esc).join(" · ") + "</p></details></div>";
    }).join("") : '<div class="empty"><p><b>Nothing is blocked</b>Type a site above and press Block.</p></div>';
  }
  function setForce(site) { stForce = site; $("nt-st-go").textContent = site ? "Block anyway" : "Block"; }
  function confirmSite(site, message) {
    $("nt-st-site").value = site; setForce(site);
    $("nt-st-msg").className = "hint nt-msg warn"; $("nt-st-msg").textContent = message;
  }
  $("nt-st-site").addEventListener("input", function () { if (stForce) setForce(""); $("nt-st-msg").textContent = ""; });
  $("nt-st-form").addEventListener("submit", function (e) {
    e.preventDefault();
    if (busy || !st) return;
    var input = $("nt-st-site"), site = input.value.trim(), msg = $("nt-st-msg"), btn = $("nt-st-go");
    if (!site) { msg.className = "hint nt-msg bad"; msg.textContent = "Type a website address, like tiktok.com."; input.focus(); return; }
    startAction(); btn.disabled = true; input.readOnly = true;
    msg.className = "hint nt-msg"; msg.textContent = "Blocking…";
    post("/api/admin/sites/block", { site: site, force: stForce === site }).then(function (r) {
      toast(r.text); input.value = ""; msg.textContent = ""; setForce(""); input.blur();
    }).catch(function (err) {
      var d = err.data || {};
      if (d.confirm) confirmSite(site, err.message);
      else { msg.className = "hint nt-msg bad"; msg.textContent = err.message; }
    }).then(function () { input.readOnly = false; btn.disabled = false; finishAction(); });
  });
  $("nt-st-list").addEventListener("click", function (e) {
    var b = e.target.closest("button[data-st]");
    var s = b && st && st.sites[+b.getAttribute("data-i")];
    if (!s || busy) return;
    var act = b.getAttribute("data-st"), label = b.textContent;
    startAction(); b.disabled = true; b.textContent = act === "block" ? "Blocking…" : "Unblocking…";
    post("/api/admin/sites/" + act, { site: s.host }).then(function (r) { toast(r.text); }).catch(function (err) {
      if (err.data && err.data.confirm) { confirmSite(s.host, err.message); $("nt-st-site").focus(); } else toast(err.message, true);
    }).then(function () { b.disabled = false; b.textContent = label; finishAction(); });
  });

  /* ------------------------------------------------------------ open ports (UPnP) */
  function protoLabel(p) { return p === "BOTH" ? "TCP + UDP" : p; }
  function portsText(r) { return r.start === r.end ? String(r.start) : r.start + "-" + r.end; }
  function setProto(p) {
    pfProto = p;
    each(document.querySelectorAll("#nt-pf-proto button"), function (b) { b.setAttribute("aria-pressed", b.getAttribute("data-v") === p ? "true" : "false"); });
  }
  each(document.querySelectorAll("#nt-pf-proto button"), function (b) {
    b.addEventListener("click", function () { setProto(b.getAttribute("data-v")); });
  });
  function loadPorts(quiet) {
    if (sec !== "ports" || pfBusy || pfReading) return Promise.resolve();
    var read = pfReading = {};
    if (!pf) $("nt-pf-list").innerHTML = '<p class="shelf-notice">Checking the router…</p>';
    return call("GET", "/api/admin/ports").then(function (x) {
      if (pfReading !== read) return;
      if (!x.ok) throw new Error(x.j.text || "Couldn't check the router (" + x.status + ").");
      pf = x.j; renderPorts();
    }).catch(function (e) {
      if (pfReading !== read) return;
      $("nt-pf-err").hidden = false; $("nt-pf-err").textContent = e.message + (pf ? " Showing the last check." : "");
      if (!pf) $("nt-pf-list").innerHTML = '<div class="empty"><p>Couldn\'t load the port rules.</p><button class="b sm" data-pf="reload" type="button">Retry</button></div>';
      if (!quiet) toast(e.message, true);
    }).then(function () { if (pfReading === read) pfReading = null; });
  }
  function pfStart() { pfBusy = true; pfReading = null; $("nt-pf-go").disabled = true; }
  function pfFinish() { pfBusy = false; $("nt-pf-go").disabled = !(pf && pf.upnp); return loadPorts(true); }
  function pfWhy(r) {      // one plain sentence: the rule's state and what to do next → [class, text]
    var t = pfTest[r.id], tested = t && t.ip === pf.public_ip;
    if (!r.enabled) return ["", "Closed on the router. Friends can't connect; switch it on to open it again."];
    if (!pf.upnp) return ["warn", "Can't check the router right now (see the message above)."];
    if (r.taken.length) return ["bad", "The router sends this port to a different address or port. Check the conflicting forward, or use a different port."];
    if (r.mapped !== r.entries) return ["warn", "Not on the router yet. Sanad adds it again by itself within 5 minutes; pull down to check."];
    if (r.fw_blocked) return ["bad", "A Windows Firewall rule blocks traffic for this port rule. Tap Allow in firewall to check for a fix."];
    if (!r.firewall) return ["warn", "Windows Firewall has no matching allow rule for part or all of this forward. Tap Allow in firewall."];
    if (r.on_pc && !r.listening.length) return ["warn", "Start the server on the PC. Then check the connection."];
    if (tested && !t.ok) return ["warn", "Nothing answered on TCP " + r.start + " from your home network (" + ago(t.at) + ")."];
    if (tested) return ["ok", "TCP " + r.start + " answered from your home network (" + ago(t.at) + "). Ask a friend to check from outside."];
    if (r.proto === "UDP") return ["ok", "The router forward is set. Ask a friend to test the UDP connection from outside."];
    return ["ok", "Test checks TCP " + r.start + " from home. Ask a friend to check from outside."];
  }
  function renderPorts() {
    var sel = $("nt-pf-preset");
    if (sel.options.length === 1) (pf.presets || []).forEach(function (p, i) { sel.add(new Option(p[0] + " · " + p[2] + " " + protoLabel(p[1]), i)); });
    $("nt-pf-ip").textContent = pf.public_ip || "unknown";
    $("nt-pf-copyip").disabled = !pf.public_ip;
    $("nt-pf-go").disabled = !pf.upnp || pfBusy;
    $("nt-pf-pc").textContent = pf.pc_ip ? "Friends use this address. The PC is " + pf.pc_ip + " at home." : "Friends use this address.";
    $("nt-pf-target").placeholder = pf.pc_ip ? "The PC (" + pf.pc_ip + ")" : "The PC";
    targetSync();
    $("nt-pf-err").hidden = !!pf.upnp; $("nt-pf-err").textContent = pf.upnp_error || "";
    var rules = pf.rules || [];
    $("nt-n-ports").textContent = $("nt-pf-count").textContent = rules.length || "";
    if (!rules.length && pf.upnp) $("nt-pf-fold").open = true;
    $("nt-pf-list").innerHTML = rules.length ? rules.map(function (r) {
      var live = r.enabled && r.mapped === r.entries, tags = [];
      tags.push(!r.enabled ? '<span class="ntag off">Closed</span>' : !pf.upnp ? '<span class="ntag off">Router not answering</span>'
        : live ? '<span class="ntag on">Open</span>' : r.taken.length ? '<span class="ntag blk">Port taken</span>' : '<span class="ntag part">Not on router yet</span>');
      if (r.on_pc && r.enabled) {
        tags.push(r.listening.length ? '<span class="ntag acc">Server running · ' + esc(r.listening.join(", ")) + "</span>" : '<span class="ntag off">No server yet</span>');
        tags.push(r.firewall ? '<span class="ntag on">Firewall OK</span>' : r.fw_blocked ? '<span class="ntag blk">Firewall blocks it</span>' : '<span class="ntag part">Firewall not allowed</span>');
      }
      var sub = [pf.public_ip ? '<span class="mono">' + esc(pf.public_ip) + ":" + r.start + "</span>" : "Outside address unknown",
        (r.start === r.end ? "" : portsText(r) + " ") + protoLabel(r.proto), r.on_pc ? "→ the PC" : "→ " + esc(r.client)];
      if (r.taken.length) sub.push('<span class="bad">already used by ' + esc(r.taken.join(", ")) + "</span>");
      var why = pfWhy(r);
      var acts = '<button class="b" data-pf="copy" data-id="' + esc(r.id) + '" type="button"' + (pf.public_ip ? "" : " disabled") + ">Copy address</button>" +
        (r.enabled && r.proto !== "UDP" ? '<button class="b" data-pf="test" data-id="' + esc(r.id) + '" type="button"' + (live && pf.public_ip ? "" : " disabled") + ">Test TCP</button>" : "") +
        (r.on_pc && r.enabled && !r.firewall ? '<button class="b" data-pf="firewall" data-id="' + esc(r.id) + '" type="button">Allow in firewall</button>' : "") +
        '<button class="b icon danger" data-pf="remove" data-id="' + esc(r.id) + '" type="button" aria-label="Remove ' + esc(r.name) + '">' + svg("trash") + "</button>";
      return '<div class="item nt-row' + (r.enabled ? "" : " dim") + '"><div class="head"><div class="thumb">' + svg("link") + "</div>" +
        '<div class="meta"><span class="name" dir="auto">' + esc(r.name) + '</span><span class="nt-tags">' + tags.join("") + "</span></div>" +
        '<label class="sw solo"><input type="checkbox" data-pf="enable" data-id="' + esc(r.id) + '" aria-label="' + (r.enabled ? "Close " : "Open ") + esc(r.name) + '"' + (r.enabled ? " checked" : "") + '><span class="tr" aria-hidden="true"></span></label></div>' +
        '<p class="nt-sub">' + sub.join(" · ") + "</p>" +
        '<p class="nt-why ' + why[0] + '">' + esc(why[1]) + "</p>" +
        '<div class="acts">' + acts + "</div></div>";
    }).join("") : '<div class="empty"><p><b>No port rules yet</b>' + (pf.upnp ? "Open a port above: pick a game or type a port." : "") + "</p></div>";
    var o = pf.others || [];
    $("nt-pf-others").hidden = !o.length; $("nt-pf-others-n").textContent = o.length;
    $("nt-pf-others-t").innerHTML = o.map(function (m) {
      return "<div><b class=\"mono\">" + m.port + "/" + esc(m.proto) + "</b><small>→ " + esc(m.client) + ":" + m.internal + (m.desc ? " · " + esc(m.desc) : "") + "</small></div>";
    }).join("");
  }
  function targetSync() {   // the Windows Firewall switch only matters when the server runs on the PC
    var t = $("nt-pf-target").value.trim(), here = !t || (pf && t === pf.pc_ip);
    $("nt-pf-fw").disabled = !here; $("nt-pf-fw-row").classList.toggle("off", !here);
    $("nt-pf-fw-note").textContent = here ? "(someone presses Yes on the PC once)" : "(only for servers on the PC)";
  }
  $("nt-pf-preset").addEventListener("change", function () {
    if (this.value === "" || !pf) return;
    var p = pf.presets[+this.value];
    $("nt-pf-name").value = p[0]; $("nt-pf-ports").value = p[2]; setProto(p[1]); $("nt-pf-msg").textContent = "";
  });
  $("nt-pf-ports").addEventListener("input", function () { $("nt-pf-msg").textContent = ""; });
  $("nt-pf-target").addEventListener("input", function () { $("nt-pf-msg").textContent = ""; targetSync(); });
  $("nt-pf-copyip").addEventListener("click", function () { if (pf && pf.public_ip) P.copy(pf.public_ip); });
  $("nt-pf-form").addEventListener("submit", function (e) {
    e.preventDefault();
    if (pfBusy || !pf || !pf.upnp) return;
    var ports = $("nt-pf-ports").value.trim(), tgt = $("nt-pf-target").value.trim(), msg = $("nt-pf-msg");
    function bad(t, id) { msg.className = "hint nt-msg bad"; msg.textContent = t; if (id) $(id).focus(); }
    var m = /^(\d{1,5})(?:\s*[-–:]\s*(\d{1,5}))?$/.exec(ports), maxR = pf.max_range;
    if (!ports) return bad("Type a port number, or pick a game.", "nt-pf-ports");
    if (!m || +m[1] < 1 || +m[1] > 65535 || (m[2] && (+m[2] < 1 || +m[2] > 65535))) return bad("Port must be a number from 1 to 65535, or a range like 2456-2458.", "nt-pf-ports");
    if (m[2] && Math.abs(m[2] - m[1]) + 1 > maxR) return bad("At most " + maxR + " ports in one rule.", "nt-pf-ports");
    if (tgt && !/^(\d{1,3}\.){3}\d{1,3}$/.test(tgt)) return bad("Type a device address like 192.168.1.20, or leave it blank for the PC.", "nt-pf-target");
    var fw = $("nt-pf-fw").checked && !$("nt-pf-fw").disabled;
    pfStart(); msg.className = "hint nt-msg";
    msg.textContent = fw ? "Opening… if Windows asks for admin on the PC, press Yes there." : "Opening…";
    var failed = "";
    post("/api/admin/ports/add", { name: $("nt-pf-name").value.trim(), ports: ports, proto: pfProto, target: tgt, firewall: fw }, fw ? 200000 : 45000)
      .then(function (r) {
        toast(r.text); if (r.warn) setTimeout(function () { toast(r.warn, true); }, 2800);
        $("nt-pf-name").value = ""; $("nt-pf-ports").value = ""; $("nt-pf-preset").value = "";
        P.mood("happy", 1600);
      }).catch(function (err) { failed = err.message; })
      .then(function () { if (failed) bad(failed); else msg.textContent = ""; pfFinish(); });
  });
  $("nt-pf-list").addEventListener("click", function (e) {
    var b = e.target.closest("button[data-pf]");
    if (!b || pfBusy) return;
    var act = b.getAttribute("data-pf");
    if (act === "reload") { loadPorts(); return; }
    var r = pf && (pf.rules || []).filter(function (x) { return x.id === b.getAttribute("data-id"); })[0];
    if (!r) return;
    if (act === "copy") { if (pf.public_ip) P.copy(pf.public_ip + ":" + r.start); return; }
    function go() {
      pfStart(); b.disabled = true;
      var old = b.innerHTML;
      if (act !== "remove") b.textContent = act === "test" ? "Testing…" : "Press Yes on the PC…";
      post("/api/admin/ports/" + act, { id: r.id }, act === "firewall" ? 200000 : 45000).then(function (res) {
        toast(res.text, act === "test" && res.reachable === false);
        if (res.warn) setTimeout(function () { toast(res.warn, true); }, 2800);
        if (act === "test" && typeof res.reachable === "boolean") pfTest[r.id] = { ok: res.reachable, at: Date.now() / 1000, ip: res.ip || pf.public_ip };
        if (act === "remove") delete pfTest[r.id];
      }).catch(function (err) { toast(err.message, true); })
        .then(function () { b.innerHTML = old; b.disabled = false; pfFinish(); });
    }
    if (act === "remove") P.ask("Remove " + r.name + "?", "The router closes " + protoLabel(r.proto) + " " + portsText(r) + " and the rule is deleted.", "Remove", go);
    else go();
  });
  $("nt-pf-list").addEventListener("change", function (e) {
    var c = e.target.closest("input[data-pf=enable]");
    if (!c || !pf) return;
    if (pfBusy) { c.checked = !c.checked; return; }
    pfStart(); c.disabled = true;
    post("/api/admin/ports/enable", { id: c.getAttribute("data-id"), on: c.checked }, 45000).then(function (r) {
      delete pfTest[c.getAttribute("data-id")]; toast(r.text);
    }).catch(function (err) { toast(err.message, true); c.checked = !c.checked; })
      .then(function () { c.disabled = false; pfFinish(); });
  });

  /* ------------------------------------------------------------ hooks for pocket.js */
  window.SanadNet = { show: function (quiet) { return load(quiet); } };
  setSec(sec);     // also loads when the app opened straight on this tab
})();
