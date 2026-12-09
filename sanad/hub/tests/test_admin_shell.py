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
MINE = ["01-core.js", "02-overview.js", "14-init.js", "16-workspace.js", "17-look.js", "21-setup.js", "22-home.js"]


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
