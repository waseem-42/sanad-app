"""Sanad Pocket's web page (sanad/web/pocket.*, the S22 app's WebView): it survives sleep, Wi-Fi drops, a dead
Tailscale route and a hub restart; every list has a loading / empty / error / offline state; icons only from icons.js;
48 px tap targets. The behaviour tests run pocket.js in Node against a fake DOM, a fake clock and a fake hub (no
browser, no network, no real PC): skipped when Node isn't installed."""
import html.parser
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

WEB = Path(__file__).resolve().parent.parent.parent / "web"
JS = (WEB / "pocket.js").read_text(encoding="utf-8")
HTML = (WEB / "pocket.html").read_text(encoding="utf-8")
CSS = (WEB / "pocket.css").read_text(encoding="utf-8")
ICONS = dict(re.findall(r"^\s*(\w+): '([^']*)'", (WEB / "icons.js").read_text(encoding="utf-8"), re.M))


def _code_only(code: str) -> str:
    return re.sub(r"/\*.*?\*/|//[^\n]*|\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'", "", code, flags=re.S)


# ------------------------------------------------------------------ static checks

def test_pocket_js_is_plain_es2017():
    code = _code_only(JS)
    assert not re.search(r"\?\.(?!\d)", code), "optional chaining (?.)"
    assert "??" not in code, "nullish coalescing (??)"
    assert not re.search(r"^\s*(import|export)\s", code, re.M), "ES modules"
    assert not re.search(r"\b(alert|confirm|prompt)\s*\(", code), "use the sheet / toast, never alert/confirm/prompt"


def test_html_icons_come_from_shared_set():
    icons = re.findall(r'<svg[^>]*viewBox="0 0 24 24"[^>]*>', HTML)
    assert len(icons) >= 12
    for tag in icons:
        name = re.search(r'data-icon="(\w+)"', tag)
        assert name and name[1] in ICONS, tag
    assert 'src="/icons.js"' in HTML and 'querySelectorAll("svg[data-icon]")' in JS


def test_pocket_js_draws_no_icons_of_its_own():
    strings = re.findall(r"'(?:\\.|[^'\\])*'", JS)
    assert not [s for s in strings if re.search(r"<(path|rect|circle|polyline|line)\b", s)]
    alias = dict(re.findall(r"(\w+): \"(\w+)\"", re.search(r"var ALIAS = \{(.*?)\};", JS, re.S).group(1)))
    assert set(alias.values()) <= set(ICONS)
    for name in set(re.findall(r'svg\("(\w+)"\)', JS)):
        assert alias.get(name, name) in ICONS, name


class _Buttons(html.parser.HTMLParser):
    def __init__(self):
        super().__init__()
        self.stack, self.found = [], []

    def handle_starttag(self, tag, attrs):
        if tag in ("button", "a"):
            self.stack.append({"attrs": dict(attrs), "text": "", "svg": False})
        elif tag == "svg" and self.stack:
            self.stack[-1]["svg"] = True

    def handle_data(self, data):
        if self.stack:
            self.stack[-1]["text"] += data

    def handle_endtag(self, tag):
        if tag in ("button", "a") and self.stack:
            self.found.append(self.stack.pop())


def test_icon_only_buttons_have_a_label():
    p = _Buttons()
    p.feed(HTML)
    icon_only = [b for b in p.found if b["svg"] and not b["text"].strip()]
    assert icon_only, "the header and media buttons are icon-only"
    assert all(b["attrs"].get("aria-label") for b in icon_only), [b["attrs"] for b in icon_only]
    # the ones pocket.js draws: every icon-only button (class "b icon") has an aria-label
    for m in re.finditer(r'<button class="b icon"[^>]*>', JS):
        assert "aria-label" in m.group(0)


def test_tap_targets_are_at_least_48px():
    interactive = re.compile(r"(\.b\b|\.icon-b\b|button|\.ai-opt|\.ai-own|input|select|textarea|\.key\b)")
    for sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", CSS):
        sel = re.sub(r"/\*.*?\*/", "", sel, flags=re.S)
        # the element the rule sizes = the last part of each selector (".b.sm svg" sizes the icon, not the button)
        if "@keyframes" in sel or not any(interactive.search(re.split(r"[\s>+~]+", s.strip())[-1])
                                          for s in sel.split(",") if s.strip()):
            continue
        for prop, px in re.findall(r"(?:^|;)\s*(min-height|min-width|height|width):\s*(\d+)px", body):
            assert int(px) >= 48, f"{sel.strip()} {prop}: {px}px"


def test_every_list_has_its_states_in_the_page():
    for el in ('id="shelf-error"', 'id="shelf-error-title"', 'id="empty"', 'id="shelf-offline"', 'id="dv-error"',
               'id="dv-error-title"', 'id="ai-note"', 'id="banner-title"', "Loading files", "Loading Drive"):
        assert el in HTML, el
    assert '<div id="ai-asks" aria-live="polite"><p class="ai-none">Loading…</p></div>' in HTML
    assert 'href="/remote"' in HTML


def test_manifest_is_valid_json():
    m = json.loads((WEB / "pocket.webmanifest").read_text(encoding="utf-8"))
    assert m["start_url"] == "/pocket" and m["icons"]


# ------------------------------------------------------------------ behaviour (Node)

HARNESS = r"""
const fs = require("fs"), path = require("path"), vm = require("vm");
const WEB = process.argv[2], SCEN = process.argv[3];
let now = 1700000000000, timers = [], tid = 0;
const calls = [];
let mode = "up", aiAsks = [], approvalOk = true;
let driveBroken = false, uploadMode = "hang", pushes = 0, backs = 0;
const store = {};

class El {
  constructor(id) {
    this.id = id || ""; this.hidden = false; this.textContent = ""; this._html = ""; this.className = "";
    this.attrs = {}; this.listeners = {}; this.style = {}; this.value = ""; this.disabled = false; this.children = [];
    const set = new Set();
    this.classList = { set, add: (...c) => c.forEach(x => set.add(x)), remove: (...c) => c.forEach(x => set.delete(x)),
      toggle: (c, f) => { const on = f === undefined ? !set.has(c) : !!f; if (on) set.add(c); else set.delete(c); return on; },
      contains: c => set.has(c) };
  }
  get innerHTML() { return this._html; }
  set innerHTML(v) { this._html = String(v); this.parts = {}; }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
  removeAttribute(k) { delete this.attrs[k]; }
  addEventListener(t, f) { (this.listeners[t] = this.listeners[t] || []).push(f); }
  dispatch(t, ev) { (this.listeners[t] || []).forEach(f => f(Object.assign({ target: this, preventDefault() {} }, ev || {}))); }
  querySelector(sel) { return this.parts[sel] || (this.parts[sel] = new El()); }
  querySelectorAll() { return []; }
  closest() { return null; }
  appendChild(c) { this.children.push(c); return c; }
  removeChild() {}
  insertAdjacentHTML(_, html) { this._html += html; }
  get firstElementChild() { return this.querySelector("first"); }
  get lastElementChild() { return this.querySelector("last"); }
  focus() {} remove() {} select() {}
  click() { this.dispatch("click"); }
}
const els = {};
const byId = id => els[id] || (els[id] = new El(id));
function tagged(attr, vals) { return vals.map(v => { const e = new El(); e.attrs[attr] = v; return e; }); }
const tabButtons = tagged("data-tab", ["share", "control"]);
const tabs = [byId("tab-share"), byId("tab-control")];
const keepButtons = tagged("data-to", ["pc", "phone"]);
const docListeners = {}, winListeners = {};
const document = {
  hidden: false, activeElement: null, documentElement: new El("html"), body: new El("body"),
  getElementById: byId,
  querySelectorAll(sel) { return sel === ".tabs button" ? tabButtons : sel === ".tab" ? tabs : sel === "#dv-to button" ? keepButtons : []; },
  querySelector() { return null; },
  addEventListener(t, f) { (docListeners[t] = docListeners[t] || []).push(f); },
  createElement() { return new El(); }, execCommand() { return true; },
};
function fire(map, t, ev) { (map[t] || []).forEach(f => f(ev || {})); }

function route(url, opt) {
  if (url === "/api/share") return { ok: true, items: [{ id: "n1", kind: "text", text: "hi", from: "pc", t: now }] };
  if (url === "/api/admin/drive") return driveBroken ? { ok: false, text: "Drive error" }
    : { ok: true, enabled: true, running: true, free: 1e9, files: [], requests: [] };
  if (url === "/api/pocket/ai") return { ok: true, asks: aiAsks, sessions: [] };
  if (url.indexOf("/api/approval/") === 0) return { ok: approvalOk };
  return { ok: true };
}
function fetch(url, opt) {
  calls.push({ url, t: now, method: opt.method, body: opt.body });
  if (mode === "down") return Promise.reject(new TypeError("Failed to fetch"));
  if (mode === "hang") return new Promise((_, rej) => { if (opt.signal) opt.signal.addEventListener("abort", () => rej(new Error("AbortError"))); });
  const body = route(url, opt);
  return Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve(body) });
}
class FakeUpload {
  constructor() { this.upload = {}; }
  open(method, url) { this.method = method; this.url = url; }
  setRequestHeader() {}
  addEventListener(name, handler) { this[name] = handler; }
  send() {
    calls.push({ url: this.url, method: this.method, t: now });
    if (uploadMode === "hang") return;
    this.status = 200;
    this.responseText = JSON.stringify({ ok: true, item: { id: "file1" } });
    this.onload();
    this.loadend();
  }
  abort() { this.onabort(); this.loadend(); }
}
const ctx = {
  document, console, Promise, JSON, Math, AbortController, Array, Object, String, Error, TypeError, RegExp, Set,
  navigator: { userAgent: "Mozilla/5.0 SanadPocket/1.7", onLine: true },
  location: { hostname: "192.168.100.3", host: "192.168.100.3:8765", hash: "" },
  localStorage: { getItem: k => (k in store ? store[k] : null), setItem: (k, v) => { store[k] = String(v); } },
  history: { pushState() { pushes++; }, back() { backs++; } },
  setTimeout: (fn, ms) => { const id = ++tid; timers.push({ id, at: now + (ms || 0), fn }); return id; },
  clearTimeout: id => { timers = timers.filter(t => t.id !== id); },
  fetch, addEventListener: (t, f) => { (winListeners[t] = winListeners[t] || []).push(f); },
  scrollTo() {}, innerHeight: 800, isSecureContext: false, XMLHttpRequest: FakeUpload,
};
ctx.window = ctx;
ctx.Date = class extends Date { static now() { return now; } };
vm.createContext(ctx);

const flush = async () => { for (let i = 0; i < 20; i++) await new Promise(r => setImmediate(r)); };
async function advance(ms) {
  const end = now + ms;
  for (;;) {
    await flush();
    timers.sort((a, b) => a.at - b.at || a.id - b.id);
    const t = timers[0];
    if (!t || t.at > end) break;
    timers.shift(); now = t.at; t.fn();
  }
  now = end; await flush();
}
const since = (t0, url) => calls.filter(c => c.t >= t0 && c.url === url).map(c => c.t - t0);
const gaps = ts => ts.slice(1).map((t, i) => t - ts[i]);
function load(opts) {
  if (opts && opts.tab) store["pocket-tab"] = opts.tab;
  if (opts && opts.host) { ctx.location.hostname = opts.host; ctx.location.host = opts.host + ":8765"; }
  if (opts && opts.noAbort) ctx.AbortController = undefined;
  vm.runInContext(fs.readFileSync(path.join(WEB, "icons.js"), "utf8"), ctx);
  vm.runInContext(fs.readFileSync(path.join(WEB, "pocket.js"), "utf8"), ctx);
}
function sleep(hidden) { document.hidden = hidden; fire(docListeners, "visibilitychange"); }
const st = id => ({ hidden: byId(id).hidden, text: byId(id).textContent, html: byId(id).innerHTML });

(async () => {
  const out = {};
  if (SCEN === "down") {                       // Wi-Fi gone / hub stopped from the start, nothing cached
    mode = "down"; load(); await advance(150000);
    out.banner = st("banner"); out.status = st("status-text");
    out.shelfError = st("shelf-error"); out.shelfErrorTitle = st("shelf-error-title"); out.shelf = st("shelf");
    out.dvError = st("dv-error"); out.dvErrorTitle = st("dv-error-title");
    out.gaps = gaps(calls.filter(c => c.url === "/api/share").map(c => c.t));
  } else if (SCEN === "restart") {             // the hub restarts: down for 20 s, then back
    load(); await advance(10000);
    mode = "down"; await advance(20000);
    out.bannerDown = st("banner").hidden;
    const t0 = now; mode = "up"; await advance(31000);
    out.bannerUp = st("banner").hidden; out.status = st("status-text").text;
    out.driveAfter = since(t0, "/api/admin/drive").length;
    out.toast = st("toast-text").text;
    const t1 = now; await advance(12000);
    out.gapsAfter = gaps(since(t1, "/api/share"));
    out.shelf = st("shelf").html;
  } else if (SCEN === "sleep") {               // screen off for a minute, then back
    load(); await advance(9000);
    sleep(true); const t0 = now; await advance(60000);
    out.asleepCalls = calls.filter(c => c.t > t0).length;
    out.pendingTimers = timers.length;
    out.paused = document.documentElement.classList.contains("paused");
    sleep(false); await flush();
    out.wakeCalls = calls.filter(c => c.t === now).map(c => c.url);
    out.pausedAfter = document.documentElement.classList.contains("paused");
  } else if (SCEN === "hang") {                // a dead Tailscale route: requests hang until the timeout
    load({ noAbort: true }); await advance(5000);
    mode = "hang"; await advance(30000);
    out.banner = st("banner"); out.shelfOffline = st("shelf-offline");
  } else if (SCEN === "control") {             // the AI tab: Claude & Codex (2026-12-08: the deck and media left)
    load({ tab: "control" }); await advance(100);
    out.asks = st("ai-asks").html;
    const t0 = now; await advance(12000);
    out.aiGapsUp = gaps(since(t0, "/api/pocket/ai"));
    mode = "down"; const t1 = now; await advance(60000);
    out.aiGapsDown = gaps(since(t1, "/api/pocket/ai"));
    out.aiNote = st("ai-note");
    sleep(true); const t2 = now; await advance(60000);
    out.aiAsleep = since(t2 + 1, "/api/pocket/ai").length;
  } else if (SCEN === "control-down") {        // first open of Control while the PC is away: never a blank card
    mode = "down"; load({ tab: "control" }); await advance(100);
    out.asks = st("ai-asks").html;
  } else if (SCEN === "answer") {              // answering a request while the Wi-Fi drops, then after the PC answered
    aiAsks = [{ id: "a1", kind: "permission", profile: "claude-x", title: "Run <b>", project: "p", detail: "ls" }];
    load({ tab: "control" }); await advance(100);
    out.asks = st("ai-asks").html;
    let removed = 0;
    const card = { getAttribute: k => ({ "data-aid": "a1", "data-who": "Claude" })[k], parentNode: { removeChild() { removed++; } } };
    const btn = { disabled: false, getAttribute: k => (k === "data-ai" ? "allow" : null),
      closest: s => (s === "[data-ai]" ? btn : s === ".ai-ask" ? card : null) };
    card.querySelectorAll = () => [btn];
    mode = "down"; byId("ai-asks").dispatch("click", { target: btn }); await advance(100);
    out.offline = { toast: st("toast-text").text, disabled: btn.disabled, removed };
    mode = "up"; approvalOk = false; byId("ai-asks").dispatch("click", { target: btn }); await advance(100);
    out.taken = { toast: st("toast-text").text, disabled: btn.disabled };
  } else if (SCEN === "panel") {               // Claude & Codex is a panel now: badge + banner on Files, a notification tap
    aiAsks = [{ id: "a1", kind: "question", profile: "codex", title: "q", project: "p", questions: [] }];
    byId("aip").hidden = true; byId("ai-badge").hidden = true; byId("ai-wait").hidden = true;   // as in pocket.html
    load(); await advance(100);
    out.badge = st("ai-badge").hidden; out.wait = st("ai-wait"); out.waitText = st("ai-wait-text").text; out.panelBefore = st("aip").hidden;
    const t0 = now; await advance(30000);
    out.slowGaps = gaps(since(t0, "/api/pocket/ai"));       // behind the panel: every 10 s
    tabButtons[1].dispatch("click");                          // the app's notification tap clicks data-tab="control"
    await advance(100);
    out.panel = st("aip").hidden; out.waitOpen = st("ai-wait").hidden; out.tab = document.documentElement.getAttribute("data-tab");
    out.pushes = pushes;
    const t1 = now; await advance(12000);
    out.fastGaps = gaps(since(t1, "/api/pocket/ai"));        // the panel open: every 4 s
    fire(winListeners, "popstate"); await advance(300);       // Android Back
    out.panelAfterBack = st("aip").hidden; out.backs = backs;
  } else if (SCEN === "isolated-errors") {
    driveBroken = true;
    load(); await advance(100);
    out.driveError = st("dv-error-title").text;
    driveBroken = false; await advance(8000);
    out.driveRecovered = st("dv-error").hidden;
  } else if (SCEN === "pageshow") {
    load({ tab: "control", host: "100.64.0.1" }); await advance(100);
    fire(winListeners, "pagehide"); const t0 = now; await advance(60000);
    out.awayCalls = calls.filter(c => c.t > t0).length;
    fire(winListeners, "pageshow", { persisted: true }); await flush();
    out.status = st("status-text").text;
    out.wakeCalls = calls.filter(c => c.t === now).map(c => c.url);
  } else if (SCEN === "upload") {
    load(); await advance(100);
    const input = byId("pick"); input.files = [{ name: "draft #1.txt" }]; input.dispatch("change");
    await advance(91000);
    const row = byId("uploads").children[0];
    out.stalled = row.querySelector(".up-pct").textContent;
    uploadMode = "ok";
    row.children.at(-1).querySelector('[data-up="retry"]').click(); await flush();
    out.sent = row.querySelector(".up-pct").textContent;
    out.requests = calls.filter(c => c.url.includes("/api/share/upload")).map(c => c.url);
  }
  process.stdout.write(JSON.stringify(out));
})().catch(e => { process.stderr.write(String(e && e.stack || e)); process.exit(1); });
"""

NODE = shutil.which("node")
needs_node = pytest.mark.skipif(not NODE, reason="Node.js isn't installed")


def run(scenario: str, tmp_path: Path) -> dict:
    h = tmp_path / "harness.js"
    h.write_text(HARNESS, encoding="utf-8")
    p = subprocess.run([NODE, str(h), str(WEB), scenario], capture_output=True, text=True, timeout=60)
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout)


@needs_node
def test_pc_away_from_the_start_shows_one_banner_and_backs_off(tmp_path):
    r = run("down", tmp_path)
    assert r["banner"]["hidden"] is False
    assert r["status"]["text"] == "PC not reachable"
    # never a silent blank list: the shelf and Drive both say they wait for the PC
    assert r["shelfError"]["hidden"] is False and r["shelfErrorTitle"]["text"] == "Waiting for the PC"
    assert r["dvError"]["hidden"] is False and r["dvErrorTitle"]["text"] == "Waiting for the PC"
    assert r["gaps"][:4] == [4000, 8000, 16000, 30000] and set(r["gaps"][4:]) == {30000}


@needs_node
def test_hub_restart_recovers_by_itself(tmp_path):
    r = run("restart", tmp_path)
    assert r["bannerDown"] is False and r["bannerUp"] is True
    assert r["status"] == "Connected at home"
    assert r["driveAfter"] >= 1                       # what the open tab shows is reloaded
    assert r["toast"] == "Connected to the PC again"
    assert r["gapsAfter"] and set(r["gapsAfter"]) == {4000}   # back to the normal pace
    assert 'data-key="s:n1"' in r["shelf"]                  # shelf rows are keyed s:<id> (desk-phone files p:<key>)


@needs_node
def test_sleep_stops_every_poll_and_wakes_at_once(tmp_path):
    r = run("sleep", tmp_path)
    assert r["asleepCalls"] == 0 and r["pendingTimers"] == 0
    assert r["paused"] is True and r["pausedAfter"] is False
    assert "/api/share" in r["wakeCalls"] and "/api/admin/drive" in r["wakeCalls"]


@needs_node
def test_a_hanging_route_times_out_into_the_offline_state(tmp_path):
    r = run("hang", tmp_path)
    assert r["banner"]["hidden"] is False
    assert r["shelfOffline"]["hidden"] is False and r["shelfOffline"]["text"].startswith("Offline")


@needs_node
def test_control_polls_while_open_backs_off_and_sleeps(tmp_path):
    r = run("control", tmp_path)
    assert "Nothing is waiting for you." in r["asks"]
    assert set(r["aiGapsUp"]) == {4000}
    assert r["aiGapsDown"][:3] == [4000, 8000, 16000]
    assert r["aiNote"]["hidden"] is False and "Can't reach the PC" in r["aiNote"]["text"]
    assert r["aiAsleep"] == 0


@needs_node
def test_control_when_the_pc_is_away_is_never_blank(tmp_path):
    r = run("control-down", tmp_path)
    assert "Waiting for the PC" in r["asks"] and "data-ai-retry" in r["asks"]


@needs_node
def test_answering_offline_keeps_the_request(tmp_path):
    r = run("answer", tmp_path)
    assert "&lt;b&gt;" in r["asks"] and "<b>Run" not in r["asks"]   # the tool title is escaped
    assert r["offline"] == {"toast": "Couldn't reach the PC. Try again.", "disabled": False, "removed": 0}
    assert r["taken"]["toast"] == "This request may have expired or been answered already."
    assert r["taken"]["disabled"] is False


@needs_node
def test_claude_codex_is_a_panel_with_a_badge_and_back_closes_it(tmp_path):
    r = run("panel", tmp_path)
    assert r["badge"] is False and r["wait"]["hidden"] is False and r["waitText"] == "Codex asks you something"
    assert r["panelBefore"] is True and set(r["slowGaps"]) == {10000}
    assert r["panel"] is False and r["tab"] == "share" and r["pushes"] == 1
    assert set(r["fastGaps"]) == {4000}
    assert r["panelAfterBack"] is True and r["backs"] == 0      # Back closed it (no extra history.back)


@needs_node
def test_individual_lists_retry_when_the_hub_is_healthy(tmp_path):
    r = run("isolated-errors", tmp_path)
    assert r["driveError"] == "Couldn't load Drive" and r["driveRecovered"] is True


@needs_node
def test_pageshow_refreshes_the_tailscale_origin(tmp_path):
    r = run("pageshow", tmp_path)
    assert r["awayCalls"] == 0 and r["status"] == "Connected over Tailscale"
    # the Claude & Codex panel opens over the Files tab (no AI tab since 2026-12-08): both refresh
    assert set(r["wakeCalls"]) == {"/api/share", "/api/admin/drive", "/api/pocket/ai"}


@needs_node
def test_stalled_upload_leaves_the_file_available_for_retry(tmp_path):
    r = run("upload", tmp_path)
    assert r["stalled"].startswith("Upload stalled") and r["sent"] == "Sent"
    assert r["requests"] == ["/api/share/upload?side=phone&name=draft%20%231.txt"] * 2
