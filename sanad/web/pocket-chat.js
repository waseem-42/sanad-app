"use strict";
/* Sanad Pocket → Jarvis (2026-12-08, user: "make in the app (S22) a panel so I can type for Jarvis in my phone with any
   model I want from my PC"; same evening: "make the UI like the one in Claude ... let me see my old chats, make it
   exactly like Claude in the phone, even the models, make it look good when I choose one"). Chats with Jarvis, kept on
   the PC (hub/jarvis/pocket_chat.py, API hub/routes/routes_chat.py), laid out like the Claude app (in Sanad's colours):
   - top bar: ☰ the chat list (search, New chat, the chats by day; ⋯ = rename / delete), the chat's
     title (tap = rename / delete), New chat;
   - Jarvis's replies are plain text (Markdown) with Copy, Retry (the last one) and which model answered + how long;
     the user's messages are bubbles on the right; a new chat greets with the Sanad cloud and a few ideas;
   - the message box: + (a photo shrunk to 1600 px JPEG here, a text file, the "PC actions" switch: off by default,
     off = Jarvis only looks things up), the model button (a sheet: every local model in Bionic, Claude Haiku / Sonnet /
     Opus, Groq, the user's providers, each with one line about it; for this chat only, voice Jarvis keeps Admin →
     Jarvis), the mic (the app only, 1.9+: a "sanad-pocket:mic?start|stop" link the app catches on a real tap, the PC's
     Whisper writes it, the words come back through window.SanadChat.mic(state, text)), send / Stop;
   - the answer is written in as it comes (NDJSON) and keeps going on the PC when the phone sleeps: on return the page
     follows it again (/follow). One answer at a time, for whichever chat.
   Plain ES2017 like pocket.js (helpers from window.SanadPocket); confirmations use the sheet, never confirm(). */
(function () {
  var P = window.SanadPocket;
  if (!P) return;
  var $ = function (id) { return document.getElementById(id); };
  var esc = P.esc;
  var log = $("chat-log"), form = $("chat-form"), input = $("chat-text");
  var models = [], modelsAt = 0, chats = [], chatsLoaded = false, busyChat = null, chatsQ = "", listRequest = 0, qTimer = 0;
  var chatId = null, title = "", messages = [], loaded = false, loading = null, prefs = { model: "", actions: false };
  var sending = false, sentOk = false, following = false, gen = 0, mode = "";
  var liveEl = null, liveText = "", liveTools = [], liveStatus = "", liveModel = "";
  var idleMin = 0, loadingKeys = {};
  var listSig = "", viewSig = "", loadingGen = -1, seenChats = {};   /* seenChats: id -> its last view, shown at once on a switch */
  var drawTimer = 0, retryTimer = 0, attach = null, micState = "idle", drawerOpen = false, sheetId = null, optsFor = null;
  var TEXT_MAX = 8000, FILE_MAX = 60000, FILE_BYTES = 400000;
  try { chatId = localStorage.getItem("pocket-chat") || null; } catch (e) { /* private mode */ }

  /* the app's version: the mic button needs Sanad Pocket 1.9 or newer */
  var appVer = (navigator.userAgent.match(/\bSanadPocket\/(\d+)\.(\d+)/) || []);
  var hasMic = appVer.length === 3 && (+appVer[1] > 1 || (+appVer[1] === 1 && +appVer[2] >= 9));
  $("chat-mic").hidden = !hasMic;

  /* ------------------------------------------------------------ Markdown, safely (everything is escaped first) */
  function inline(s) {
    return s.split(/(`[^`\n]+`)/).map(function (part, i) {
      if (i % 2) return "<code>" + esc(part.slice(1, -1)) + "</code>";
      return P.linkify(part)
        .replace(/\*\*([^*\n]+)\*\*/g, "<b>$1</b>")
        .replace(/(^|[\s(])\*([^*\s][^*\n]*?)\*(?=[\s).,!?:;]|$)/g, "$1<i>$2</i>");
    }).join("");
  }
  function md(src) {
    var out = [], parts = String(src || "").split(/```/);
    parts.forEach(function (part, i) {
      if (i % 2) {                                    /* a code block: first line may name the language */
        var nl = part.indexOf("\n"), code = nl >= 0 && /^[\w+#.-]*$/.test(part.slice(0, nl).trim()) ? part.slice(nl + 1) : part;
        out.push('<div class="chat-code"><button type="button" class="chat-copy" data-copy-code>Copy</button><pre><code>' +
          esc(code.replace(/\n$/, "")) + "</code></pre></div>");
        return;
      }
      var list = "", para = [];
      function endPara() { if (para.length) { out.push("<p>" + para.join("<br>") + "</p>"); para = []; } }
      function endList() { if (list) { out.push("</" + list + ">"); list = ""; } }
      part.split("\n").forEach(function (line) {
        var m;
        if (!line.trim()) { endPara(); endList(); return; }
        if ((m = line.match(/^\s{0,3}#{1,4}\s+(.*)$/))) { endPara(); endList(); out.push('<p class="chat-h">' + inline(m[1]) + "</p>"); return; }
        if ((m = line.match(/^\s*[-*•]\s+(.*)$/))) { endPara(); if (list !== "ul") { endList(); out.push("<ul>"); list = "ul"; } out.push("<li>" + inline(m[1]) + "</li>"); return; }
        if ((m = line.match(/^\s*\d+[.)]\s+(.*)$/))) { endPara(); if (list !== "ol") { endList(); out.push("<ol>"); list = "ol"; } out.push("<li>" + inline(m[1]) + "</li>"); return; }
        endList();
        para.push(inline(line));
      });
      endPara(); endList();
    });
    return out.join("");
  }

  /* ------------------------------------------------------------ the chat */
  function secs(n) { return n < 10 ? n.toFixed(1) + " s" : Math.round(n) + " s"; }
  function toolChips(tools) {
    if (!tools || !tools.length) return "";
    return '<div class="chat-tools">' + tools.map(function (t) {
      return '<span class="chat-tool" title="' + esc(t.result || "") + '">' + esc(String(t.name || "").replace(/_/g, " ")) + "</span>";
    }).join("") + "</div>";
  }
  function bubble(m, last) {
    if (m.role === "user") {
      var att = "";
      if (m.image) att += '<img class="chat-img" src="/api/pocket/chat/img/' + esc(m.image) + '" alt="Photo you sent" loading="lazy">';
      if (m.file) att += '<span class="chat-filechip">' + P.svg("file") + esc(m.file.name) + "</span>";
      return '<div class="chat-msg me' + (m.voice ? " said" : "") + '" dir="auto"' + (m.voice ? ' title="Said with “Hey Jarvis”"' : "") + ">" + att +
        (m.text ? '<div class="chat-txt">' + (m.voice ? P.svg("mic") : "") + esc(m.text).replace(/\n/g, "<br>") + "</div>" : "") + "</div>";
    }
    var meta = [esc(m.model || "Jarvis")];
    if (m.secs) meta.push(secs(m.secs));
    if (m.stopped) meta.push("stopped");
    return '<div class="chat-msg him' + (m.error ? " err" : "") + '" dir="auto"><div class="chat-txt">' +
      (m.text ? md(m.text) : "<p><i>(nothing written)</i></p>") + "</div>" + toolChips(m.tools) +
      '<div class="chat-acts"><button type="button" class="chat-act" data-copy-msg="' + esc(m.id) + '" aria-label="Copy">' + P.svg("copytext") + "</button>" +
      (last ? '<button type="button" class="chat-act" data-retry aria-label="Write it again">' + P.svg("redo") + "</button>" : "") +
      '<span class="chat-by">' + meta.join(" · ") + "</span></div></div>";
  }
  function gapBelow() { return log.scrollHeight - log.scrollTop - log.clientHeight; }
  function toBottom() { log.scrollTop = log.scrollHeight; lastTop = log.scrollTop; stick = true; }
  /* follow the answer only while you're at the bottom and not holding the chat (user: "I can't go up, he drags
     the page down with him") */
  function keepUp() { if (stick && !touching) toBottom(); }
  function hello() {
    var h = new Date().getHours();
    $("chat-hello-note").textContent = "Jarvis answers here as text, never out loud.";
    $("chat-hello-text").textContent = h < 5 ? "Up late? How can I help?" : h < 12 ? "Good morning. How can I help?"
      : h < 18 ? "Good afternoon. How can I help?" : "Good evening. How can I help?";
  }
  function render(jump) {
    log.setAttribute("aria-busy", "false");
    var empty = !messages.length && !liveEl;
    if (empty) hello();
    $("chat-empty").hidden = !empty;
    var lastHim = !liveEl && !sending && messages.length > 1 && messages[messages.length - 1].role === "jarvis";
    var html = messages.map(function (m, i) { return bubble(m, lastHim && i === messages.length - 1); }).join("");
    Array.prototype.forEach.call(log.querySelectorAll(".chat-msg"), function (el) { el.parentNode.removeChild(el); });
    log.insertAdjacentHTML("beforeend", html);
    if (liveEl) { log.appendChild(liveEl); drawLive(); }
    if (jump) toBottom(); else keepUp();
  }
  function drawLive() {
    drawTimer = 0;
    if (!liveEl) return;
    liveEl.innerHTML = '<div class="chat-txt">' + (liveText ? md(liveText) : "") + "</div>" + toolChips(liveTools) +
      '<p class="chat-status"><svg class="chat-think" viewBox="0 0 64 64" aria-hidden="true"><use href="#sky-blob"/></svg>' +
      "<span>" + esc(liveStatus || (liveText ? liveModel : "Thinking…")) + "</span></p>";
    keepUp();
  }
  function drawSoon() { if (!drawTimer) drawTimer = setTimeout(drawLive, 60); }
  function startLive(model, text, tools, status) {
    liveText = text || ""; liveTools = tools || []; liveStatus = status || ""; liveModel = model || "";
    if (!liveEl) { liveEl = document.createElement("div"); liveEl.className = "chat-msg him live"; liveEl.setAttribute("dir", "auto"); }
    if (liveEl.parentNode !== log) log.appendChild(liveEl);
    $("chat-empty").hidden = true;
    drawLive();
  }
  function endLive() {
    if (liveEl && liveEl.parentNode) liveEl.parentNode.removeChild(liveEl);
    liveEl = null;
    clearTimeout(drawTimer); drawTimer = 0;
  }
  function setBusy(on) {
    $("chat-send").hidden = on;
    $("chat-stop").hidden = !on;
    if (on) P.mood("think", 600000); else P.mood("idle", 0);
  }
  function showTitle() {
    $("chat-title-text").textContent = title || "New chat";
    $("chat-title").classList.toggle("has", !!chatId);
  }
  function setChat(id, t) {
    chatId = id || null;
    title = t || "";
    try { if (chatId) localStorage.setItem("pocket-chat", chatId); else localStorage.removeItem("pocket-chat"); } catch (e) { /* private mode */ }
    showTitle();
    syncSelection();
  }

  /* ------------------------------------------------------------ the answer as it's written (NDJSON) */
  function onEvent(ev) {
    if (!ev || typeof ev !== "object") return;
    if (ev.type === "sent") {
      sentOk = true;
      if (ev.chat) { setChat(ev.chat.id, ev.chat.title); chatsLoaded = false; if (drawerOpen) loadChats(); }
      if (mode !== "retry") messages.push(ev.message);
      render(true);
    } else if (ev.type === "live") {
      startLive(ev.model, ev.text, ev.tools, ev.status);
      setBusy(true);
    } else if (ev.type === "delta") {
      if (!liveEl) startLive(liveModel);
      liveText += ev.text || ""; drawSoon();
    } else if (ev.type === "status") {
      liveStatus = ev.text || ""; drawSoon();
    } else if (ev.type === "tool") {
      liveTools.push({ name: ev.name, result: ev.result }); drawSoon();
    } else if (ev.type === "done") {
      endLive();
      if (ev.message) messages.push(ev.message);
      sending = false;
      setBusy(false);
      render();                                        /* reading higher up? you stay there */
      chatsLoaded = false;
      if (drawerOpen) loadChats();
    }
  }
  /* mine: the gen this stream belongs to. Another chat opened (gen changed): stop reading, the PC carries on. */
  function readStream(resp, mine) {
    function each(l) { if (mine === gen && l.trim()) { try { onEvent(JSON.parse(l)); } catch (e) { /* a broken line */ } } }
    if (!resp.body || !resp.body.getReader || !window.TextDecoder) {
      return resp.text().then(function (t) { t.split("\n").forEach(each); });
    }
    var reader = resp.body.getReader(), dec = new TextDecoder(), buf = "";
    function pump() {
      if (mine !== gen) { try { reader.cancel(); } catch (e) { /* gone */ } return Promise.resolve(); }
      return reader.read().then(function (r) {
        if (r.done) { each(buf); return; }
        buf += dec.decode(r.value, { stream: true });
        var lines = buf.split("\n");
        buf = lines.pop();
        lines.forEach(each);
        return pump();
      });
    }
    return pump();
  }
  function streamFrom(method, url, body) {
    var mine = gen;
    var opt = { method: method, headers: {}, cache: "no-store" };
    if (body !== undefined) { opt.headers["Content-Type"] = "application/json"; opt.body = JSON.stringify(body); }
    return fetch(url, opt).then(function (r) {
      if (!r.ok) {
        return r.json().catch(function () { return null; }).then(function (j) {
          var e = new Error((j && j.text) || ("The PC said no (" + r.status + ")"));
          e.refused = true;
          throw e;
        });
      }
      return readStream(r, mine);
    }).then(function () { return mine === gen; }, function (e) {
      if (mine !== gen) return false;
      throw e;
    });
  }
  /* the answer is still being written on the PC (the phone slept, the page reopened): follow it again */
  function follow() {
    if (following || sending || !chatId) return Promise.resolve();
    following = true;
    return streamFrom("GET", "/api/pocket/chat/follow?chat=" + encodeURIComponent(chatId)).then(function (here) {
      if (!here) return;
      following = false;
      if (liveEl) { endLive(); setBusy(false); return load(true); }   /* it ended without "done" here: read what was saved */
    }, function () {
      following = false;
      if (liveEl) { liveStatus = "Lost the PC for a moment. The answer keeps going there."; drawLive(); }
    });
  }

  /* ------------------------------------------------------------ models */
  function labelOf(id) {
    var m = models.filter(function (x) { return x.id === id; })[0];
    return m ? m.name : String(id).replace(/^[a-z]+:/, "").split("/").pop() || "Model";
  }
  function current() { return models.filter(function (x) { return x.id === prefs.model; })[0] || null; }
  function showModel() {
    if (!prefs.model && models.length) {
      var first = models.filter(function (m) { return m.note === "loaded"; })[0] || models[0];
      prefs.model = first.id;
    }
    var m = current();
    $("chat-model-name").textContent = m ? (m.short || m.name) : prefs.model ? labelOf(prefs.model) : "Model";
    $("chat-pc").hidden = !prefs.actions;
    $("chat-actions").checked = prefs.actions;
  }
  function loadModels(force) {
    if (!force && models.length && Date.now() - modelsAt < 60000) return Promise.resolve();
    return P.api("GET", "/api/pocket/chat/models", undefined, { timeout: 10000 }).then(function (d) {
      models = Array.isArray(d.models) ? d.models : [];
      modelsAt = Date.now();
      idleMin = +d.idle_minutes || 0;
      showModel();
      if (sheetId === "cm-sheet") drawModels();
    }).catch(function (e) {
      if (sheetId === "cm-sheet" && !models.length) $("cm-list").innerHTML = '<p class="cs-none">' + esc(e.unreachable ? "Waiting for the PC…" : e.message) + "</p>";
    });
  }
  function drawModels() {
    var groups = {}, order = [], html = "";
    models.forEach(function (m) {
      if (!groups[m.group]) { groups[m.group] = []; order.push(m.group); }
      groups[m.group].push(m);
    });
    /* a local model has a switch: loaded on the PC or not (2026-12-08, user: "a switch so I can load and unload the
       local model on my PC from my phone"), next to picking it */
    function row(m, gone) {
      var on = m.id === prefs.model, busy = loadingKeys[m.key] || (m.loading ? "on" : "");
      var state = !m.key || gone ? "" : busy ? '<small class="cm-st busy">' + (busy === "off" ? "Unloading…" : "Loading on the PC…") + "</small>"
        : m.loaded ? '<small class="cm-st on">Loaded on the PC</small>' : '<small class="cm-st">Not loaded</small>';
      var pick = '<button type="button" class="cm-pick" role="option" aria-selected="' + on + '" data-model="' + esc(m.id) + '">' +
        '<span class="cm-t"><b>' + esc(m.name) + "</b><small>" + esc(gone ? "Not available right now" : m.desc || "") + "</small>" + state +
        "</span>" + '<span class="cm-tick">' + P.svg("check") + "</span></button>";
      var sw = !m.key || gone ? "" : '<label class="cm-load' + (busy ? " busy" : "") + '"><input type="checkbox" role="switch" data-load="' +
        esc(m.key) + '"' + ((busy ? busy === "on" : m.loaded) ? " checked" : "") + (busy ? " disabled" : "") + ' aria-label="' +
        esc("Keep " + m.name + " loaded on the PC") + '"><span class="ca-tr" aria-hidden="true"></span></label>';
      return '<div class="cm-row' + (on ? " on" : "") + '">' + pick + sw + "</div>";
    }
    if (prefs.model && !current()) html += row({ id: prefs.model, name: labelOf(prefs.model) }, true);
    html += order.map(function (g) { return '<p class="cm-g">' + esc(g) + "</p>" + groups[g].map(function (m) { return row(m); }).join(""); }).join("");
    $("cm-list").innerHTML = html || '<p class="cs-none">Loading models…</p>';
    var locals = models.some(function (m) { return m.key; });
    $("cm-foot-load").hidden = !locals;
    $("cm-foot-load").textContent = "The switch loads a model on the PC's GPU or frees it." + (idleMin > 0 ?
      " A loaded model frees itself after " + idleMin + " min unused (Admin → Jarvis → AI models → On this PC)." : "");
  }
  /* the switch: load it on the PC (can take a minute for a big one) or unload it */
  $("cm-list").addEventListener("change", function (ev) {
    var box = ev.target;
    if (!box || !box.hasAttribute || !box.hasAttribute("data-load")) return;
    var key = box.getAttribute("data-load"), on = box.checked;
    var m = models.filter(function (x) { return x.key === key; })[0], name = m ? m.name : key;
    loadingKeys[key] = on ? "on" : "off";
    drawModels();
    P.api("POST", "/api/pocket/chat/models/load", { key: key, on: on }, { timeout: 300000 }).then(function (d) {
      models.forEach(function (x) { if (x.key === key) { x.loaded = !!d.loaded; x.note = d.loaded ? "loaded" : ""; } });
      P.toast(d.text || name + (on ? " is loaded" : " is unloaded"));
    }).catch(function (e) {
      P.toast(e.timedOut && on ? name + " is still loading on the PC." : e.message, true);
    }).then(function () {
      delete loadingKeys[key];
      if (sheetId === "cm-sheet") drawModels();
      loadModels(true);
    });
  });
  $("chat-model").addEventListener("click", function () {
    drawModels();
    openSheet("cm-sheet");
    loadModels(true);
  });
  $("cm-list").addEventListener("click", function (ev) {
    var b = ev.target.closest("[data-model]");
    if (!b) return;
    prefs.model = b.getAttribute("data-model");
    showModel();
    closeSheet();
    P.api("POST", "/api/pocket/chat/prefs", { model: prefs.model }).catch(function () { /* remembered when it's sent */ });
  });

  /* ------------------------------------------------------------ sheets (model, +, a chat's options) and the chat list */
  function openSheet(id) {
    if (sheetId === id) return;
    if (sheetId) closeSheet();
    sheetId = id;
    $(id).hidden = false;
    P.layer(closeSheet);
    setTimeout(function () { if (sheetId === id) $(id).classList.add("on"); }, 10);
  }
  function closeSheet(fromHistory) {
    if (!sheetId) return;
    var id = sheetId;
    sheetId = null;
    $(id).classList.remove("on");
    setTimeout(function () { if (sheetId !== id) $(id).hidden = true; }, 180);
    if (fromHistory !== true) P.unlayer(closeSheet);
  }
  ["cm-sheet", "ca-sheet", "co-sheet"].forEach(function (id) {
    $(id).addEventListener("click", function (ev) { if (ev.target === $(id)) closeSheet(); });
  });
  /* inside the PC's /admin (pocket.js embed) on a wide screen the chat list stays open on the left, like Claude on a
     computer: no Back layer, nothing closes it */
  var wide = window.matchMedia ? window.matchMedia("(min-width: 820px)") : null, layered = false;
  function pinned() { return !!wide && wide.matches && document.documentElement.classList.contains("embed"); }
  function openDrawer(swiped) {
    if (drawerOpen) return;
    drawerOpen = true;
    $("chat-drawer").hidden = false;
    $("chat-menu").setAttribute("aria-expanded", "true");
    layered = !pinned();
    if (layered) P.layer(closeDrawer);
    if (swiped === true) $("chat-drawer").classList.add("on");     /* already on screen, under the finger */
    else setTimeout(function () { if (drawerOpen) $("chat-drawer").classList.add("on"); }, 10);
    if (chatsLoaded) drawChats();
    loadChats();
  }
  function closeDrawer(fromHistory) {
    if (!drawerOpen || pinned()) return;
    drawerOpen = false;
    $("chat-drawer").classList.remove("on");
    $("chat-menu").setAttribute("aria-expanded", "false");
    setTimeout(function () { if (!drawerOpen) $("chat-drawer").hidden = true; }, 200);
    if (fromHistory !== true && layered) P.unlayer(closeDrawer);
    layered = false;
  }
  if (wide && wide.addListener) wide.addListener(function () { if (pinned()) openDrawer(); else closeDrawer(); });
  $("chat-menu").addEventListener("click", function () { openDrawer(); });
  $("cd-close").addEventListener("click", function () { closeDrawer(); });
  $("chat-drawer").addEventListener("click", function (ev) { if (ev.target === $("chat-drawer")) closeDrawer(); });
  $("cd-new").addEventListener("click", function () { closeDrawer(); newChat(); });
  function loadChats() {
    var request = ++listRequest;
    return P.api("GET", "/api/pocket/chats?q=" + encodeURIComponent(chatsQ), undefined, { timeout: 10000 }).then(function (d) {
      if (request !== listRequest) return;
      chats = Array.isArray(d.chats) ? d.chats : [];
      busyChat = d.busy || null;
      chatsLoaded = !chatsQ;
      var sig = JSON.stringify([chats, busyChat, chatsQ]);
      if (sig === listSig && $("cd-list").children.length) return;   /* nothing new: no redraw */
      listSig = sig;
      drawChats();
    }).catch(function (e) {
      if (request !== listRequest) return;
      $("cd-list").setAttribute("aria-busy", "false");
      if (!chats.length) $("cd-list").innerHTML = '<p class="cs-none">' + esc(e.unreachable ? "Waiting for the PC…" : e.message) + "</p>";
    });
  }
  function dayOf(ts) {
    var d = new Date(), today = new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime() / 1000, day = 86400;
    if (ts >= today) return "Today";
    if (ts >= today - day) return "Yesterday";
    if (ts >= today - 7 * day) return "Previous 7 days";
    if (ts >= today - 30 * day) return "Previous 30 days";
    var t = new Date(ts * 1000);
    return ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November",
      "December"][t.getMonth()] + " " + t.getFullYear();
  }
  function syncSelection() {
    var fresh = $("cd-new");
    if (chatId) fresh.removeAttribute("aria-current");
    else fresh.setAttribute("aria-current", "true");
    Array.prototype.forEach.call($("cd-list").querySelectorAll("[data-open]"), function (button) {
      var current = button.getAttribute("data-open") === chatId;
      button.parentNode.classList.toggle("on", current);
      if (current) button.setAttribute("aria-current", "true");
      else button.removeAttribute("aria-current");
    });
  }
  function drawChats() {
    var html = "", last = "";
    chats.forEach(function (c) {
      var g = dayOf(c.updated || 0);
      if (g !== last) { html += '<p class="cd-g">' + esc(g) + "</p>"; last = g; }
      html += '<div class="cd-chat' + (c.id === chatId ? " on" : "") + (c.voice ? " voice" : "") + '"><button type="button" class="cd-open" data-open="' + esc(c.id) + '"' +
        (c.id === chatId ? ' aria-current="true"' : "") + ">" + (c.voice ? P.svg("mic") : "") + '<span dir="auto">' + esc(c.title || "New chat") + "</span>" +
        (c.id === busyChat ? '<i class="cd-busy" title="Jarvis is writing"></i>' : "") + "</button>" +
        '<button type="button" class="icon-b cd-more" data-more="' + esc(c.id) + '" aria-label="Rename or delete ' + esc(c.title || "this chat") + '">' +
        P.svg("more") + "</button></div>";
    });
    $("cd-list").setAttribute("aria-busy", "false");
    $("cd-list").innerHTML = html || '<p class="cs-none">' + (chatsQ ? "No chats match “" + esc(chatsQ) + "”." :
      "No chats yet. What you ask Jarvis here is kept on the PC, and shows up in this list.") + "</p>";
  }
  $("cd-q").addEventListener("input", function () {
    clearTimeout(qTimer);
    qTimer = setTimeout(function () { chatsQ = $("cd-q").value.trim(); loadChats(); }, 250);
  });
  $("cd-list").addEventListener("click", function (ev) {
    var o = ev.target.closest("[data-open]"), more = ev.target.closest("[data-more]");
    if (more) { openOpts(more.getAttribute("data-more")); return; }
    if (!o) return;
    var id = o.getAttribute("data-open");
    closeDrawer();
    if (id !== chatId) switchTo(id, (chats.filter(function (c) { return c.id === id; })[0] || {}).title);
  });
  function chatTitle(id) {
    var c = chats.filter(function (x) { return x.id === id; })[0];
    return c ? c.title : id === chatId ? title : "";
  }
  function openOpts(id) {
    optsFor = id;
    $("co-title").textContent = chatTitle(id) || "This chat";
    $("co-name").value = chatTitle(id);
    openSheet("co-sheet");
  }
  $("chat-title").addEventListener("click", function () { if (chatId) openOpts(chatId); });
  $("co-form").addEventListener("submit", function (ev) {
    ev.preventDefault();
    var id = optsFor, name = $("co-name").value.trim();
    if (!name) { $("co-name").focus(); return; }
    P.api("POST", "/api/pocket/chats/" + encodeURIComponent(id) + "/rename", { title: name }, { timeout: 10000 }).then(function (d) {
      chats.forEach(function (c) { if (c.id === id) c.title = d.title; });
      if (id === chatId) { title = d.title; showTitle(); }
      closeSheet();
      if (drawerOpen) drawChats();
    }).catch(function (e) { P.toast(e.message, true); });
  });
  $("co-delete").addEventListener("click", function () {
    var id = optsFor, name = chatTitle(id) || "This chat";
    closeSheet();
    setTimeout(function () {
      P.ask("Delete this chat?", "“" + name + "” and its photos are deleted from the PC. This can't be undone.", "Delete", function () {
        return P.api("POST", "/api/pocket/chats/" + encodeURIComponent(id) + "/delete", undefined, { timeout: 10000 }).then(function () {
          chats = chats.filter(function (c) { return c.id !== id; });
          if (id === chatId) newChat(true);
          if (drawerOpen) drawChats();
          P.toast("Chat deleted");
        }).catch(function (e) { P.toast(e.message, true); });
      });
    }, 80);
  });
  /* open another chat (id) or a new one (null). An answer being written keeps going on the PC. */
  function switchTo(id, t) {
    gen++;
    sending = false; following = false; mode = "";
    endLive(); setBusy(false);
    var seen = id && seenChats[id];
    messages = seen && Array.isArray(seen.messages) ? seen.messages : [];   /* opened before: shown at once, then refreshed */
    setChat(id, t || (seen && seen.title) || "");
    loaded = false;
    viewSig = "";
    if (seen || !id) render(true);
    else {                                   /* never opened here: empty for the few ms it takes, no "How can I help?" flash */
      Array.prototype.forEach.call(log.querySelectorAll(".chat-msg"), function (el) { el.parentNode.removeChild(el); });
      $("chat-empty").hidden = true;
    }
    if (id) { log.setAttribute("aria-busy", "true"); load(true); }
    else loaded = true;
  }
  function newChat(quiet) {
    if (chatId || messages.length || sending || loading) switchTo(null);
    if (quiet !== true) input.focus();
  }
  $("chat-new").addEventListener("click", function () { newChat(); });

  /* ------------------------------------------------------------ loading */
  function load(force) {
    /* a load for ANOTHER chat (the one you just left, or the 6 s look) is not this one: until 2026-12-08 its promise was
       reused, the new chat's answer was thrown away, and the click seemed to do nothing until the next look */
    if (loading && loadingGen === gen) return loading;
    if (loaded && !force) return Promise.resolve();
    var mine = gen, req;
    loadingGen = gen;
    req = loading = P.api("GET", "/api/pocket/chat?id=" + encodeURIComponent(chatId || ""), undefined, { timeout: 10000 }).then(function (d) {
      if (mine !== gen) return;
      if (d.id) seenChats[d.id] = d;
      var first = !loaded;                              /* a chat just opened starts at its end; a reload keeps your place */
      loaded = true;
      prefs = { model: d.model || prefs.model, actions: !!d.actions };
      if (chatId && !d.id) setChat(null, "");          /* deleted (here or on another device): a new chat */
      else if (d.id) { title = d.title || title; showTitle(); }
      var got = Array.isArray(d.messages) ? d.messages : [], end = got[got.length - 1] || {};
      var sig = JSON.stringify([d.id, d.title, got.length, end.id, (end.text || "").length, !!d.busy]);
      if (!first && sig === viewSig && !d.busy) return;             /* the 6 s look found nothing new */
      viewSig = sig;
      if (!sending) messages = got;
      if (d.busy && d.live && !sending) { startLive(d.live.model, d.live.text, d.live.tools, d.live.status); setBusy(true); }
      else if (!d.busy && !sending) { endLive(); setBusy(false); }
      showModel();
      render(first);
      if (d.busy && !sending) follow();
    }).catch(function (e) {
      if (mine !== gen) return;
      log.setAttribute("aria-busy", "false");
      if (!loaded) {
        clearTimeout(retryTimer);                       /* try again by itself (the PC may be starting) */
        retryTimer = setTimeout(function () { if (!loaded && P.tab && P.tab() === "jarvis") show(true); }, 5000);
        $("chat-empty").hidden = false;
        $("chat-hello-text").textContent = e.unreachable ? "Waiting for the PC…" : "Couldn't open the chat";
        $("chat-hello-note").textContent = e.unreachable ? "Your chats show here as soon as it answers." : e.message;
      }
    }).then(function () { if (loading === req) loading = null; });
    return req;
  }
  function show(force) {
    showTitle();
    if (!P.visible()) return Promise.resolve();
    lookAgain();
    if (drawerOpen) loadChats();
    return Promise.all([loadModels(force), load(force || !loaded)]);
  }

  /* ------------------------------------------------------------ sending */
  function canSend() { return !!(input.value.trim() || attach); }
  function updateSend() { $("chat-send").classList.toggle("ready", canSend()); }
  function check(model) {
    var m = current();
    if (!model) { P.toast("Pick a model first", true); return false; }
    if (attach && attach.image && m && m.vision === false) {
      P.toast(m.name + " can't see photos. Pick Claude or a local model that can.", true); return false;
    }
    return true;
  }
  function send() {
    if (sending || liveEl) return;
    var text = input.value.trim(), model = prefs.model;
    if (!text && !attach) { input.focus(); return; }
    if (text.length > TEXT_MAX) { P.toast("That's too long: up to " + TEXT_MAX + " characters", true); return; }
    if (!check(model)) return;
    var body = { chat: chatId, text: text, model: model, actions: prefs.actions };
    if (attach && attach.image) body.image = attach.image;
    if (attach && attach.file) body.file = attach.file;
    var was = input.value, wasAttach = attach;
    sending = true; sentOk = false; mode = "send";
    setBusy(true);
    startLive(labelOf(model));
    input.value = ""; grow(); clearAttach();     /* back in the box if the PC never got it */
    function giveBack() {
      if (!input.value) { input.value = was; grow(); }
      if (!attach && wasAttach) setAttach(wasAttach);
    }
    streamFrom("POST", "/api/pocket/chat", body).then(function (here) {
      if (!here) return;
      sending = false;
      if (liveEl) { endLive(); setBusy(false); load(true); }
    }, function (e) {
      sending = false;
      if (e.refused || !sentOk) {
        endLive(); setBusy(false); giveBack();
        P.toast(e.refused ? e.message : "Couldn't reach the PC. Try again.", true);
        if (e.refused) load(true);
      } else if (liveEl) { liveStatus = "Lost the PC for a moment. The answer keeps going there."; drawLive(); }
    });
  }
  /* Retry: the last answer is written again (with the model picked now) */
  function retry() {
    if (sending || liveEl || !chatId) return;
    var gone = messages[messages.length - 1], model = prefs.model;
    if (!gone || gone.role !== "jarvis" || !model) return;
    sending = true; sentOk = false; mode = "retry";
    messages.pop();
    setBusy(true);
    startLive(labelOf(model));
    render(true);
    streamFrom("POST", "/api/pocket/chat/retry", { chat: chatId, model: model, actions: prefs.actions }).then(function (here) {
      if (!here) return;
      sending = false;
      if (liveEl) { endLive(); setBusy(false); load(true); }
    }, function (e) {
      sending = false;
      if (e.refused || !sentOk) {
        endLive(); setBusy(false);
        messages.push(gone); render(true);
        P.toast(e.refused ? e.message : "Couldn't reach the PC. Try again.", true);
      } else if (liveEl) { liveStatus = "Lost the PC for a moment. The answer keeps going there."; drawLive(); }
    });
  }
  form.addEventListener("submit", function (ev) { ev.preventDefault(); send(); });
  input.addEventListener("keydown", function (ev) {     /* like the Claude app: Enter is a new line; Ctrl+Enter sends */
    if (ev.key === "Enter" && (ev.ctrlKey || ev.metaKey) && !ev.isComposing) { ev.preventDefault(); send(); }
  });
  function grow() {
    input.style.height = "auto";
    input.style.height = Math.min(input.scrollHeight + 2, Math.round(window.innerHeight * 0.4)) + "px";
    updateSend();
  }
  input.addEventListener("input", grow);
  /* send / stop keep the keyboard up (a tap would blur the box first and move the button) */
  ["chat-send", "chat-stop"].forEach(function (id) {
    $(id).addEventListener("mousedown", function (ev) { ev.preventDefault(); });
  });
  $("chat-stop").addEventListener("click", function () {
    var b = $("chat-stop");
    b.disabled = true;
    P.api("POST", "/api/pocket/chat/stop", undefined, { timeout: 10000 }).catch(function (e) { P.toast(e.message, true); })
      .then(function () { b.disabled = false; });
  });
  $("chat-ideas").addEventListener("click", function (ev) {
    var b = ev.target.closest("[data-idea]");
    if (!b) return;
    input.value = b.getAttribute("data-idea");
    grow();
    send();
  });
  $("chat-plus").addEventListener("click", function () { openSheet("ca-sheet"); });
  $("chat-pc").addEventListener("click", function () { openSheet("ca-sheet"); });
  $("chat-actions").addEventListener("change", function () {
    var on = $("chat-actions").checked;
    prefs.actions = on;
    showModel();
    P.toast(on ? "Jarvis can act on the PC from this chat" : "Jarvis only looks things up now");
    P.api("POST", "/api/pocket/chat/prefs", { actions: on }).catch(function (e) {
      prefs.actions = !on; showModel(); P.toast(e.message, true);
    });
  });
  log.addEventListener("click", function (ev) {
    if (ev.target.closest("[data-retry]")) { retry(); return; }
    var b = ev.target.closest("[data-copy-code], [data-copy-msg]");
    if (!b) return;
    var text = "";
    if (b.hasAttribute("data-copy-code")) text = b.parentNode.querySelector("code").textContent;
    else {
      var id = b.getAttribute("data-copy-msg");
      var m = messages.filter(function (x) { return x.id === id; })[0];
      text = m ? m.text : "";
    }
    if (text) P.copy(text);
  });
  /* Claude & Codex waits for the user: pocket.js calls this. Its row in the chat list left 2026-12-08 (the ✦ button at the
     top has the count), so ☰ no longer shows a dot for it either. */
  function ai(n) { $("chat-menu-badge").hidden = true; }

  /* ------------------------------------------------------------ attachments */
  function clearAttach() {
    attach = null;
    $("chat-att").hidden = true;
    $("chat-att-img").hidden = true;
    $("chat-att-img").removeAttribute("src");
    $("chat-file").value = "";
    $("chat-photo").value = "";
    updateSend();
  }
  function setAttach(a) {
    attach = a;
    $("chat-att").hidden = false;
    $("chat-att-name").textContent = a.name;
    $("chat-att-img").hidden = !a.image;
    $("chat-att-ic").style.display = a.image ? "none" : "";
    if (a.image) $("chat-att-img").src = a.image;
    updateSend();
  }
  $("chat-att-x").addEventListener("click", clearAttach);
  function shrink(file) {             /* any photo -> a JPEG of at most 1600 px (EXIF turned by the browser) */
    return new Promise(function (resolve, reject) {
      var url = URL.createObjectURL(file), img = new Image();
      img.onload = function () {
        var k = Math.min(1, 1600 / Math.max(img.naturalWidth, img.naturalHeight));
        var c = document.createElement("canvas");
        c.width = Math.max(1, Math.round(img.naturalWidth * k)); c.height = Math.max(1, Math.round(img.naturalHeight * k));
        c.getContext("2d").drawImage(img, 0, 0, c.width, c.height);
        URL.revokeObjectURL(url);
        resolve(c.toDataURL("image/jpeg", 0.85));
      };
      img.onerror = function () { URL.revokeObjectURL(url); reject(new Error("That photo couldn't be opened.")); };
      img.src = url;
    });
  }
  function picked() {
    var f = this.files && this.files[0];
    if (!f) return;
    closeSheet();
    if (/^image\//.test(f.type)) {
      shrink(f).then(function (data) { setAttach({ name: f.name || "Photo", image: data }); })
        .catch(function (e) { P.toast(e.message, true); clearAttach(); });
      return;
    }
    if (f.size > FILE_BYTES) { P.toast("Text files up to " + Math.round(FILE_BYTES / 1000) + " KB", true); clearAttach(); return; }
    var r = new FileReader();
    r.onload = function () {
      var t = String(r.result || "");
      if (/\u0000/.test(t.slice(0, 2000))) { P.toast("That isn't a text file. Send photos or text files.", true); clearAttach(); return; }
      if (t.length > FILE_MAX) { P.toast("That file is too long for the chat", true); clearAttach(); return; }
      setAttach({ name: f.name || "file.txt", file: { name: f.name || "file.txt", text: t } });
    };
    r.onerror = function () { P.toast("That file couldn't be read.", true); clearAttach(); };
    r.readAsText(f);
  }
  $("chat-photo").addEventListener("change", picked);
  $("chat-file").addEventListener("change", picked);

  /* ------------------------------------------------------------ the screen and the keyboard (2026-12-08, user: "when I
     tap the box to type it hides the stuff at the bottom and it's glitchy"). Before, focusing the box hid the tabs at
     once and the keyboard moved things again a moment later (two jumps, and a third on blur). Now the tab is a fixed
     screen whose chat scrolls by itself (pocket.css), and "the keyboard is up" (html.kb-up) is read from the window's
     real height: the tabs step aside in the same frame as the keyboard comes, and come back when it goes (on every
     tab: the app shrinks the page for the keyboard since 1.10, so the tabs would sit on top of it). */
  var root = document.documentElement, fullH = 0, fullW = 0, kbUp = false;
  function measure() {
    var vv = window.visualViewport, ih = window.innerHeight, w = window.innerWidth;
    var seen = vv ? Math.min(ih, vv.height) : ih;
    if (w !== fullW) { fullW = w; fullH = 0; }                 /* turned: learn the full height again */
    if (ih > fullH) fullH = ih;
    var a = document.activeElement, typing = !!a && (a.tagName === "TEXTAREA" || (a.tagName === "INPUT" && a.type !== "checkbox"));
    var up = typing && fullH - seen > 120;
    /* a browser that lays the keyboard over the page (no resizes-content): lift the screen by what it covers */
    var gap = vv ? Math.max(0, Math.round(ih - vv.height - vv.offsetTop)) : 0;
    root.style.setProperty("--kb-gap", (up ? gap : 0) + "px");
    if (!up) {
      var tabs = document.querySelector(".tabs");
      if (tabs && tabs.offsetHeight) root.style.setProperty("--tabs-h", tabs.offsetHeight + "px");
    }
    if (up !== kbUp) {
      var pinned = stick;
      kbUp = up;
      root.classList.toggle("kb-up", up);
      if (pinned) toBottom();                                  /* the last message stays in sight */
    }
    if (window.scrollY && P.tab && P.tab() === "jarvis") window.scrollTo(0, 0);   /* the page never scrolls on this tab */
  }
  var measureSoon = 0;
  function remeasure() { if (!measureSoon) measureSoon = setTimeout(function () { measureSoon = 0; measure(); }, 16); }
  window.addEventListener("resize", remeasure);
  if (window.visualViewport) {
    window.visualViewport.addEventListener("resize", remeasure);
    window.visualViewport.addEventListener("scroll", remeasure);
  }
  document.addEventListener("focusin", remeasure);
  document.addEventListener("focusout", function () { setTimeout(measure, 60); });
  /* the chat sticks to its last message while you're at the bottom (and lets you read up while he writes) */
  var stick = true, touching = false, lastTop = 0;
  log.addEventListener("scroll", function () {
    var top = log.scrollTop, gap = gapBelow();
    if (gap < 40) stick = true;                        /* back at the bottom: follow him again */
    else if (top < lastTop) stick = false;             /* you went up (not the page shrinking: that stays at 0 gap) */
    lastTop = top;
  }, { passive: true });
  /* while a finger holds the chat nothing moves it; letting go at the bottom follows again */
  log.addEventListener("touchstart", function () { touching = true; }, { passive: true });
  function letGo() { touching = false; if (gapBelow() < 40) stick = true; }
  log.addEventListener("touchend", letGo, { passive: true });
  log.addEventListener("touchcancel", letGo, { passive: true });

  /* ------------------------------------------------------------ swipe right: the chat list follows the finger
     (user: "when I swipe from left to right I can see my old chats"), swipe left on it: away. Like the Claude app. In
     Sanad Pocket 1.10+ the middle of the left edge is kept for this swipe while this tab shows (edge(), the app). */
  var wrap = $("chat-drawer"), pane = wrap.querySelector(".cd"), sw = null;
  function swStart(ev, want) {
    sw = null;
    if (ev.touches.length !== 1) return;
    var t = ev.touches[0], el = ev.target;
    if (want === "open") {
      if (drawerOpen || sheetId || !(P.tab && P.tab() === "jarvis")) return;
      if (el.closest && (el.closest("textarea, input, .chat-form") || (el.closest("pre") && el.closest("pre").scrollLeft > 0))) return;
    } else if (!drawerOpen) return;
    sw = { want: want, mode: "", x: t.clientX, y: t.clientY, dx: 0, w: 0, px: t.clientX, pt: Date.now(), v: 0 };
  }
  function swMove(ev) {
    if (!sw || sw.mode === "no") return;
    var t = ev.touches[0], dx = t.clientX - sw.x, dy = t.clientY - sw.y, now = Date.now();
    if (!sw.mode) {
      if (Math.abs(dx) < 10 && Math.abs(dy) < 10) return;
      var across = Math.abs(dx) > Math.abs(dy) * 1.3, right = dx > 0;
      if (!across || (sw.want === "open") !== right) { sw.mode = "no"; return; }
      sw.mode = sw.want;
      sw.x = t.clientX; dx = 0;                                /* from here on, no jump */
      sw.w = pane.offsetWidth || Math.min(window.innerWidth * 0.86, 360);
      if (sw.want === "open") { wrap.hidden = false; if (document.activeElement === input) input.blur(); }
      wrap.classList.add("drag");
    }
    if (ev.cancelable) ev.preventDefault();                    /* the chat doesn't scroll under the finger */
    if (now > sw.pt) { sw.v = (t.clientX - sw.px) / (now - sw.pt); sw.px = t.clientX; sw.pt = now; }
    sw.dx = dx;
    var off = sw.want === "open" ? Math.min(0, Math.max(-sw.w, dx - sw.w)) : Math.min(0, Math.max(-sw.w, dx));
    pane.style.transform = "translateX(" + Math.round(off) + "px)";
    wrap.style.background = "rgba(0,0,0," + (0.6 * (1 + off / sw.w)).toFixed(3) + ")";
  }
  function swEnd() {
    var s = sw;
    sw = null;
    if (!s || !s.mode || s.mode === "no") return;
    var p = s.dx / s.w, open;
    if (s.want === "open") open = s.dx > 24 && (p > 0.35 || s.v > 0.4);
    else open = !(p < -0.3 || s.v < -0.4);
    wrap.classList.remove("drag");                             /* the rest slides from where the finger left it */
    if (open) wrap.classList.add("on");
    pane.style.transform = "";
    wrap.style.background = "";
    if (s.want === "open") {
      if (open) openDrawer(true);
      else setTimeout(function () { if (!drawerOpen) wrap.hidden = true; }, 220);
    } else if (!open) closeDrawer();
  }
  var tab = $("tab-jarvis"), act = { passive: false };
  tab.addEventListener("touchstart", function (ev) { swStart(ev, "open"); }, { passive: true });
  tab.addEventListener("touchmove", swMove, act);
  tab.addEventListener("touchend", swEnd);
  tab.addEventListener("touchcancel", function () { if (sw) { sw.dx = 0; sw.v = 0; } swEnd(); });
  wrap.addEventListener("touchstart", function (ev) { swStart(ev, "close"); }, { passive: true });
  wrap.addEventListener("touchmove", swMove, act);
  wrap.addEventListener("touchend", swEnd);
  wrap.addEventListener("touchcancel", function () { if (sw) { sw.dx = 0; sw.v = 0; } swEnd(); });

  /* the app keeps the middle of the left edge for that swipe only while this tab shows (Sanad Pocket 1.10+) */
  var edgeAsked = null, edgeFrame = null, edgeN = 0;
  var hasEdge = appVer.length === 3 && (+appVer[1] > 1 || (+appVer[1] === 1 && +appVer[2] >= 10));
  function tabbed(on) {
    measure();
    if (!hasEdge || edgeAsked === on) return;
    edgeAsked = on;
    if (!edgeFrame) {
      edgeFrame = document.createElement("iframe");
      edgeFrame.hidden = true;
      edgeFrame.setAttribute("aria-hidden", "true");
      edgeFrame.setAttribute("tabindex", "-1");
      document.body.appendChild(edgeFrame);
    }
    edgeFrame.src = "sanad-pocket:edge?" + (on ? "on" : "off") + "&n=" + (++edgeN);
  }

  /* ------------------------------------------------------------ the mic button (the app records; the PC's Whisper writes) */
  function mic(state, text) {
    var a = $("chat-mic");
    micState = state;
    a.classList.toggle("rec", state === "recording");
    a.classList.toggle("busy", state === "working");
    a.setAttribute("href", state === "recording" ? "sanad-pocket:mic?stop" : "sanad-pocket:mic?start");
    a.setAttribute("aria-label", state === "recording" ? "Stop and write it down" : "Speak (the PC writes it down)");
    if (state === "text" && text) {
      var v = input.value;
      input.value = v + (v && !/\s$/.test(v) ? " " : "") + text;
      grow();
      input.focus();
    } else if (state === "error" && text) P.toast(text, true);
    else if (state === "empty") P.toast("Didn't hear any words. Try again.");
    if (state === "text" || state === "error" || state === "empty") mic("idle");
  }

  /* "Hey Jarvis" talks land in today's voice chat on the PC (pocket_chat.voice_turn) and a chat may change on the other
     device: while this tab is on screen and idle, look again every few seconds (the open chat + the list when it shows) */
  var looking = false;
  function lookAgain() {                       /* started by show(): the first time the Jarvis tab is on screen */
    if (looking) return;
    looking = true;
    (function look() {
      setTimeout(look, 6000);
      if (!P.visible() || !(P.tab && P.tab() === "jarvis") || sending || following || sheetId) return;
      if (chatId && loaded) load(true);
      if (drawerOpen) loadChats();
    })();
  }
  if (pinned()) openDrawer();
  window.SanadChat = { show: show, mic: mic, md: md, ai: ai, tabbed: tabbed };      /* md: for tests */
  showTitle();
  syncSelection();
  tabbed(!!(P.tab && P.tab() === "jarvis"));
  if (P.tab && P.tab() === "jarvis") show();   /* the page opened on this tab: pocket.js chose it before this script was loaded */
  ai(P.aiCount ? P.aiCount() : 0);
})();
