"use strict";
/* Sanad Remote (2026-12-04): this PC's screen on the phone (Sanad Pocket -> Remote) or a laptop's browser, and the
   mouse + keyboard back. hub/pc/remote_view.py + routes_remote.py; /ws/remote sends JPEG frames (binary) + the pointer.
   Touch mode: tap = click, hold = right-click, hold then move = drag, swipe = scroll (pans when zoomed), pinch = zoom,
   two-finger drag = scroll, two-finger tap = right-click. Trackpad mode (the default since 2026-12-04, user: "use the
   mouse with trackpad all the time"; switched in the ⋮ menu → Mouse): one finger moves the pointer like a laptop's
   trackpad. A laptop: its own mouse, wheel and keyboard go straight to the PC.
   The toolbar can be dragged by its grip and made small (a bubble: drag it anywhere, tap it for the toolbar); where
   it sits and whether it's small are remembered on the device (localStorage remote.dock / remote.small).
   Plain ES2017 like the rest of Sanad's phone pages (no ?. / ??). Never alert/confirm/prompt. */
(function () {
  var $ = function (id) { return document.getElementById(id); };
  var view = $("view"), stage = $("stage"), cv = $("screen"), ctx = cv.getContext("2d"), ptrEl = $("ptr"), kb = $("kb");
  var ws = null, retry = 0, retryTimer = 0, handshakeTimer = 0, wantOpen = false, byeText = "";
  var probe = null, signingIn = false, gateNeedsCheck = true, fpsTimer = 0;
  var offText = "Remote control is off on the PC. Turn it on in Admin → PC → Remote, or ask Jarvis.";
  var frameW = 0, frameH = 0, frames = 0, lastFrames = 0, lastPacket = 0, probeSent = 0;
  var D = { x: 0, y: 0, w: 0, h: 0 };              // where the picture sits in the stage, CSS px
  var serverPtr = null, padPtr = null;              // the PC's pointer, as fractions of the picture
  var monitors = [], mon = 0;
  var mode = load("remote.mode") === "touch" ? "touch" : "pad";   // new key: everyone starts on the trackpad
  var quality = load("sr-quality") || "auto";
  var POCKET = navigator.userAgent.indexOf("SanadPocket") >= 0;

  function load(k) { try { return localStorage.getItem(k); } catch (e) { return null; } }
  function save(k, v) { try { localStorage.setItem(k, v); } catch (e) { /* private window: fine */ } }
  var toastTimer = 0;
  function toast(text) {
    var t = $("toast");
    t.textContent = text;
    t.classList.add("show");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { t.classList.remove("show"); }, 3200);
  }
  function setSt(kind, text) {
    $("st").className = "st" + (kind ? " " + kind : "");
    $("st-text").textContent = text;
    view.classList.toggle("live", kind === "ok");
    $("bubble").classList.remove("ok", "bad");
    if (kind) $("bubble").classList.add(kind);
  }
  function send(o) { if (ws && ws.readyState === 1) ws.send(JSON.stringify(o)); }

  function api(method, url, body, signal) {
    return fetch(url, {
      method: method, cache: "no-store", credentials: "same-origin",
      signal: signal,
      headers: body ? { "Content-Type": "application/json" } : {},
      body: body ? JSON.stringify(body) : undefined
    }).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (j) {
        return r.ok ? j : { ok: false, status: r.status, text: j.text || "The PC answered " + r.status + "." };
      });
    });
  }

  // ---------------------------------------------------------------- sign in
  var signedOutText = "Your sign-in was refused or has expired. Sign in again with the remote password.";
  function showGate(text, signedOut) {
    stop();
    gateNeedsCheck = false;
    view.hidden = true;
    $("gate").hidden = false;
    $("gate-text").textContent = text || signedOutText;
    $("login").hidden = $("gate-help").hidden = !signedOut;
    $("gate-retry").hidden = signedOut;
    $("gate-err").textContent = "";
    if (signedOut && !document.hidden) $("pw").focus();
  }
  /* opened on the PC itself (user, 2026-12-04: "I can open remote in the same PC and get a loop"): the hub won't
     stream a PC's screen into itself; say why and where Remote is meant to be used */
  var samePcText = "This is the PC itself, so its screen would show inside itself, again and again. Use Sanad Remote " +
    "from another device: Sanad on your phone → Remote, or this page in a laptop's browser.";
  function showSamePc() {
    showGate(samePcText, false);
    $("gate-retry").hidden = true;
  }
  function showView() {
    $("gate").hidden = true;
    view.hidden = false;
    stage.focus();
    applyMode();
    placeDock();
  }
  function begin() {
    if (probe || signingIn || document.hidden) return;
    $("gate-retry").disabled = true;
    $("gate-text").textContent = "Connecting to the PC…";
    checkSession(function (me) {
      gateNeedsCheck = false;
      if (!canStream(me)) return;
      showView();
      wantOpen = true;
      connect();
    }, function () {
      showGate("PC not reachable. Check your connection and that Sanad is running on the PC.", false);
      gateNeedsCheck = true;
      scheduleRetry(begin, $("gate-countdown"));
    });
  }
  $("gate-retry").onclick = begin;
  $("login").addEventListener("submit", function (e) {
    e.preventDefault();
    var pw = $("pw").value;
    if (!pw || signingIn) return;
    signingIn = true;
    $("login-go").disabled = true;
    $("gate-err").textContent = "Signing in…";
    auth("/api/remote/login", { password: pw }).then(function (j) {
      if (!j.ok) { $("gate-err").textContent = j.text || "Couldn't sign in."; return; }
      $("pw").value = "";
      showView();
      wantOpen = true;
      connect();
    }).catch(function () { $("gate-err").textContent = "Can't reach the PC. Try signing in again when it reconnects."; })
      .then(function () { signingIn = false; $("login-go").disabled = false; });
  });

  function auth(url, body) {
    var ctl = window.AbortController ? new AbortController() : null;
    var timeout = ctl && setTimeout(function () { ctl.abort(); }, 8000);
    return api("POST", url, body, ctl ? ctl.signal : undefined)
      .then(function (result) { clearTimeout(timeout); return result; },
        function (error) { clearTimeout(timeout); throw error; });
  }

  function leave() {
    stop();
    if (POCKET) location.href = "/pocket";
    else if (history.length > 1) history.back();
    else location.href = "/admin";
  }
  $("gate-back").onclick = leave;        // the toolbar has no back button: the phone's own Back leaves (user, 2026-12-05)

  // ---------------------------------------------------------------- the connection
  function clearRetry() {
    clearTimeout(retryTimer);
    $("gate-countdown").hidden = $("msg-countdown").hidden = true;
  }
  function scheduleRetry(run, label) {
    clearRetry();
    if (document.hidden) return;
    label.hidden = false;
    label.textContent = "Retrying automatically…";
    retryTimer = setTimeout(run, Math.min(8000, 2000 * Math.pow(1.6, retry++)));
  }
  function cancelProbe() {
    if (!probe) return;
    var pending = probe;
    probe = null;
    clearTimeout(pending.timer);
    if (pending.ctl) pending.ctl.abort();
    $("gate-retry").disabled = false;
  }
  function checkSession(done, failed) {
    clearRetry();
    var ctl = window.AbortController ? new AbortController() : null;
    var pending = probe = { ctl: ctl };
    function finish(callback) {
      if (probe !== pending) return;
      cancelProbe();
      if (!document.hidden) callback();
    }
    pending.timer = setTimeout(function () { finish(failed); }, 8000);
    api("GET", "/api/remote/me", undefined, ctl ? ctl.signal : undefined).then(function (me) {
      if (me.status === 401) return finish(function () { showGate("", true); });
      if (!me.ok) return finish(failed);
      finish(function () { done(me); });
    }, function () { finish(failed); });
  }
  function canStream(me) {
    if (!me.enabled) showGate(offText, false);
    else if (me.same_pc) showSamePc();
    else if (!me.signed_in) showGate(me.locked_for ? "Too many wrong passwords. Try again in a few minutes." :
      me.password_set ? "" : "No remote password yet. Set one at the PC: Admin → PC → Remote.", true);
    else return true;
    return false;
  }
  function reconnect() {
    if (!wantOpen || document.hidden || probe || ws) return;
    checkSession(function (me) { if (canStream(me)) connect(); }, connectionLost);
  }
  function connectionLost() {
    if (!wantOpen || document.hidden) return;
    setSt("bad", "Connection lost");
    $("msg").hidden = false;
    $("msg-text").textContent = navigator.onLine === false ? "This device is offline. Remote will reconnect when the network returns." :
      "Connection lost. Check your network and that Sanad is running on the PC.";
    $("msg-go").hidden = false;
    scheduleRetry(reconnect, $("msg-countdown"));
  }
  function connect() {
    clearRetry();
    clearTimeout(handshakeTimer);
    if (ws) { try { ws.onclose = null; ws.close(); } catch (e) { /* already closed */ } ws = null; }
    if (!wantOpen || document.hidden) return;
    setSt("", "Connecting…");
    $("msg").hidden = false;
    $("msg-text").textContent = "Connecting to the PC…";
    $("msg-go").hidden = true;
    byeText = "";
    probeSent = 0;
    var s;
    try { s = new WebSocket((location.protocol === "https:" ? "wss://" : "ws://") + location.host + "/ws/remote"); }
    catch (e) { connectionLost(); return; }
    s.binaryType = "arraybuffer";
    s.onmessage = function (e) {
      if (ws !== s || document.hidden) return;
      lastPacket = Date.now();
      probeSent = 0;
      onMessage(e);
    };
    s.onclose = function (e) {
      if (ws !== s) return;
      clearTimeout(handshakeTimer);
      clearInterval(fpsTimer);
      ws = null;
      releaseKeys();
      if (e.code === 4001 || (e.code === 4002 && /signed out|password changed/i.test(byeText || e.reason))) return showGate("", true);
      if (e.code === 4003 || (e.code === 4002 && /remote control was turned off/i.test(byeText || e.reason))) return showGate(offText, false);
      if (e.code === 4010) return showSamePc();
      if (e.code === 4009) { connectionLost(); $("msg-text").textContent = "Too many devices are connected. Retrying when a slot is free."; return; }
      if (e.code === 4002) return showMsg(byeText || "The PC ended the session.");
      connectionLost();
    };
    ws = s;
    handshakeTimer = setTimeout(function () { if (ws === s) { pause(); connectionLost(); } }, 10000);
  }
  function pause() {
    cancelProbe();
    clearRetry();
    clearTimeout(handshakeTimer);
    clearInterval(fpsTimer);
    releaseKeys();
    if (ws) { send({ t: "bye" }); try { ws.close(); } catch (e) { /* gone */ } ws = null; }
  }
  function stop() { wantOpen = false; pause(); }
  function showMsg(text) {
    wantOpen = false;
    setSt("bad", "Not connected");
    $("msg-text").textContent = text;
    $("msg").hidden = false;
    $("msg-go").hidden = false;
  }
  $("msg-go").onclick = function () { wantOpen = true; reconnect(); };

  function sendCfg() {
    send({ t: "cfg", mon: mon, preset: quality, view_w: Math.round(stage.clientWidth * (window.devicePixelRatio || 1)),
      css_w: Math.round(stage.clientWidth) });
  }

  function onMessage(e) {
    if (typeof e.data !== "string") {
      if (new Uint8Array(e.data, 0, 1)[0] === 0x41) return playSound(e.data);      // "A": PC sound, else a JPEG
      return draw(new Blob([e.data], { type: "image/jpeg" }));
    }
    var m;
    try { m = JSON.parse(e.data); } catch (err) { return; }
    if (m.t === "hello" || m.t === "mon") {
      monitors = m.monitors || [];
      mon = m.mon || 0;
      $("b-mon").hidden = monitors.length < 2;
      if (m.t === "hello") {
        if (soundWanted) send({ t: "sound", on: true });
        clearTimeout(handshakeTimer);
        retry = 0;
        $("msg").hidden = false;
        $("msg-text").textContent = "Waiting for the PC’s screen…";
        $("msg-go").hidden = true;
        clearInterval(fpsTimer);
        fpsTimer = setInterval(checkStream, 1000);
        if (document.activeElement === document.body) stage.focus();
        sendCfg();
      }
    } else if (m.t === "c") {
      serverPtr = m.p;
      if (mode !== "pad" || !padPtr) placePtr();
    } else if (m.t === "msg") {
      setSt("bad", "Can't see the screen");
      $("msg").hidden = false;
      $("msg-text").textContent = m.text;
      $("msg-go").hidden = true;
    } else if (m.t === "bye") {
      byeText = m.text;
    } else if (m.t === "sound") {
      soundRate = m.rate || soundRate;
      showSound(!!m.on);
      if (!m.on && m.text) { soundWanted = false; save("remote.sound", ""); toast(m.text); }
    }
  }

  /* PC sound (off unless the user turns it on; remembered on this device): mono int16 packets of 20 ms, "A" first.
     Played back to back about 120 ms behind; when the queue grows past half a second (a stall), packets are dropped
     so the sound never lags behind the picture. */
  var soundWanted = load("remote.sound") === "1", soundRate = 24000, ac = null, playAt = 0;
  function audioCtx() {
    if (!ac) { try { ac = new (window.AudioContext || window.webkitAudioContext)(); } catch (e) { ac = null; } }
    if (ac && ac.state === "suspended") ac.resume();
    return ac;
  }
  function showSound(on) {
    $("b-sound").classList.toggle("on", on);
    $("b-sound").setAttribute("aria-pressed", on ? "true" : "false");
    $("b-sound").setAttribute("aria-label", on ? "PC sound on" : "PC sound off");
    $("i-wave").hidden = !on;
    $("i-mute").hidden = on;
  }
  function playSound(buf) {
    var c = ac;
    if (!c || !soundWanted) return;
    var pcm = new Int16Array(buf.slice(1)), n = pcm.length;
    if (!n) return;
    var now = c.currentTime;
    if (playAt < now) playAt = now + 0.12;
    if (playAt - now > 0.5) return;
    var b = c.createBuffer(1, n, soundRate), ch = b.getChannelData(0);
    for (var i = 0; i < n; i++) ch[i] = pcm[i] / 32768;
    var src = c.createBufferSource();
    src.buffer = b;
    src.connect(c.destination);
    src.start(playAt);
    playAt += n / soundRate;
  }
  $("b-sound").onclick = function () {
    soundWanted = !soundWanted;
    save("remote.sound", soundWanted ? "1" : "");
    if (soundWanted) audioCtx();
    playAt = 0;
    showSound(soundWanted);
    send({ t: "sound", on: soundWanted });
  };
  // a remembered "on" needs one touch before the browser lets a page make sound
  ["pointerdown", "touchstart", "keydown"].forEach(function (ev) {
    document.addEventListener(ev, function () { if (soundWanted) audioCtx(); }, { passive: true });
  });
  showSound(false);

  function draw(blob) {
    var source = ws;
    createImageBitmap(blob).then(function (bmp) {
      if (ws !== source) { if (bmp.close) bmp.close(); return; }
      var first = !frameW;
      var aspectChanged = frameW && Math.abs(bmp.width / bmp.height - frameW / frameH) > 0.01;
      if (bmp.width !== frameW || bmp.height !== frameH) {
        frameW = bmp.width; frameH = bmp.height;
        cv.width = frameW; cv.height = frameH;
      }
      ctx.drawImage(bmp, 0, 0);
      if (bmp.close) bmp.close();
      if (first || aspectChanged) fit();
      frames++;
      if (!$("msg").hidden) { $("msg").hidden = true; setSt("ok", "Live"); }
      send({ t: "ack" });
    }).catch(function () { if (ws === source) send({ t: "ack" }); });
  }

  function checkStream() {
    if (document.hidden || !ws || ws.readyState !== 1) return;
    var now = Date.now();
    // A still desktop sends no frames. The existing config reply can distinguish it from a silent dead socket.
    if (probeSent && now - probeSent >= 7000) { pause(); connectionLost(); return; }
    if (!probeSent && now - lastPacket >= 15000) { probeSent = now; send({ t: "cfg" }); }
    if (!$("msg").hidden) return;
    var n = frames - lastFrames;
    lastFrames = frames;
    setSt("ok", n ? "Live · " + n + " fps" : "Live");
  }

  // ---------------------------------------------------------------- where the picture sits (fit, zoom, pan)
  function fitScale() { return frameW ? Math.min(stage.clientWidth / frameW, stage.clientHeight / frameH) : 1; }
  function zoomed() { return frameW && D.w > frameW * fitScale() * 1.02; }
  function fit() {
    if (!frameW) return;
    var s = fitScale();
    D.w = frameW * s; D.h = frameH * s;
    D.x = (stage.clientWidth - D.w) / 2; D.y = (stage.clientHeight - D.h) / 2;
    apply();
  }
  function apply() {
    var sw = stage.clientWidth, sh = stage.clientHeight;
    D.x = D.w <= sw ? (sw - D.w) / 2 : Math.min(0, Math.max(sw - D.w, D.x));
    D.y = D.h <= sh ? (sh - D.h) / 2 : Math.min(0, Math.max(sh - D.h, D.y));
    cv.style.left = D.x + "px"; cv.style.top = D.y + "px";
    cv.style.width = D.w + "px"; cv.style.height = D.h + "px";
    placePtr();
  }
  function zoomAt(cx, cy, factor) {
    if (!frameW) return;
    var minW = frameW * fitScale(), nw = Math.max(minW, Math.min(minW * 6, D.w * factor)), f = nw / D.w;
    D.x = cx - (cx - D.x) * f; D.y = cy - (cy - D.y) * f;
    D.w = nw; D.h = D.h * f;
    apply();
  }
  var resizeTimer = 0;
  window.addEventListener("resize", function () {
    if (!frameW) return;
    if (zoomed()) {
      var f = Math.max(frameW * fitScale() / D.w, 1);
      D.w *= f; D.h *= f;
      apply();
    } else fit();
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(sendCfg, 400);
  });
  window.addEventListener("resize", function () {
    if (!view.hidden) placeDock();
  });
  $("b-fit").onclick = function () { fit(); hideMore(); };

  function stageXY(cx, cy) { var r = stage.getBoundingClientRect(); return { x: cx - r.left, y: cy - r.top }; }
  function norm(cx, cy) {
    var s = stageXY(cx, cy);
    return { x: clamp01((s.x - D.x) / D.w), y: clamp01((s.y - D.y) / D.h) };
  }
  function clamp01(v) { return v < 0 ? 0 : v > 1 ? 1 : v; }
  function placePtr() {
    var p = mode === "pad" && padPtr ? padPtr : serverPtr;
    if (!p || !D.w) { ptrEl.hidden = true; return; }
    ptrEl.hidden = false;
    ptrEl.style.left = (D.x + p[0] * D.w) + "px";
    ptrEl.style.top = (D.y + p[1] * D.h) + "px";
  }
  function ring(cx, cy) {
    var r = $("ring"), s = stageXY(cx, cy);
    r.hidden = true;
    r.style.left = s.x + "px"; r.style.top = s.y + "px";
    void r.offsetWidth;
    r.hidden = false;
    setTimeout(function () { r.hidden = true; }, 450);
  }

  // ---------------------------------------------------------------- input to the PC
  var moveQ = null, moveRaf = false, wheelAcc = 0, wheelAt = null, wheelRaf = false;
  function queueMove(p) {
    moveQ = p;
    if (moveRaf) return;
    moveRaf = true;
    requestAnimationFrame(function () { moveRaf = false; flushMove(); });
  }
  function flushMove() { if (moveQ) { send({ t: "m", x: moveQ.x, y: moveQ.y }); moveQ = null; } }
  function button(kind, b, p) {
    flushMove();
    var o = { t: kind, b: b };
    if (p) { o.x = p.x; o.y = p.y; }
    send(o);
  }
  function click(b, p, times) {
    for (var i = 0; i < (times || 1); i++) { button("d", b, p); button("u", b, p); }
  }
  function queueWheel(units, p) {
    wheelAcc += units;
    wheelAt = p;
    if (wheelRaf) return;
    wheelRaf = true;
    requestAnimationFrame(function () {
      wheelRaf = false;
      var n = Math.round(wheelAcc);
      if (!n) return;
      wheelAcc -= n;
      var o = { t: "w", dy: n };
      if (wheelAt) { o.x = wheelAt.x; o.y = wheelAt.y; }
      send(o);
    });
  }

  // a laptop's mouse
  var BTN = ["left", "middle", "right"], mouseHeld = {};
  stage.addEventListener("mousemove", function (e) {
    if (e.sourceCapabilities && e.sourceCapabilities.firesTouchEvents) return;
    view.classList.add("mouse");
    queueMove(norm(e.clientX, e.clientY));
  });
  stage.addEventListener("mousedown", function (e) {
    if (e.sourceCapabilities && e.sourceCapabilities.firesTouchEvents) return;
    e.preventDefault();
    stage.focus();
    hideMore();
    var b = BTN[e.button] || "left";
    mouseHeld[b] = true;
    button("d", b, norm(e.clientX, e.clientY));
  });
  window.addEventListener("mouseup", function (e) {
    var b = BTN[e.button] || "left";
    if (!mouseHeld[b]) return;
    mouseHeld[b] = false;
    button("u", b, norm(e.clientX, e.clientY));
  });
  stage.addEventListener("contextmenu", function (e) { e.preventDefault(); });
  stage.addEventListener("wheel", function (e) {
    e.preventDefault();
    var k = e.deltaMode === 1 ? 40 : e.deltaMode === 2 ? 800 : 1;
    queueWheel(-e.deltaY * k * 1.2, norm(e.clientX, e.clientY));
  }, { passive: false });

  // keys: a laptop's keyboard (the stage has focus), the phone's keyboard (the hidden #kb input) and the key bar
  var keysHeld = {}, latched = [];
  function keyDown(vk) { keysHeld[vk] = true; send({ t: "k", vk: vk }); }
  function keyUp(vk) { if (keysHeld[vk]) { delete keysHeld[vk]; send({ t: "k", vk: vk, up: true }); } }
  function releaseKeys() {
    Object.keys(keysHeld).forEach(function (vk) { keyUp(+vk); });
    Object.keys(mouseHeld).forEach(function (b) { if (mouseHeld[b]) { mouseHeld[b] = false; button("u", b); } });
  }
  function combo(vks) {
    vks = vks.filter(function (v, i) { return vks.indexOf(v) === i; });
    vks.forEach(keyDown);
    vks.slice().reverse().forEach(keyUp);
  }
  function press(vk) {
    combo(latched.concat([vk]));
    clearLatch();
  }
  function clearLatch() {
    latched = [];
    Array.prototype.forEach.call(document.querySelectorAll(".krow .mod"), function (b) { b.classList.remove("on"); });
  }
  function typeText(s) {
    if (latched.length && s.length === 1 && /[a-z0-9]/i.test(s)) return press(s.toUpperCase().charCodeAt(0));
    clearLatch();
    send({ t: "t", s: s });
  }
  window.addEventListener("blur", releaseKeys);

  var SPECIAL = { 8: 1, 9: 1, 13: 1, 27: 1, 33: 1, 34: 1, 35: 1, 36: 1, 37: 1, 38: 1, 39: 1, 40: 1, 45: 1, 46: 1 };
  document.addEventListener("keydown", function (e) {
    if (view.hidden || !ws) return;
    var t = e.target;
    if (t && (t.tagName === "SELECT" || (t.tagName === "INPUT" && t !== kb) || t.tagName === "BUTTON" && (e.keyCode === 13 || e.keyCode === 32))) return;
    if (e.isComposing || e.keyCode === 229) return;              // the phone keyboard: its input event types it
    if (t === kb) {
      if (SPECIAL[e.keyCode] && !e.ctrlKey && !e.altKey && !e.metaKey) {
        e.preventDefault();
        press(e.keyCode);
      } else if (e.ctrlKey || e.altKey || e.metaKey) {          // a keyboard on the phone / laptop: a shortcut
        e.preventDefault();
        keyDown(e.keyCode);
      }
      return;
    }
    e.preventDefault();
    if (!keysHeld[e.keyCode] || e.repeat) keyDown(e.keyCode);
  });
  document.addEventListener("keyup", function (e) {
    if (view.hidden) return;
    if (keysHeld[e.keyCode]) { e.preventDefault(); keyUp(e.keyCode); }
  });

  // the phone's keyboard: compare the hidden input with what it held before (works with Gboard's suggestions)
  var SENT = "  ", lastKb = SENT, composing = false;
  function resetKb() {
    if (composing) return;
    kb.value = SENT;
    lastKb = SENT;
    try { kb.setSelectionRange(SENT.length, SENT.length); } catch (e) { /* not focused */ }
  }
  kb.addEventListener("compositionstart", function () { composing = true; });
  kb.addEventListener("compositionend", function () { composing = false; setTimeout(resetKb, 0); });
  kb.addEventListener("input", function () {
    var v = kb.value, i = 0, n = Math.min(v.length, lastKb.length);
    while (i < n && v.charCodeAt(i) === lastKb.charCodeAt(i)) i++;
    for (var k = 0; k < lastKb.length - i; k++) press(8);
    var add = v.slice(i);
    if (add) typeText(add);
    lastKb = v;
    if (!composing && (v.length > 40 || v.length < SENT.length)) resetKb();
  });
  kb.addEventListener("focus", function () { $("b-kb").classList.add("on"); resetKb(); });
  kb.addEventListener("blur", function () { $("b-kb").classList.remove("on"); });
  $("b-kb").addEventListener("mousedown", function (e) { e.preventDefault(); });    // keep the keyboard up
  $("b-kb").onclick = function () {
    if (document.activeElement === kb) kb.blur(); else { kb.focus(); resetKb(); }
  };

  // the key bar
  $("b-keys").onclick = function () {
    $("keys").hidden = !$("keys").hidden;
    $("b-keys").classList.toggle("on", !$("keys").hidden);
    placeDock();                                                // a toolbar at the bottom moves above the key bar
  };
  Array.prototype.forEach.call(document.querySelectorAll(".krow button"), function (b) {
    b.addEventListener("mousedown", function (e) { e.preventDefault(); });          // don't steal the keyboard's focus
    b.addEventListener("click", function () {
      var mod = b.getAttribute("data-mod"), vk = b.getAttribute("data-vk"), cb = b.getAttribute("data-combo");
      if (mod) {
        var m = +mod, i = latched.indexOf(m);
        if (i >= 0) latched.splice(i, 1); else latched.push(m);
        b.classList.toggle("on", i < 0);
      } else if (vk) press(+vk);
      else if (cb) { combo(latched.concat(cb.split(",").map(Number))); clearLatch(); }
    });
  });

  // ---------------------------------------------------------------- touch
  var T = null, lastTap = null;
  function dist(a, b) { return Math.sqrt(Math.pow(a.clientX - b.clientX, 2) + Math.pow(a.clientY - b.clientY, 2)); }
  function padPoint() {
    if (!padPtr) padPtr = serverPtr ? serverPtr.slice() : [0.5, 0.5];
    return { x: padPtr[0], y: padPtr[1] };
  }
  function movePad(dx, dy) {
    var p = padPoint(), sp = Math.sqrt(dx * dx + dy * dy), acc = sp > 14 ? 2.4 : sp > 6 ? 1.6 : 1.1;
    padPtr = [clamp01(p.x + dx * acc / D.w), clamp01(p.y + dy * acc / D.h)];
    queueMove({ x: padPtr[0], y: padPtr[1] });
    if (zoomed()) {                                             // keep the pointer on screen
      var px = D.x + padPtr[0] * D.w, py = D.y + padPtr[1] * D.h, m = 40;
      if (px < m) D.x += m - px; else if (px > stage.clientWidth - m) D.x -= px - (stage.clientWidth - m);
      if (py < m) D.y += m - py; else if (py > stage.clientHeight - m) D.y -= py - (stage.clientHeight - m);
      apply();
    } else placePtr();
  }
  function pointAt(cx, cy) { return mode === "pad" ? padPoint() : norm(cx, cy); }

  stage.addEventListener("touchstart", function (e) {
    e.preventDefault();
    hideMore();
    var ts = e.touches;
    if (ts.length === 1 && !T) {
      var t = ts[0];
      T = { n: 1, x0: t.clientX, y0: t.clientY, x: t.clientX, y: t.clientY, t0: Date.now(), moved: false, hold: false, drag: false };
      T.timer = setTimeout(function () {
        if (T && T.n === 1 && !T.moved) { T.hold = true; ring(T.x, T.y); }
      }, 450);
    } else if (ts.length >= 2 && T && T.n === 1 && !T.drag) {
      clearTimeout(T.timer);
      var a = ts[0], b = ts[1];
      T = { n: 2, t0: T.t0, d0: dist(a, b), d: dist(a, b), mx: (a.clientX + b.clientX) / 2, my: (a.clientY + b.clientY) / 2,
            moved: false, pinch: false };
    }
  }, { passive: false });

  stage.addEventListener("touchmove", function (e) {
    e.preventDefault();
    if (!T) return;
    var ts = e.touches;
    if (T.n === 1 && ts.length === 1) {
      var t = ts[0], dx = t.clientX - T.x, dy = t.clientY - T.y;
      if (!T.moved) {
        if (Math.abs(t.clientX - T.x0) + Math.abs(t.clientY - T.y0) < 10) return;
        T.moved = true;
        clearTimeout(T.timer);
        if (T.hold) {                                           // hold, then move = drag with the left button
          T.drag = true;
          var start = pointAt(T.x0, T.y0);
          if (mode !== "pad") send({ t: "m", x: start.x, y: start.y });
          button("d", "left", start);
          mouseHeld.left = true;
        }
      }
      T.x = t.clientX; T.y = t.clientY;
      if (mode === "pad") movePad(dx, dy);
      else if (T.drag) queueMove(norm(T.x, T.y));
      else if (zoomed()) { D.x += dx; D.y += dy; apply(); }
      else queueWheel(dy * 2.5, norm(T.x0, T.y0));             // scroll where the swipe began: the pointer stays put
    } else if (T.n === 2 && ts.length >= 2) {
      var a = ts[0], b = ts[1], d = dist(a, b), mx = (a.clientX + b.clientX) / 2, my = (a.clientY + b.clientY) / 2;
      if (!T.moved && Math.abs(d - T.d0) + Math.abs(my - T.my) + Math.abs(mx - T.mx) < 8) return;
      T.moved = true;
      if (!T.pinch && Math.abs(d - T.d0) > 28) T.pinch = true;
      if (T.pinch) {
        var s = stageXY(mx, my);
        zoomAt(s.x, s.y, d / T.d);
        D.x += mx - T.mx; D.y += my - T.my;
        apply();
      } else {
        if (!T.at) T.at = norm(mx, my);
        queueWheel((my - T.my) * 2.5, mode === "pad" ? null : T.at);
      }
      T.d = d; T.mx = mx; T.my = my;
    }
  }, { passive: false });

  function touchEnd(e) {
    e.preventDefault();
    if (!T || e.touches.length > 0) return;
    clearTimeout(T.timer);
    var g = T;
    T = null;
    if (g.n === 1) {
      if (g.drag) { mouseHeld.left = false; button("u", "left", mode === "pad" ? padPoint() : norm(g.x, g.y)); return; }
      if (g.moved) return;
      if (g.hold) { click("right", pointAt(g.x0, g.y0)); return; }
      var p = pointAt(g.x0, g.y0), now = Date.now();
      if (mode !== "pad" && lastTap && now - lastTap.t < 400 && Math.abs(g.x0 - lastTap.cx) + Math.abs(g.y0 - lastTap.cy) < 30) {
        p = lastTap.p;                                          // a double tap lands on the same pixel: Windows sees a double-click
      }
      if (mode !== "pad") ring(g.x0, g.y0);
      click("left", p);
      lastTap = { t: now, cx: g.x0, cy: g.y0, p: p };
    } else if (g.n === 2 && !g.moved && Date.now() - g.t0 < 400) {
      click("right", mode === "pad" ? padPoint() : norm(g.mx, g.my));
    }
  }
  stage.addEventListener("touchend", touchEnd, { passive: false });
  stage.addEventListener("touchcancel", function () {
    if (T && T.drag) { mouseHeld.left = false; button("u", "left"); }
    if (T) clearTimeout(T.timer);
    T = null;
  });

  // ---------------------------------------------------------------- the toolbar
  function applyMode() {
    Array.prototype.forEach.call(document.querySelectorAll(".seg-b button"), function (b) {
      var on = b.getAttribute("data-mode") === mode;
      b.classList.toggle("on", on);
      b.setAttribute("aria-checked", on ? "true" : "false");
    });
    $("help").textContent = mode === "pad"
      ? "Trackpad: move a finger to move the pointer · tap = click · two-finger tap = right-click · hold then move = drag · two fingers = scroll · pinch = zoom."
      : "Tap to click: tap = click · hold = right-click · hold then move = drag · swipe = scroll (moves the picture when zoomed) · pinch = zoom · two-finger tap = right-click.";
    if (mode === "pad") padPtr = null;
    placePtr();
  }
  Array.prototype.forEach.call(document.querySelectorAll(".seg-b button"), function (b) {
    b.onclick = function () {
      var m = b.getAttribute("data-mode");
      if (m === mode) return;
      mode = m;
      save("remote.mode", mode);
      applyMode();
      toast(mode === "pad" ? "Trackpad: drag a finger to move the pointer, tap to click." : "Tap to click: tap where you want to click.");
    };
  });

  /* where the toolbar sits: its centre as fractions of the screen (null = top centre), and whether it's small (the
     bubble). Both stay inside the screen and above the key bar; the ⋮ menu opens next to the toolbar. */
  var dock = null, small = load("remote.small") === "1";
  try {
    dock = JSON.parse(load("remote.dock") || "null");
    if (!dock || typeof dock.x !== "number" || typeof dock.y !== "number") dock = null;
  } catch (e) { dock = null; }
  function dockEl() { return small ? $("bubble") : $("bar"); }
  /* a wide screen (a phone held sideways): the toolbar dragged to the left or right edge stands up (vertical) against
     that edge (user, 2026-12-05: "put it in the left when the screen is horizontal") */
  function wide() { return window.innerWidth > window.innerHeight; }
  function standing() { return !!dock && wide() && (dock.x < 0.2 || dock.x > 0.8); }
  function placeDock() {
    var el = dockEl(), vert = !small && standing();
    $("bar").hidden = small;
    $("bubble").hidden = !small;
    $("bar").classList.toggle("vert", vert);
    $("b-dock").hidden = !dock;
    $("b-side").hidden = !wide() || (vert && dock.x < 0.5);
    if (!dock) {
      el.classList.remove("placed");
      el.style.left = el.style.top = "";
    } else {
      var vw = window.innerWidth, vh = window.innerHeight, w = el.offsetWidth, h = el.offsetHeight;
      var bottom = vh - 8 - ($("keys").hidden ? 0 : $("keys").offsetHeight);
      el.classList.add("placed");
      el.style.left = (vert ? (dock.x < 0.5 ? 8 : vw - w - 8) : Math.max(8, Math.min(vw - w - 8, dock.x * vw - w / 2))) + "px";
      el.style.top = Math.max(8, Math.min(bottom - h, dock.y * vh - h / 2)) + "px";
    }
    placeMore();
  }
  function placeMore() {
    var m = $("more");
    if (m.hidden) return;
    var r = $("bar").getBoundingClientRect(), vw = window.innerWidth, vh = window.innerHeight;
    m.classList.add("placed");
    if ($("bar").classList.contains("vert")) {                  // a standing toolbar: the menu opens beside it
      m.style.left = (r.left < vw / 2 ? r.right + 8 : r.left - m.offsetWidth - 8) + "px";
      m.style.bottom = "auto";
      m.style.maxHeight = (vh - 16) + "px";
      m.style.top = Math.max(8, Math.min(vh - m.offsetHeight - 8, r.top + r.height / 2 - m.offsetHeight / 2)) + "px";
      return;
    }
    m.style.left = Math.max(8, Math.min(vw - m.offsetWidth - 8, r.right - m.offsetWidth)) + "px";
    if (r.top + r.height / 2 < vh / 2) {                        // the toolbar is high up: the menu opens below it
      m.style.top = (r.bottom + 8) + "px";
      m.style.bottom = "auto";
      m.style.maxHeight = Math.max(160, vh - r.bottom - 16) + "px";
    } else {                                                    // low down: above it
      m.style.top = "auto";
      m.style.bottom = (vh - r.top + 8) + "px";
      m.style.maxHeight = Math.max(160, r.top - 16) + "px";
    }
  }
  // drag the toolbar by its grip, or the bubble itself (pointer events: a finger or a mouse)
  function draggable(handle) {
    var g = null, lastDrag = 0;
    handle.addEventListener("pointerdown", function (e) {
      if (e.button) return;
      var r = dockEl().getBoundingClientRect();
      g = { id: e.pointerId, x0: e.clientX, y0: e.clientY, cx: r.left + r.width / 2, cy: r.top + r.height / 2, moved: false };
      try { handle.setPointerCapture(e.pointerId); } catch (err) { /* old browser: moves still arrive while on it */ }
    });
    handle.addEventListener("pointermove", function (e) {
      if (!g || e.pointerId !== g.id) return;
      var dx = e.clientX - g.x0, dy = e.clientY - g.y0;
      if (!g.moved) {
        if (Math.abs(dx) + Math.abs(dy) < 8) return;
        g.moved = true;
        hideMore();
        dockEl().classList.add("dragging");
      }
      dock = { x: (g.cx + dx) / window.innerWidth, y: (g.cy + dy) / window.innerHeight };
      placeDock();
    });
    function end(e) {
      if (!g || e.pointerId !== g.id) return;
      var moved = g.moved;
      g = null;
      if (!moved) return;
      lastDrag = Date.now();
      var el = dockEl(), r = el.getBoundingClientRect();
      el.classList.remove("dragging");
      dock = { x: (r.left + r.width / 2) / window.innerWidth, y: (r.top + r.height / 2) / window.innerHeight };   // as placed
      save("remote.dock", JSON.stringify(dock));
      placeDock();
    }
    handle.addEventListener("pointerup", end);
    handle.addEventListener("pointercancel", end);
    return function () { return Date.now() - lastDrag < 400; };  // "that click was the end of a drag"
  }
  var gripDragged = draggable($("b-grip")), bubbleDragged = draggable($("bubble"));
  // tap the handle (no drag) = make the toolbar small; there's no separate shrink button (user, 2026-12-05)
  $("b-grip").onclick = function () { if (!gripDragged()) setSmall(true); };
  function setSmall(on) {
    hideMore();
    // the handle and the bubble swap in the same spot: small, the bubble sits where the handle was; big again, the
    // handle comes back where the bubble is (user, 2026-12-05: "the same button stays in the same location")
    var a = (on ? $("b-grip") : $("bubble")).getBoundingClientRect();
    small = on;
    save("remote.small", on ? "1" : "");
    placeDock();
    var b = (on ? $("bubble") : $("b-grip")).getBoundingClientRect(), r = dockEl().getBoundingClientRect();
    if (a.width && b.width) {
      dock = { x: (r.left + r.width / 2 + (a.left + a.width / 2) - (b.left + b.width / 2)) / window.innerWidth,
               y: (r.top + r.height / 2 + (a.top + a.height / 2) - (b.top + b.height / 2)) / window.innerHeight };
      save("remote.dock", JSON.stringify(dock));
      placeDock();
    }                                                // no "tap the bubble" message (user, 2026-12-05)
  }
  $("b-hide").onclick = function () { setSmall(true); };
  $("bubble").onclick = function () { if (!bubbleDragged()) setSmall(false); };
  $("b-side").onclick = function () {
    hideMore();
    dock = { x: 0, y: 0.5 };
    save("remote.dock", JSON.stringify(dock));
    placeDock();
  };
  $("b-dock").onclick = function () {
    hideMore();
    dock = null;
    save("remote.dock", "");
    placeDock();
  };

  function hideMore() { $("more").hidden = true; $("b-more").classList.remove("on"); }
  $("b-more").onclick = function () {
    $("more").hidden = !$("more").hidden;
    $("b-more").classList.toggle("on", !$("more").hidden);
    placeMore();
  };
  $("q").value = quality;
  $("q").onchange = function () { quality = $("q").value; save("sr-quality", quality); sendCfg(); };
  $("b-mon").onclick = function () {
    mon = monitors.length ? (mon + 1) % monitors.length : 0;
    frameW = 0;
    sendCfg();
    hideMore();
  };
  $("b-full").onclick = function () {
    hideMore();
    var el = document.documentElement;
    if (document.fullscreenElement) document.exitFullscreen();
    else if (el.requestFullscreen) el.requestFullscreen().catch(function () { toast("Full screen isn't allowed here."); });
  };
  $("b-out").onclick = function () {
    hideMore();
    stop();
    showMsg("Signing out…");
    $("msg-go").hidden = true;
    auth("/api/remote/logout", {}).then(function (result) {
      if (!result.ok) throw new Error(result.text);
      showGate("Signed out. This device needs the password again.", true);
    }).catch(function () { showMsg("Couldn’t sign out. Reconnect to the PC and try signing out again."); });
  };

  function resume() {
    if (view.hidden && gateNeedsCheck) begin();
    else reconnect();
  }
  document.addEventListener("visibilitychange", function () {
    if (document.hidden) pause(); else resume();
  });
  window.addEventListener("pagehide", pause);
  window.addEventListener("pageshow", function (e) { if (e.persisted) resume(); });
  window.addEventListener("online", resume);
  window.addEventListener("offline", function () { if (wantOpen) { pause(); connectionLost(); } });

  begin();
})();
