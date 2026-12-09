"""The desk panel (sanad/web/index.html + app.js + style.css + icons.js): link recovery, states, tap targets, icons.

Static checks on the source, plus one behaviour check that runs app.js in Node with a fake DOM, fake timers and a
fake hub (sockets that open, close, hang or die) when Node is installed. Nothing here touches the real phone or hub.
"""
import re
import shutil
import subprocess
from pathlib import Path

import pytest

WEB = Path(__file__).resolve().parent.parent.parent / "web"
JS = (WEB / "app.js").read_text(encoding="utf-8")
HTML = (WEB / "index.html").read_text(encoding="utf-8")
CSS = (WEB / "style.css").read_text(encoding="utf-8")
ICONS = (WEB / "icons.js").read_text(encoding="utf-8")


def _code(src):
    """JS without comments and string literals (what test_source.py checks the same way)."""
    return re.sub(r"/\*.*?\*/|//[^\n]*|\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'", "", src, flags=re.S)


# ---- Chrome 64 floor (the J6 runs 158, but the panel must still run on the A7's 64)
def test_panel_js_stays_es2017():
    for name, src in (("app.js", JS), ("icons.js", ICONS)):
        code = _code(src)
        assert not re.search(r"\?\.(?!\d)", code), f"{name}: optional chaining"
        assert "??" not in code, f"{name}: nullish coalescing"
        assert not re.search(r"^\s*(import|export)\s", code, re.M), f"{name}: modules"
        assert "AbortController" not in code, f"{name}: AbortController is Chrome 66+ (use timed())"
        assert "Object.fromEntries" not in code and ".flat(" not in code, f"{name}: newer than Chrome 64"
    assert "<script type=\"module\"" not in HTML


# ---- the link to the hub recovers by itself
def test_reconnect_uses_capped_backoff():
    assert "function backoff(n)" in JS and "Math.min(10000" in JS
    assert "function scheduleRetry" in JS and "backoff(retryN++)" in JS
    assert "setTimeout(connect, 2000)" not in JS, "fixed 2 s retry loop is back"
    # one pending attempt only, a hanging attempt times out, a dead open socket is dropped
    assert "if (ws) return;" in JS
    assert "openTimer = setTimeout" in JS and "linkDown(sock)" in JS
    assert "pollFails >= 2" in JS


def test_reconnect_on_wake_and_network():
    for hook in ('"visibilitychange", onVisible', '"pageshow"', '"online"', '"resume", onVisible'):
        assert hook in JS, hook
    assert "function retryNow" in JS


def test_reconnect_resyncs():
    body = JS[JS.index("function resync"):JS.index("function recoverMic")]
    assert "loadButtons()" in body and "refreshSounds()" in body
    assert "!camSeen) stopCam()" in body, "a webcam turned off while away must stop here"
    # the hub's reconnect snapshot (settings / pcaudio / webcam) brings the mic, PC sound and camera back
    assert 'm.mic === "pc"' in JS and "recoverMic()" in JS
    # media sockets wait for the hub link instead of retrying on their own every 2 s
    assert "micWanted && linkUp" in JS and "!linkUp) return;" in JS


def test_one_offline_banner_that_clears_itself():
    assert re.search(r'<div id="offline"[^>]*role="status"[^>]*hidden', HTML)
    assert 'id="offline-retry"' in HTML and "PC hub not reachable" in HTML
    assert "function renderOfflineBar" in JS and "bar.hidden = true" in JS
    assert ".offline[hidden] { display: none; }" in CSS


def test_bad_ui_message_is_ignored():
    assert "try { m = JSON.parse(data); } catch (e) { return; }" in JS
    assert "try { handleUi(m); }" in JS


# ---- every view has loading / empty / error / offline
@pytest.mark.parametrize("text", [
    "Loading buttons…", "Couldn't load the buttons · retrying…", "No buttons yet",   # button grid
    "Buttons will be back with the PC hub",
    "Loading AI sessions…", "AI session status unavailable", "No AI sessions right now",  # AI list
    "Waiting for the PC hub…",
    "Jarvis is offline until the PC hub is back", "Mic blocked",                    # voice bar
    "Webcam paused · reconnecting to the PC…", "Camera blocked",                      # webcam
    "No sounds yet",                                                                  # soundboard
    "answer can't reach Claude",                                                 # approvals offline
])
def test_state_messages_exist(text):
    assert text in JS or text in HTML, text


def test_taps_that_fail_say_so():
    """Every POST the panel makes either says NO_PC when the hub is gone or is a fire-and-forget on purpose."""
    starts = [m.start() for m in re.finditer(r"(?<![\w.])post\(", JS) if not JS[m.start() - 9:m.start()].endswith("function ")]
    assert len(starts) >= 8
    for i, at in enumerate(starts):
        end = min(starts[i + 1] if i + 1 < len(starts) else len(JS), at + 700)
        call = JS[at:end]
        assert ".catch(" in call or "noPc" in call or "function () {}" in call, call[:200]


# ---- easy to use: real buttons, names, 48 px targets
def _buttons(src):
    return re.findall(r"<button([^>]*)>(.*?)</button>", src, flags=re.S)


def test_icon_only_buttons_have_aria_labels():
    for attrs, inner in _buttons(HTML) + _buttons(JS):
        text = re.sub(r"<[^>]+>", "", inner).strip()
        assert re.search(r"[A-Za-z]", text) or "aria-label=" in attrs, attrs
    assert 'id="mic" class="jv off" type="button" aria-label=' in HTML


def test_no_clickable_divs_left():
    """The tap targets that used to be <div>/<span> (no keyboard, no name) are buttons now."""
    for ident in ("md-prev", "md-play", "md-next", "panel-close", "cam-stop", "ap-deny", "ap-always", "ap-allow",
                  "ln-skip", "ln-keep"):
        assert re.search(r'<button[^>]*id="%s"' % ident, HTML), ident
    assert '<div class="pbtn' not in JS


@pytest.mark.parametrize("sel", [".pbtn", ".ln-btn", ".ap-btn", ".md-btn", ".panel-close", ".cam-stop", ".off-btn",
                                 "#dots button", ".more", ".pcaud"])
def test_tap_targets_are_48px(sel):
    rules = re.findall(re.escape(sel) + r"\s*\{([^}]*)\}", CSS)
    assert any(re.search(r"(min-height|height):\s*(48px|var\(--g-touch)", r) for r in rules), sel


# ---- icons: icons.js only, one size and stroke
def test_icons_come_from_icons_js():
    assert not re.search(r"<(path|rect|circle|polyline)\b", JS), "icon markup inside app.js"
    for glyph in ("🔔", "⏱", "⌨", "✕", "■"):
        assert glyph not in JS and glyph not in HTML, glyph
    assert "window.SANAD_UI_ICONS" in ICONS
    assert 'class="ico" viewBox="0 0 24 24" aria-hidden="true"' in JS
    assert "svg.ico { width: 24px; height: 24px;" in CSS
    widths = set(re.findall(r"stroke-width:\s*([\d.]+)", CSS))
    assert widths <= {"1.8", "2.6"}, widths    # 2.6 = the sky clouds' happy eyes (brand art, not an icon)


# ---- light on the old phone
def test_animations_are_transform_or_opacity_only():
    for name, body in re.findall(r"@keyframes\s+([\w-]+)\s*\{(.*?\})\s*\}", CSS, flags=re.S):
        props = set(re.findall(r"([a-z-]+)\s*:", body))
        assert props <= {"transform", "opacity"}, (name, props)


def test_animations_pause_when_covered_or_hidden():
    assert "body.rest #shift *" in CSS and "animation-play-state: paused" in CSS
    assert "document.hidden;" in JS[JS.index("function setRest"):JS.index("function setRest") + 400]


def test_no_fast_timers_when_idle():
    for m in re.finditer(r"setInterval\(([^;]*?),\s*(\d+)\)", JS):
        ms = int(m.group(2))
        line = JS[JS.rfind("\n", 0, m.start()):JS.find("\n", m.end())]
        if ms < 1000:
            assert "sb.timer" in line, line      # the soundboard bar, only while a sound plays
    assert len(re.findall(r"setInterval\([^;]*,\s*1000\)", JS)) <= 2, "one heartbeat + the approval bar"


# ---- behaviour: the link in a fake browser (Node)
SIM = r"""
"use strict";
const fs = require("fs"), path = require("path"), vm = require("vm");
const web = process.argv[2];
let now = 1e12; const timers = new Map(); let tid = 1;
const st = (fn, ms) => { const id = tid++; timers.set(id, { fn, at: now + (ms || 0), every: 0 }); return id; };
const si = (fn, ms) => { const id = tid++; timers.set(id, { fn, at: now + ms, every: ms }); return id; };
const clr = (id) => timers.delete(id);
function advance(ms) { const end = now + ms; for (;;) { let b = null;
  for (const [id, t] of timers) if (t.at <= end && (!b || t.at < b[1].at)) b = [id, t];
  if (!b) break; now = b[1].at; if (b[1].every) b[1].at += b[1].every; else timers.delete(b[0]); b[1].fn(); } now = end; }
const sub = () => ({ innerHTML: "", textContent: "", style: {}, firstChild: { style: {} } });
function el() { const ls = {}; const cl = new Set(); return {
  _attrs: {}, children: [sub(), sub(), sub(), sub()], className: "", hidden: false, innerHTML: "", textContent: "",
  clientWidth: 400, clientHeight: 300, offsetWidth: 100, offsetHeight: 50, scrollHeight: 0, style: { setProperty() {} },
  classList: { add: (c) => cl.add(c), remove: (c) => cl.delete(c), contains: (c) => cl.has(c),
    toggle(c, on) { if (on === undefined) on = !cl.has(c); on ? cl.add(c) : cl.delete(c); return on; } },
  setAttribute(k, v) { this._attrs[k] = String(v); }, getAttribute(k) { return this._attrs[k] || null; },
  hasAttribute(k) { return k in this._attrs; }, removeAttribute(k) { delete this._attrs[k]; },
  addEventListener(t, f) { (ls[t] = ls[t] || []).push(f); }, fire(t) { (ls[t] || []).forEach((f) => f({ preventDefault() {} })); },
  querySelectorAll: () => [], querySelector: () => null, appendChild: (c) => c, removeChild() {},
  play: () => Promise.resolve(), pause() {}, load() {}, get lastChild() { return el(); } }; }
const els = {}, dls = {};
const document = { hidden: false, body: el(), documentElement: el(), getElementById: (id) => els[id] || (els[id] = el()),
  createElement: () => el(), querySelectorAll: () => [],
  addEventListener(t, f) { (dls[t] = dls[t] || []).push(f); }, fire(t) { (dls[t] || []).forEach((f) => f({})); } };
let hubUp = true, hang = false; const socks = [];
class WebSocket { constructor(url) { this.url = url; this.readyState = 0; socks.push(this); if (hang) return;
  st(() => { if (hubUp) { this.readyState = 1; this.onopen && this.onopen();          // the hub's first message
                           this.msg({ type: "state", sessions: [], apps: [] }); this.msg({ type: "voice", state: "idle" }); }
             else { this.readyState = 3; this.onerror && this.onerror(); this.onclose && this.onclose(); } }, 5); }
  send() {} close() { this.readyState = 3; } drop() { this.readyState = 3; this.onclose && this.onclose(); }
  msg(o) { this.onmessage && this.onmessage({ data: typeof o === "string" ? o : JSON.stringify(o) }); } }
const fetches = [];                                  // app.js requestJson() = XMLHttpRequest (timeouts on Chrome 64)
class XMLHttpRequest { open(m, url) { this.url = url; } setRequestHeader() {}
  send() { fetches.push(this.url);
    if (hang) { if (this.timeout) st(() => this.ontimeout && this.ontimeout(), this.timeout); return; }
    st(() => { if (!hubUp) return this.onerror && this.onerror();
      this.status = 200;
      this.response = this.url.indexOf("/api/buttons") === 0 ? [{ id: "a", label: "A", icon: "play" }]
        : { sessions: [], apps: [], voice: "idle", now_ms: now };
      this.onload(); }, 3); } }
const win = { addEventListener() {}, matchMedia: () => ({ matches: false }), innerWidth: 740, innerHeight: 360 };
const D = class extends Date { constructor(a) { super(a === undefined ? now : a); } static now() { return now; } };
const ctx = vm.createContext({ window: win, document, navigator: {}, location: { host: "localhost:8765", reload() {} },
  screen: {}, WebSocket, XMLHttpRequest, Promise, JSON, Math, Object, Array, String, Number, RegExp, Error, console, Date: D,
  setTimeout: st, clearTimeout: clr, setInterval: si, clearInterval: clr, requestAnimationFrame: () => 0,
  cancelAnimationFrame() {}, getComputedStyle: () => ({ gridRowGap: "6px" }) });
vm.runInContext(fs.readFileSync(path.join(web, "icons.js"), "utf8"), ctx);
vm.runInContext(fs.readFileSync(path.join(web, "app.js"), "utf8"), ctx);
const flush = async () => { for (let i = 0; i < 20; i++) await Promise.resolve(); };
const step = async (ms) => { const end = now + ms; while (now < end) { advance(Math.min(50, end - now)); await flush(); } };
const ui = () => socks.filter((s) => s.url.endsWith("/ws/ui"));
const off = () => document.body.classList.contains("offline");
const out = [];
const check = (name, ok) => out.push((ok ? "PASS " : "FAIL ") + name);
(async () => {
  await step(100);
  check("connects once", ui().length === 1 && ui()[0].readyState === 1 && !off());
  hubUp = false; ui()[0].drop();                       // hub restart / USB unplug
  await step(2000); check("3 s grace", !off());
  await step(2000); check("banner", off() && els["offline"].hidden === false);
  const n = ui().length; await step(26000);
  const tries = ui().length - n; check("backoff " + tries, tries >= 3 && tries <= 6);
  hubUp = true; await step(10500);
  check("back within 10 s, banner gone", ui().pop().readyState === 1 && !off() && els["offline"].hidden === true);
  check("buttons re-read", fetches.filter((u) => u.indexOf("/api/buttons") === 0).length >= 2);
  const live = ui().pop(); hubUp = false; await step(45000);   // Wi-Fi gone, socket never closes
  check("dead socket dropped", live.onmessage === null);
  hubUp = true; document.hidden = true; document.fire("visibilitychange");
  check("rest while hidden", document.body.classList.contains("rest"));
  document.hidden = false; document.fire("visibilitychange"); await step(200);
  check("screen on: back at once", ui().pop().readyState === 1 && !document.body.classList.contains("rest"));
  hang = true; hubUp = false; ui().pop().drop(); await step(14000);  // attempts hang
  check("hanging attempt dropped", off() && ui().filter((s) => s.readyState === 0 && s.onclose).length <= 1);
  hang = false; hubUp = true; els["offline-retry"].fire("click"); await step(300);
  check("Retry now", ui().pop().readyState === 1 && !off());
  let threw = null; try { ui().pop().msg("not json"); ui().pop().msg({ type: "settings" }); } catch (e) { threw = e; }
  check("bad message ignored", !threw);
  console.log(out.join("\n"));
})();
"""


def test_link_recovers_in_a_fake_browser(tmp_path):
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js not installed")
    sim = tmp_path / "sim.js"
    sim.write_text(SIM, encoding="utf-8")
    res = subprocess.run([node, str(sim), str(WEB)], capture_output=True, text=True, timeout=60, cwd=tmp_path)
    lines = [l for l in res.stdout.splitlines() if l.startswith(("PASS", "FAIL"))]
    assert res.returncode == 0, res.stderr[-2000:]
    assert len(lines) == 12, res.stdout + res.stderr[-2000:]
    assert all(l.startswith("PASS") for l in lines), "\n".join(lines)
