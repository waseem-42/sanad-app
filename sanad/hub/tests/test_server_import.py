"""`import server` has no side effects (review step 3.1, 2026-12-10); server.init() (main.py, at startup) does them.

Importing server.py used to redirect stdout, open hub.log, read settings.json + history.json, configure the router /
learn / journal / tts / kiosk / prayer and make sanad/adhan/. Now all of that is in server.init(). Checked in a fresh
Python (this test process has already imported server): an audit hook REFUSES every forbidden open / process start,
so even a regression can't touch the running hub's real log or start adb. Then init() runs with every file it uses
pointed at a temp folder."""
import json
import subprocess
import sys
from pathlib import Path

HUB = Path(__file__).resolve().parents[1]

CHILD = r'''
import json, os, sys, threading
from pathlib import Path
os.environ.pop("SANAD_TESTS", None)        # the real start path: init() would open logs/hub.log
sys.path.insert(0, os.getcwd())
import config
FORBIDDEN = [str(p).lower() for p in (config.LOG_DIR / "hub.log", config.LOG_DIR / "console.log",
                                      config.SETTINGS_FILE, config.HISTORY_FILE, config.ADHAN_DIR)]
bad, armed = [], [True]


def hook(event, args):
    if not armed[0]:
        return
    if event == "open" and isinstance(args[0], (str, bytes, os.PathLike)):
        p = os.fsdecode(args[0]).lower()
        if any(p.startswith(f) for f in FORBIDDEN):
            bad.append(("open", p))
            raise PermissionError("import server must not open " + p)
    elif event in ("subprocess.Popen", "os.system", "os.startfile", "os.mkdir") and (
            event != "os.mkdir" or os.fsdecode(args[0]).lower().startswith(FORBIDDEN[-1])):
        bad.append((event, str(args)[:120]))
        raise PermissionError("import server must not run " + event)


sys.addaudithook(hook)
started = []
_start = threading.Thread.start
threading.Thread.start = lambda self: started.append(self.name) or _start(self)
stdout = sys.stdout
import logging
import server
armed[0] = False
threading.Thread.start = _start
out = {"bad": bad, "threads": started, "root_handlers": len(logging.getLogger().handlers),
       "stdout_same": sys.stdout is stdout, "defaults": server.settings == server.default_settings(),
       "history": len(server.ui.history), "ready": server._ready}

# init(): the startup path, with every file pointed at a temp folder
tmp = Path(sys.argv[1])
(tmp / "logs").mkdir()
(tmp / "settings.json").write_text(json.dumps({"talk_mode": "type", "phone": {"brightness": 77},
                                               "quota": {"enabled": True}}), encoding="utf-8")
(tmp / "history.json").write_text(json.dumps([{"type": "reply", "text": "hi"}, {"type": "junk"}]), encoding="utf-8")
server.LOG_DIR, server.SETTINGS_FILE, server.HISTORY_FILE = tmp / "logs", tmp / "settings.json", tmp / "history.json"
server.ADHAN_DIR = tmp / "adhan"
held = server.settings
server.init()
server.init()                              # twice = once
logging.getLogger("hub").info("init ok")
for h in logging.getLogger().handlers:
    h.flush()
from phone import kiosk
from jarvis import tts
out.update(same_dict=server.settings is held, talk_mode=server.settings["talk_mode"], voice=server.voice.enabled,
           quota=server.quota.enabled, brightness=kiosk.BRIGHTNESS, tts_same=tts.config is server.settings["tts"],
           history_after=[i["text"] for i in server.ui.history], adhan=server.ADHAN_DIR.is_dir(),
           log="init ok" in (tmp / "logs" / "hub.log").read_text(encoding="utf-8"), ready=server._ready,
           handlers_after=len(logging.getLogger().handlers))
print("RESULT " + json.dumps(out))
sys.stdout.flush()
logging.shutdown()
os._exit(0)                                # skip interpreter teardown (the hub's modules hold nothing to close)
'''


def test_import_server_has_no_side_effects_and_init_does_them(tmp_path):
    r = subprocess.run([sys.executable, "-c", CHILD, str(tmp_path)], cwd=HUB, capture_output=True, text=True,
                       timeout=180, encoding="utf-8", errors="replace")
    line = next((x for x in r.stdout.splitlines() if x.startswith("RESULT ")), None)
    assert line, r.stdout[-2000:] + r.stderr[-4000:]
    out = json.loads(line[7:])
    # import: nothing opened, run or started, logging and stdout untouched, settings = the defaults
    assert out["bad"] == [] and out["threads"] == []
    assert out["root_handlers"] == 0 and out["stdout_same"]
    assert out["defaults"] and out["history"] == 0
    # init(): what the import used to do, once
    assert out["ready"] and out["handlers_after"] == 2 and out["log"]
    assert out["same_dict"] and out["talk_mode"] == "type" and out["voice"] is False and out["quota"] is True
    assert out["brightness"] == 77 and out["tts_same"]
    assert out["history_after"] == ["hi"] and out["adhan"]


def test_startup_calls_init():
    main = (HUB / "main.py").read_text(encoding="utf-8")
    assert "server.init()" in main and main.index("server.init()") < main.index("uvicorn.run(")
    src = (HUB / "server.py").read_text(encoding="utf-8")
    life = src[src.index("async def lifespan("):]
    assert "    init()" in life[:400]
