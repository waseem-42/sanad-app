"""Static + node-run checks for the /admin shell (01-core.js, 14-init.js, 21-setup.js, 22-home.js, admin.html).
Nothing here touches the network or the PC: api() runs in a node vm with a fake fetch."""
import json
import re
import shutil
import subprocess
import textwrap
from pathlib import Path

import pytest

WEB = Path(__file__).resolve().parents[2] / "web"
ADMIN = WEB / "admin"
MINE = ["01-core.js", "02-overview.js", "14-init.js", "16-workspace.js", "17-look.js", "21-setup.js", "22-home.js", "25-alive.js"]


def read(p):
    return Path(p).read_text(encoding="utf-8")


@pytest.mark.parametrize("name", MINE)
def test_no_browser_dialogs(name):
    src = re.sub(r"/\*.*?\*/|//[^\n]*", "", read(ADMIN / name), flags=re.S)
    assert not re.search(r"(?<![.\w])(alert|confirm|prompt)\s*\(", src), name


def test_icon_only_buttons_have_a_label():
    html = read(WEB / "admin.html")
    for m in re.finditer(r"<button\b([^>]*)>(.*?)</button>", html, flags=re.S):
        attrs, inner = m.groups()
        text = re.sub(r"<svg.*?</svg>|<[^>]+>", "", inner, flags=re.S).strip()
        if not text:
            assert "aria-label" in attrs or "title=" in attrs, attrs[:120]


def test_ask_modes_stay_reachable_on_small_screens():
    css = read(ADMIN / "home.css")
    assert not re.search(r"max-width:\s*700px\)\s*\{[^}]*\.hm-modes\s*\{\s*display:\s*none", css)


def test_touch_targets_are_48px():
    css = read(ADMIN / "gadget.css") + read(ADMIN / "home.css")
    assert "pointer: coarse" in css and css.count("min-height: 3rem") >= 2


def test_init_survives_a_failing_fill_and_always_connects():
    init = read(ADMIN / "14-init.js")
    assert "try { await step(); }" in init and "connectWs();" in init


def test_home_keeps_text_when_hub_offline():
    home = read(ADMIN / "22-home.js")
    assert "if (!wsOk)" in home and "input.value = text" in home


def test_setup_does_not_poll_hidden_and_finish_waits_for_hub():
    setup = read(ADMIN / "21-setup.js")
    assert "!document.hidden) suTimer" in setup
    assert 'if (what === "finish" && ok)' in setup


def test_hidden_window_pauses_animation():
    assert "is-hidden" in read(ADMIN / "01-core.js") and "animation-play-state: paused" in read(ADMIN / "gadget.css")


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_api_gives_clear_errors(tmp_path):
    core = read(ADMIN / "01-core.js")
    block = core[core.index("const HUB_DOWN"):core.index("/* ================================================================ in-page dialog")]
    script = textwrap.dedent("""
        const vm = require("vm");
        const code = %s;
        const out = [];
        function res(status, body, statusText) {
          return { ok: status < 400, status, statusText: statusText || "", text: async () => body };
        }
        async function probe(name, fetchImpl, extra) {
          const ctx = { fetch: fetchImpl, navigator: { onLine: true }, AbortController, setTimeout, clearTimeout, JSON, Error };
          vm.createContext(ctx);
          vm.runInContext(code + ";this.api = api;", ctx);
          try { const r = await ctx.api.apply(null, extra || ["GET", "/x"]); out.push([name, "ok", JSON.stringify(r)]); }
          catch (e) { out.push([name, e.kind, e.message, e.status || 0]); }
        }
        (async () => {
          await probe("ok", async () => res(200, '{"a":1}'));
          await probe("down", async () => { throw new TypeError("Failed to fetch"); });
          await probe("text", async () => res(400, '{"text":"Nope"}'));
          await probe("detail", async () => res(422, '{"detail":[{"msg":"x"}]}'));
          await probe("500html", async () => res(500, "<html>boom</html>"));
          await probe("404", async () => res(404, "", "Not Found"));
          await probe("403", async () => res(403, '{"detail":"LAN only"}'));
          await probe("hang", (url, o) => new Promise((_, rej) => o.signal.addEventListener("abort",
            () => { const e = new Error("aborted"); e.name = "AbortError"; rej(e); })), ["GET", "/x", undefined, { timeout: 30 }]);
          console.log(JSON.stringify(out));
        })();
    """) % json.dumps(block)
    f = tmp_path / "probe.js"
    f.write_text(script, encoding="utf-8")
    r = subprocess.run(["node", str(f)], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    got = {row[0]: row for row in json.loads(r.stdout.strip().splitlines()[-1])}
    assert got["ok"][1] == "ok"
    assert got["down"][1] == "offline" and "reach the Sanad hub" in got["down"][2]
    assert got["text"][2] == "Nope" and got["text"][3] == 400
    assert got["detail"][1] == "http" and got["detail"][2]
    assert "<" not in got["500html"][2] and "500" in got["500html"][2]
    assert got["404"][3] == 404 and "restart" in got["404"][2].lower()
    assert got["403"][2].startswith("The hub refused this request")
    assert got["hang"][1] == "timeout"


def test_sidebar_icons_come_from_icons_js():
    html = read(WEB / "admin.html")
    nav = re.search(r'<nav id="nav".*?</nav>', html, re.S).group(0)
    assert "<svg" in nav and not re.search(r"<svg[^>]*>\s*<(?!/svg)", nav), "inline drawing left in the sidebar"
    names = re.findall(r'data-ic="(\w+)"', nav)
    assert len(names) == 7
    icons = read(WEB / "icons.js")
    for n in names:
        assert re.search(r"(?m)^\s*%s:\s*'" % n, icons), n


def test_alive_layer_is_loaded_and_calm():
    """2026-12-10 "desk at night": alive.css + 25-alive.js load after the rest; motion stops for reduced motion and
    while the window is hidden; the Home hero keeps the ids 02-overview.js / 22-home.js fill."""
    html = read(WEB / "admin.html")
    assert html.index("/admin/alive.css") > html.index("/admin/jarvis.css")
    assert html.index("/admin/22-home.js") < html.index("/admin/25-alive.js") < html.index("/admin/14-init.js")
    css = read(ADMIN / "alive.css")
    assert "prefers-reduced-motion: reduce" in css and "html.is-hidden" in css
    for i in ("o-ask", "o-ask-go", "hm-hint", "hm-clock", "hm-greet", "hm-date", "o-prayer", "o-health-sum", "hm-said", "hm-face", "hm-cpu"):
        assert f'id="{i}"' in html, i
    assert "homeCpu" in read(ADMIN / "01-core.js") and "hm-cloud" in read(ADMIN / "15-share.js")


def test_alive_brain_and_jarvis_hooks():
    """2026-12-10 desk at night on Brain + Jarvis: 25-alive.js copies each Settings section's icon from the left list
    (button data-v = pane data-pane), bumps #am-stats, follows #v-live-cloud's eyes; alive.css places the Brain cards
    by id and the hero's face by #v-cloud-slot / #v-state. Every new animation is calmed."""
    html, css, js = read(WEB / "admin.html"), read(ADMIN / "alive.css"), read(ADMIN / "25-alive.js")
    panes = set(re.findall(r'class="jv-pane[^"]*" data-pane="(\w+)"', html))
    side = set(re.findall(r'<button type="button" data-v="(\w+)"><svg', html[html.index('id="jv-pane"'):html.index('id="jv-set"')]))
    assert panes and panes == side, (panes, side)
    assert html.count('<header class="jv-ptitle">') == len(panes)
    for i in ("am-stats", "v-cloud-slot", "v-state", "jv-set", "mb-lib-card", "mb-folder-card", "mb-learn-card", "mb-gh-card"):
        assert f'id="{i}"' in html, i
    assert 'vCloud.id = "v-live-cloud"' in read(ADMIN / "04-voice.js") and '"v-live-cloud"' in js
    for page in ("#tab-brain", "#tab-voice", "#tab-jsettings"):
        assert css.count(page) > 3 and page in css[css.index("prefers-reduced-motion: reduce", css.index("calm:")):], page


# ===== look: Phone tests =====
def test_alive_phone_hooks():
    """2026-12-10 desk at night on Phone: alive.css / 25-alive.js hang on these ids and classes."""
    html, css, js = read(WEB / "admin.html"), read(ADMIN / "alive.css"), read(ADMIN / "25-alive.js")
    for i in ("ph-batt", "ph-batt-bar", "ph-shot", "c-shot", "c-img", "tab-saver", "tab-prayer", "pr-bar", "pr-hero", "s-modes"):
        assert f'id="{i}"' in html, i
    for c in ("ph-hero", "ph-shotcard", "ph-batt", "ph-row", "ph-ib", "cam-view", "cam-acts", "phb-zone"):
        assert c in html, c
    assert 'bv = $("ph-batt")' in js and ".ph-ib" in js
    for page in ("#tab-phone", "#tab-cam", "#tab-saver", "#tab-prayer"):
        assert page in css[css.index("look: Phone"):css.index("end look: Phone")], page


# ===== end look: Phone tests =====


# ===== look: PC tests =====
def test_alive_pc_hooks():
    """2026-12-10 desk at night on System/Network/Remote/Logs: the CSS and 25-alive.js rely on these ids and classes."""
    html, css, js = read(WEB / "admin.html"), read(ADMIN / "alive.css"), read(ADMIN / "25-alive.js")
    for i in ("tab-system", "tab-network", "tab-remote", "tab-logs", "system-metrics", "system-drives", "net-list", "sr-pill", "logs"):
        assert f'id="{i}"' in html, i
    assert 'class="card sr-main"' in html and 'class="card rd-pass"' in html
    assert '"nrow' in read(ADMIN / "10-network.js") and "ntag on" in read(ADMIN / "10-network.js")
    assert 'class="ll ' in read(ADMIN / "09-logs.js") and "system-metric" in read(ADMIN / "16-workspace.js")
    for sel in ("#tab-system.on", "#tab-network #net-list", "#sr-pill.busy", "#tab-logs .ll.fresh"):
        assert sel in css, sel
    assert '$("system-metrics")' in js and '$("logs")' in js and "fresh" in js
    assert '"tab-system": ".b"' in js

# ===== end look: PC tests =====


# ===== look: Files tests =====
def test_alive_files_hooks():
    html, css = read(WEB / "admin.html"), read(ADMIN / "alive.css")
    for hook in ('id="sh-drop"', 'id="dr-upl"', 'id="dr-status"', 'id="dr-list"'):
        assert hook in html
    for sel in ("#tab-share .sh-drop.over", "#dr-upl .u", "fx-breathe"):
        assert sel in css
# ===== end look: Files tests =====


# ===== look: Setup tests =====
def test_alive_setup_hooks():
    html, css, js = read(WEB / "admin.html"), read(ADMIN / "alive.css"), read(ADMIN / "21-setup.js")
    for hook in ('id="su-path"', 'id="su-bar"', 'id="su-next"'):
        assert hook in html
    assert 'aria-current="step"' in js and "setup-path li[aria-current]" in css and "li.done" in css
# ===== end look: Setup tests =====


# ===== look: Buttons tests =====
def test_alive_buttons_hooks():
    """2026-12-10 desk at night on Buttons: alive.css lights the editor card and the deck plate by these ids/classes;
    03-buttons.js sets .sel / .ok / .fail / .dragging on the tiles; 25-alive.js ripples the tiles."""
    html, css, js = read(WEB / "admin.html"), read(ADMIN / "alive.css"), read(ADMIN / "25-alive.js")
    for i in ("b-editor", "pv-screen", "pgrid", "insp", "savebar"):
        assert f'id="{i}"' in html, i
    for c in ("bsplit", "bstage", "pv-scroll"):
        assert c in html, c
    b = read(ADMIN / "03-buttons.js")
    assert '"dragging"' in b and 'classList.add(ok ? "ok" : "fail")' in b and "ptile${b._k === selKey" in b
    assert '"tab-buttons": "#pv-screen .ptile' in js
    assert "#tab-buttons" in css[css.index("calm:"):]
# ===== end look: Buttons tests =====
