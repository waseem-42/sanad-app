"""Shared fixtures: a Brain whose tools, hub and app index are fakes, so tests never touch the PC, the phone,
Bionic or Claude, and never write to the user's real memory / task / command files."""
import asyncio
import atexit
import os
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

HUB = Path(__file__).resolve().parent.parent
os.environ["SANAD_TESTS"] = "1"     # server.py: no handler on the real logs/hub.log
# tmp_path folders live in sanad/hub/.pytest-tmp/ (gitignored), not %TEMP%\pytest-of-<user>: a sandboxed run can't
# write %TEMP% and every test errored before starting (review step 1.4). pytest reads this lazily and still makes
# numbered pytest-N folders, so two runs at once don't clash (a fixed --basetemp would wipe the other run's files).
os.environ.setdefault("PYTEST_DEBUG_TEMPROOT", str(HUB / ".pytest-tmp"))
(HUB / ".pytest-tmp").mkdir(exist_ok=True)
# the data folder (config.DATA_DIR: settings, buttons, keys, Drive...; review step 3.4b) is an empty temp folder for the
# whole run, set before any hub module is imported: no test can read or write the real sanad/data or the old sanad/*
# files (the old place is DATA_DIR's parent, here an empty temp folder too). Subprocesses inherit it.
_DATA_ROOT = Path(tempfile.mkdtemp(prefix="data-", dir=HUB / ".pytest-tmp"))
os.environ["SANAD_DATA_DIR"] = str(_DATA_ROOT / "sanad" / "data")
(_DATA_ROOT / "sanad" / "data").mkdir(parents=True)
atexit.register(shutil.rmtree, _DATA_ROOT, True)
sys.path.insert(0, str(HUB))
# the hub's code: the flat core (main.py, server.py, config.py...) + every package (jarvis/, phone/, drive/...; review
# step 3.4a). Source-scanning tests use these, never HUB.glob("*.py") (that misses the packages).
PACKAGES = sorted(p.parent.name for p in HUB.glob("*/__init__.py"))
HUB_CODE = sorted(HUB.glob("*.py")) + sorted(p for pkg in PACKAGES for p in (HUB / pkg).glob("*.py"))


def hub_file(name: str) -> Path:
    """The hub's source file called `name` ("brain.py", "drive_routes.py"), wherever its package is."""
    hits = [p for p in HUB_CODE if p.name == name]
    assert len(hits) == 1, f"{name}: {hits or 'not found'}"
    return hits[0]

from pc import actions  # noqa: E402
from jarvis import assist  # noqa: E402
from jarvis import brain  # noqa: E402
from jarvis import groq  # noqa: E402
from jarvis import gemini_live  # noqa: E402
from jarvis import me  # noqa: E402
from jarvis import journal  # noqa: E402
from jarvis import tasklist  # noqa: E402
from jarvis import reminders  # noqa: E402
from jarvis import screen  # noqa: E402
from pc import remote_view  # noqa: E402

# Apps "installed" on the fake PC (lower-case name -> (display name, path))
APPS = {n.lower(): (n, f"C:/fake/{n}.lnk") for n in [
    "Chrome", "Discord", "Spotify", "Calculator", "Steam", "OBS Studio", "Terminal", "Notepad", "Stremio",
    "Claude", "Antigravity", "DaVinci Resolve", "Soundly", "VM Streamer View", "Deadlock", "File Explorer"]}
ALIASES = {"obs": "obs studio", "stream io": "stremio", "explorer": "file explorer", "term": "terminal"}


def fake_find_app(name: str, _retry: bool = True):
    q = name.lower().strip().rstrip(".!?")
    for pre in ("the ", "my "):
        q = q.removeprefix(pre)
    for suf in (" app", " application", " program"):
        q = q.removesuffix(suf)
    q = ALIASES.get(q, q)
    if q in APPS:
        return APPS[q]
    hits = [v for k, v in APPS.items() if k.replace(" ", "") == q.replace(" ", "")]
    return hits[0] if hits else None


class Reply(str):
    """A string that can also be awaited, so a fake hub method works whether brain awaits it or not."""
    def __await__(self):
        return asyncio.sleep(0, result=self).__await__()


class FakeAgents:
    def snapshot(self):
        return {"sessions": [], "apps": []}


class FakeHub:
    """Records every hub call brain makes; returns '<name> ok'."""
    def __init__(self):
        self.calls: list[tuple] = []
        self.now_playing = None          # media state unknown -> play/pause keys are pressed blind
        self.agents = FakeAgents()
        self.webcam_on = False
        self.quota = None

    def brain_context(self) -> str:
        return ""

    async def has_sound_named(self, name: str) -> bool:
        """Safi's sounds on the fake PC: "has has", "bye bye" (the real check is soundboard.find_by_name)."""
        self.calls.append(("has_sound_named", (name,), {}))
        return name.replace(" ", "") in ("hashas", "byebye")

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)

        def call(*args, **kwargs):
            self.calls.append((name, args, kwargs))
            return Reply(f"{name} ok")
        return call


PC_EFFECTS = ("open_app", "close_app", "open_path", "open_in_code", "reveal_path", "open_url", "web_search", "set_volume", "lock_pc")


@pytest.fixture(autouse=True)
def no_real_pc(monkeypatch, tmp_path_factory):
    """Every test: nothing really happens on the PC. Before this (2026-11-21/22) the brain's quick path pressed
    real keys during the tests: Win+Shift+S opened the snipping tool, Alt+F4 / Ctrl+W closed the user's programs,
    Win+D hid everything. Keys still go through hotkey()'s real parsing; only the final press is recorded."""
    pressed: list[tuple[int, int]] = []
    monkeypatch.setattr(actions, "_keybd", lambda vk, flags: pressed.append((vk, flags)))
    monkeypatch.setattr(actions, "_send_input", lambda inputs: pressed.append(("text", len(inputs))))
    for name in PC_EFFECTS:
        fake = (lambda n: lambda *a, **k: f"(test) {n} skipped")(name)
        monkeypatch.setattr(actions, name, fake)
        if name in actions.ACTIONS:             # reveal_path is not a button action, only a PC effect
            monkeypatch.setitem(actions.ACTIONS, name, fake)
    monkeypatch.setattr(actions, "pc_power", lambda *a, **k: True)
    # /admin → PC → System tools (pctools.py, 2026-12-07): never a real End task, priority change or delete
    monkeypatch.setattr(actions, "end_processes", lambda pids: (len(pids), 0))
    monkeypatch.setattr(actions, "set_priority", lambda pids, low: len(pids))
    monkeypatch.setattr(actions, "delete_paths", lambda paths: (0, 0))
    monkeypatch.setattr(actions, "empty_recycle_bin", lambda: True)
    monkeypatch.setattr(actions, "pc_power_abort", lambda *a, **k: True)
    monkeypatch.setattr(brain.Brain, "start_bionic", lambda self: False)
    # ...and never the real Bionic (2026-12-05: a learning test got a real answer from the loaded local model):
    # tests that want a local model fake these (or _stream_round) themselves
    monkeypatch.setattr(brain.Brain, "_lm_port_open", staticmethod(lambda: False))

    async def no_lm_state(self):
        return {"server": False, "loaded": False}
    monkeypatch.setattr(brain.Brain, "_lm_state", no_lm_state)
    # never the real Groq key (no cloud calls, no rate limit used): tests that need Groq fake its answers
    monkeypatch.setattr(groq, "KEY_FILE", HUB / "tests" / "no-such-groq.key")
    monkeypatch.setattr(groq, "_busy", {})
    # never the real Gemini key: Talks with Gemini Live stays off and nothing goes to Google
    monkeypatch.setattr(gemini_live, "KEY_FILE", HUB / "tests" / "no-such-gemini.key")
    # the 2026-11-26 tools: the user's real clipboard, and real `claude -p` calls (web lookup, ask Claude)
    clip = {"text": "(test clipboard)"}
    monkeypatch.setattr(assist, "read_clipboard", lambda limit=4000: "Clipboard text: " + clip["text"])
    monkeypatch.setattr(assist, "copy_to_clipboard", lambda text: (clip.update(text=text), "Copied to the clipboard.")[1])

    async def no_claude(self, prompt, model="haiku", web=False, timeout=60, tool="", stdin=False):
        return f"(test) claude {model}{' web' if web else ''}{' ' + tool if tool else ''} answer"
    monkeypatch.setattr(brain.Brain, "_claude_once", no_claude)

    async def no_codex(self, prompt, image, timeout=60):
        return "(test) codex answer"
    monkeypatch.setattr(brain.Brain, "_codex_once", no_codex)

    async def no_eyes(self, path, text):
        return "(test) claude eyes answer"
    monkeypatch.setattr(brain.Brain, "_see_claude", no_eyes)

    async def no_local_eyes(self, path, text, speak=None):
        return "(test) local eyes answer"
    monkeypatch.setattr(brain.Brain, "_see_local", no_local_eyes)

    async def no_local_text(self, prompt, speak=None, max_tokens=400, quiet=False):
        return "(test) local text answer"
    monkeypatch.setattr(brain.Brain, "_text_local", no_local_text)
    monkeypatch.setattr(brain.Brain, "warm_eyes", lambda self: None)     # never a real kept-open Claude in tests
    # ...and never a screenshot of the user's real screen
    monkeypatch.setattr(screen, "SEEN_DIR", tmp_path_factory.mktemp("seen"))     # chat copies: never the real folder
    # the Me folder (2026-12-08): never the real sanad/me, and the scan reads an empty fake projects folder
    monkeypatch.setattr(me, "DIR", tmp_path_factory.mktemp("me"))
    monkeypatch.setattr(me, "BACKUP_DIR", tmp_path_factory.mktemp("me_backups"))
    monkeypatch.setattr(me, "PROJECTS_DIR", tmp_path_factory.mktemp("projects"))
    monkeypatch.setattr(me, "_last_scan", {"ts": 0.0, "projects": [], "skills": []})
    from aitools import aiskills
    skills_root = tmp_path_factory.mktemp('ai-skills')
    for name in ('design', 'graphify'):
        folder = skills_root / 'codex' / name
        folder.mkdir(parents=True)
        (folder / 'SKILL.md').write_text(f'---\nname: {name}\ndescription: Example {name} instructions.\n---\nTest skill.',
                                       encoding='utf-8')
    (skills_root / 'claude').mkdir()
    monkeypatch.setattr(aiskills, 'ROOTS', lambda: [
        dict(id='codex', label='Codex', agent='codex', path=skills_root / 'codex', project=False, install=True),
        dict(id='claude:default', label='Claude (default)', agent='claude', path=skills_root / 'claude',
             project=False, install=True)])
    monkeypatch.setattr(aiskills, '_cache', None)
    monkeypatch.setattr(journal, "FILE", tmp_path_factory.mktemp("journal") / "journal.jsonl")   # never the real diary
    from drive import share                       # the shelf lives in Drive's folder now: never the real share.json / folders
    sh = tmp_path_factory.mktemp("share")
    monkeypatch.setattr(share, "SHARE_DIR", sh / "drive")
    monkeypatch.setattr(share, "OLD_SHARE_DIR", sh / "old")
    monkeypatch.setattr(share, "INDEX", sh / "share.json")
    from jarvis import pocket_chat                 # Sanad Pocket → Jarvis chat (2026-12-08): never the real thread or photos
    pc = tmp_path_factory.mktemp("pocket_chat")
    monkeypatch.setattr(pocket_chat, "FILE", pc / "pocket_chat.json")
    monkeypatch.setattr(pocket_chat, "DIR", pc / "chats")

    monkeypatch.setattr(screen, "capture", lambda region="full": (
        str(screen.SHOT_DIR / "test-not-written.png"), screen.SPOKEN.get(region, "the screen"), region == "mouse"))
    # the mouse (2026-11-26): never really moved or clicked; a blank fake screen, the pointer at (500, 400)
    monkeypatch.setattr(actions, "_mouse", lambda x, y, button="left", clicks=1: pressed.append(("mouse", x, y,
                                                                                                    button, clicks)))
    from PIL import Image
    monkeypatch.setattr(screen, "grab_plain", lambda region="full": (Image.new("RGB", (2560, 1440)), (0, 0, 2560, 1440)))
    monkeypatch.setattr(screen, "pointer_place", lambda: ((500, 400), "near the top left of the screen"))
    # Sanad Remote (remote_view.py, 2026-12-04): never a screenshot of the real screen, never the real mouse, never
    # the real password or signed-in devices file; a fake 2560x1440 monitor with the pointer at (500, 400)
    rd = tmp_path_factory.mktemp("remote")
    monkeypatch.setattr(remote_view, "KEY_FILE", rd / "remote.key")
    monkeypatch.setattr(actions, "_pointer", lambda op, x=None, y=None, data=0: pressed.append(("pointer", op, x, y,
                                                                                                 data)))
    monkeypatch.setattr(remote_view, "_grab", lambda box: Image.new("RGB", (box[2] - box[0], box[3] - box[1])))
    monkeypatch.setattr(remote_view, "_monitors", lambda: [(0, 0, 2560, 1440)])
    monkeypatch.setattr(remote_view, "_cursor", lambda: (500, 400))
    monkeypatch.setattr(remote_view, "DEVICES_FILE", rd / "remote_devices.json")
    monkeypatch.setattr(remote_view, "sessions", {})
    monkeypatch.setattr(remote_view, "_fails", [])
    # PC sound (pcaudio.py; the panel's "sound on the phone" and Sanad Remote's Sound button): never the real
    # loopback capture, never the real PC mute
    from phone import pcaudio
    monkeypatch.setattr(pcaudio.PCAudio, "_open", lambda self: (setattr(self, "_stream", "fake"),
                                                                 pressed.append(("audio", "open"))))
    monkeypatch.setattr(pcaudio.PCAudio, "_close", lambda self: (setattr(self, "_stream", None),
                                                                  pressed.append(("audio", "close"))))
    monkeypatch.setattr(pcaudio, "_mute", lambda on: pressed.append(("mute", on)) and False)
    monkeypatch.setattr(pcaudio, "FLAG", tmp_path_factory.mktemp("pcaudio") / "pcaudio_muted.flag")
    # the phone's storage in Drives / "how much free space" (pcstats.phone_disks): never the real phone over adb
    from pc import pcstats
    monkeypatch.setattr(pcstats, "phone_disks", lambda max_age=60: [])
    # GitHub (github_sync.py): never the real git (a test must not commit, pull or push the real repo) or a build
    import github_sync
    monkeypatch.setattr(github_sync, "_git", lambda *a, **k: (pressed.append(("git",) + a), (1, "git is off in tests"))[1])
    monkeypatch.setattr(github_sync, "_run", lambda cmd, **k: (pressed.append(("run", cmd[-1])), (1, "off in tests"))[1])
    monkeypatch.setattr(github_sync, "_run_tests", lambda **k: (pressed.append(("tests",)), (True, "faked"))[1])
    # your GitHub account (github_account.py): never the real saved token, the env variable or api.github.com
    from jarvis import github_account

    def no_github(path, tok):
        raise github_account.GitHubError("GitHub is off in tests.")
    monkeypatch.setattr(github_account, "_get", no_github)
    monkeypatch.setattr(github_account, "LOGIN_FILE", tmp_path_factory.mktemp("github") / "github_login.dat")
    monkeypatch.delenv(github_account.ENV, raising=False)
    monkeypatch.setattr(github_account, "_state", {**github_account._state, "ok": False, "login": "", "repos": None,
                                                   "checked": 0.0, "error": ""})
    # Setup page (setup_guide.py) + updates (updates.py): no downloads, no installers, no Startup shortcut, no GitHub
    from jarvis import providers
    from aitools import agent_registry
    monkeypatch.setattr(providers, "PROVIDER_DIR", tmp_path_factory.mktemp("private-providers"))
    from jarvis import models            # the AI models page's "Today" counts: never the real model_usage.json
    monkeypatch.setattr(models, "USAGE_FILE", tmp_path_factory.mktemp("model-usage") / "model_usage.json")
    monkeypatch.setattr(models, "_usage", None)
    monkeypatch.setattr(agent_registry, "_run", lambda cmd: pressed.append(("connect", cmd[-1])))
    monkeypatch.setattr(agent_registry, "_merge", lambda path, change: pressed.append(("agent-config", path.name)))
    import setup_guide
    import updates
    monkeypatch.setattr(setup_guide, "_run", lambda cmd, **k: (pressed.append(("setup", cmd[-1])), 0)[1])
    monkeypatch.setattr(setup_guide, "_download", lambda url, target: pressed.append(("download", url)))
    # Windows Firewall (net/firewall.py): never read or change the real rules, never a UAC prompt
    from net import firewall
    monkeypatch.setattr(firewall, "_ps", lambda script, **k: (pressed.append(("firewall", script[:40])), 0, "")[1:])
    monkeypatch.setattr(firewall, "_cache", {"at": 0.0, "value": None})
    monkeypatch.setattr(updates, "_fetch", lambda: {"tag_name": "v0.0.0", "assets": []})
    monkeypatch.setattr(updates, "_download", lambda url, target: pressed.append(("download", url)))
    monkeypatch.setattr(updates, "_launch", lambda exe: pressed.append(("launch", str(exe))))

    async def no_image_eyes(self, img, text, max_tokens=120):
        if "bbox_2d" in text:                    # found, in the middle of the image
            return '[{"bbox_2d": [490, 490, 510, 510], "label": "it"}]'
        return "Test button"
    monkeypatch.setattr(brain.Brain, "_ask_image", no_image_eyes)
    monkeypatch.setattr(brain.Brain, "_show_click", lambda self, img, pt, where: _nothing())
    return pressed


async def _nothing():
    return None


@pytest.fixture
def jarvis(tmp_path, monkeypatch):
    monkeypatch.setattr(tasklist, "DB", tmp_path / "tasks.sqlite3")
    monkeypatch.setattr(reminders, "FILE", tmp_path / "reminders.json")
    monkeypatch.setattr(actions, "find_app", fake_find_app)
    hub = FakeHub()
    b = brain.Brain(hub)
    tools: list[tuple[str, dict]] = []

    async def call_tool(name, args):
        tools.append((name, dict(args)))
        if name in ("open_app", "close_app"):
            return f"{'Opened' if name == 'open_app' else 'Closed'} {args.get('name', '?').title()}."
        return "ok"
    monkeypatch.setattr(b, "call_tool", call_tool)
    b.tools, b.fake_hub = tools, hub
    return b


async def ask(b, said: str):
    """What the hub does with a transcript before the LLM: built-in corrections, then the quick path.
    Returns (reply or None = goes to the LLM, [tool names], [hub method names])."""
    b.tools.clear()
    b.fake_hub.calls.clear()
    reply = await b.quick(brain.fix_heard(said))
    return reply, [t[0] for t in b.tools], [c[0] for c in b.fake_hub.calls]
