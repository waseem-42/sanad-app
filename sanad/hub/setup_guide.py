"""Set up Sanad: the first-run checklist (2026-12-05, user: "make sure when anyone uses the exe he can set up the app
with every aspect they need").

/admin → Home → Setup (#setup) shows every step with a live state (done / to do / optional), what to do, and a
button that does it or opens the right page. It opens by itself until the required steps are done (Sanad-Setup.exe
opens the window on it). Jarvis: tool `setup_guide` ("what's left to set up").

steps(facts, settings) is pure (tests feed it facts); gather() reads this PC. Actions (POST /api/admin/setup/<do>):
groq_key (write-only: the key is never sent back), voices / ffmpeg (downloads in the background), autostart
(install_autostart.ps1), hooks (install_hooks.py: Claude Code / Codex status + phone approvals), prayer_ok, skip,
unskip, finish. Real side effects go through _run / _download (tests replace them: conftest.no_real_pc)."""
import asyncio
import logging
import re
import shutil
import subprocess
import sys
import threading
import zipfile
from pathlib import Path

import config
from config import APP_DIR, CREATE_NO_WINDOW, GROQ_KEY_FILE, MODELS_DIR, REPO_DIR

log = logging.getLogger("setup")
TOOLS_DIR = REPO_DIR / "tools"                # installed: %LOCALAPPDATA%\Programs\Sanad\tools (uv, ffmpeg)
VOICES = {
    "kokoro-v1.0.onnx": "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/kokoro-v1.0.onnx",
    "voices-v1.0.bin": "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/voices-v1.0.bin",
    "en_US-lessac-medium.onnx": "https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_US/lessac/medium/en_US-lessac-medium.onnx",
    "en_US-lessac-medium.onnx.json": "https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_US/lessac/medium/en_US-lessac-medium.onnx.json",
}
FFMPEG_URL = "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-gpl.zip"
GROQ_KEY = re.compile(r"gsk_[A-Za-z0-9]{20,200}")
jobs: dict[str, str] = {}                    # "voices" / "ffmpeg" -> "running" | "done" | "failed: ..."


# ------------------------------------------------------------------ what this PC has
def missing_voices() -> list[str]:
    return [n for n in VOICES if not (MODELS_DIR / n).is_file() or (MODELS_DIR / n).stat().st_size == 0]


def ffmpeg_path() -> str:
    return shutil.which("ffmpeg") or ""


def autostart_on() -> bool:
    import os
    startup = Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"
    return (startup / "Sanad.lnk").exists()


def hooks_on() -> bool:
    """Sanad's status hook is in at least one Claude Code / Codex config."""
    for p in [Path.home() / ".codex" / "hooks.json", *(d / "settings.json" for d in config.CLAUDE_PROFILES.values())]:
        try:
            if "/api/agent-event" in p.read_text(encoding="utf-8"):
                return True
        except OSError:
            continue
    return False


def obs_installed() -> bool:
    import os
    return any(Path(os.environ.get(v, ""), "obs-studio", "bin", "64bit", "obs64.exe").exists()
               for v in ("ProgramFiles", "ProgramFiles(x86)"))


# ------------------------------------------------------------------ the checklist
def steps(f: dict, settings: dict) -> list[dict]:
    """Every step, in order. f = facts (gather()); settings = the hub's settings."""
    setup = settings.get("setup") or {}
    skipped, confirmed = set(setup.get("skipped") or []), set(setup.get("confirmed") or [])
    out = []

    def add(id, title, required, done, text, how=(), go="", action=None, warn=""):
        out.append({"id": id, "title": title, "required": required, "done": bool(done),
                    "skipped": id in skipped and not done, "text": text, "how": list(how), "go": go,
                    "action": action, "warn": warn})

    devices = f.get("devices") or []
    unauthorized = [s for s, st in devices if st == "unauthorized"]
    add("phone", "Plug in the desk phone", True, f.get("phone_linked"),
        "The old Android phone is Sanad's touch panel. It stays on its USB cable next to the PC.",
        how=["On the phone: Settings → About phone → Software information → tap Build number 7 times.",
             "Settings → Developer options → turn on USB debugging (and Stay awake, if it's there).",
             "Plug it into this PC, unlock it and press Allow on \"Allow USB debugging?\" (tick Always allow)."],
        go="phone",
        warn=("adb (Android platform-tools) isn't installed: run Sanad-Setup.exe again, or install Android "
              "platform-tools to %LOCALAPPDATA%\\Android\\Sdk\\platform-tools." if not f.get("adb") else
              "The phone is waiting: unlock it and press Allow on the USB debugging prompt." if unauthorized else
              "Another phone is plugged in: pick the desk phone on the Phone page." if devices and not f.get("phone_linked")
              else ""))
    add("panel", "Open the panel on the phone", True, f.get("panels"),
        "Sanad shows its buttons, clock and Jarvis on the phone's Chrome, full screen.",
        how=["Press the button: Sanad opens Chrome on the phone and keeps the screen on.",
             "Chrome asks for the microphone (and camera): press Allow, so Jarvis can hear you."],
        go="phone", action={"do": "open_panel", "label": "Open on the phone"} if f.get("phone_linked") else None)
    brains = [n for n, ok in (("a local model", f.get("local_brain")), ("Groq", f.get("groq_ready")),
                              ("your custom provider", f.get("custom_brain")), ("Claude", f.get("claude_cli"))) if ok]
    add("brain", "Give Jarvis a brain", True, brains,
        ("Jarvis can think with " + " and ".join(brains) + "." if brains else
         "Jarvis needs an AI to understand you. Pick one (or more: the others are backups)."),
        how=["Free and fast: make a key at console.groq.com (API Keys → Create) and paste it below.",
             "Custom API: Jarvis → Brain → Custom AI providers. Enter the base URL, model ID and optional key, then test and select it.",
             "Free and private: LM Studio with a small model (e.g. Qwen 3.5 4B), server on port 1235.",
             "Claude: install Claude Code and sign in (then type claude once in a terminal)."],
        go="voice", action={"do": "groq_key", "label": "Save Groq key", "input": "gsk_…"})
    mic = f.get("mic_source") or "phone"
    add("mic", "Pick Jarvis's microphone", True,
        f.get("pc_mic_ok") if mic == "pc" else f.get("panels"),
        f"Jarvis listens through the {'PC microphone' if mic == 'pc' else 'phone microphone'}. Say \"Hey Jarvis\" to try it.",
        how=["Phone mic: works once the panel is open and Chrome may use the microphone.",
             "PC mic: Jarvis → Talk & settings → Voice → Microphone → pick your PC microphone."],
        go="voice")
    missing = f.get("missing_voices", list(VOICES))
    add("voices", "Jarvis's voice", True, not missing,
        "Jarvis speaks with the Kokoro voice (Piper is the backup)." if not missing else
        f"{len(missing)} voice file(s) missing ({jobs.get('voices', 'not downloaded')}).",
        go="voice", action=None if not missing else {"do": "voices", "label": "Download voices (~400 MB)"})
    add("ffmpeg", "Sound and video tools (ffmpeg)", True, f.get("ffmpeg"),
        "Needed for the adhan, the webcam, phone audio and video previews." if not f.get("ffmpeg") else
        "ffmpeg is installed.",
        action=None if f.get("ffmpeg") else {"do": "ffmpeg", "label": "Download ffmpeg (~150 MB)"},
        warn=jobs.get("ffmpeg", "") if jobs.get("ffmpeg", "").startswith("failed") else "")
    add("autostart", "Start Sanad with Windows", True, f.get("autostart"),
        "The hub starts hidden when you sign in, so the panel and Jarvis are always ready.",
        action=None if f.get("autostart") else {"do": "autostart", "label": "Start with Windows"})
    prayer = settings.get("prayer") or {}
    add("prayer", "Prayer times location", False,
        "prayer" in confirmed or not prayer.get("enabled", True),
        f"Prayer times are for {prayer.get('city') or 'your coordinates'}. Pick your city, or turn them off.",
        go="prayer", action={"do": "prayer_ok", "label": f"{prayer.get('city') or 'This'} is right"})
    add("pocket", "Sanad Pocket on your main phone", False, f.get("pocket_seen"),
        "Send files and notes between your phone and the PC, ask Jarvis, use the buttons and control the PC.",
        how=[f"On your main phone (same Wi-Fi), open {f.get('pocket_url') or 'http://<PC IP>:8765/pocket.apk'} "
             "and install it (allow installs from your browser).",
             "Open Sanad Pocket → Find my PC."], go="share")
    add("remote", "Remote control password", False, f.get("remote_password"),
        "See and control this PC from your phone or a laptop. Set a password first.", go="remote")
    add("tailscale", "Use Sanad away from home", False, f.get("tailscale"),
        "Install Tailscale (tailscale.com) on this PC and your phone, signed in to the same account. Never "
        "port-forward 8765.", go="remote")
    add("hooks", "Connect your AI agents", False, f.get("hooks"),
        "Open Skills & MCP to see detected coding agents. Choose Connect activity for session updates or Add Sanad MCP for hub status.", go="skills")
    add("router", "Connect your router", False, (settings.get("router") or {}).get("address"),
        "Network detects your default gateway. Save another address if needed. Device and website controls need a supported Huawei router. Open ports uses UPnP.", go="network")
    add("webcam", "Phone camera as a webcam", False, f.get("obs"),
        "Install OBS Studio (it brings the virtual camera), then turn the webcam on in Phone → Webcam.", go="cam")
    return out


def summary(items: list[dict]) -> dict:
    req = [s for s in items if s["required"]]
    left = [s for s in req if not s["done"]]
    return {"required": len(req), "required_done": len(req) - len(left), "complete": not left,
            "optional_left": [s["title"] for s in items if not s["required"] and not s["done"] and not s["skipped"]]}


def describe(items: list[dict]) -> str:
    """For Jarvis: what's left, in one short answer."""
    left = [s["title"] for s in items if s["required"] and not s["done"]]
    opt = summary(items)["optional_left"]
    if not left:
        return ("Sanad is fully set up." + (f" Optional: {', '.join(opt[:3]).lower()}." if opt else "") +
                " The Setup page in Sanad has the details.")
    return f"{len(left)} step{'s' if len(left) > 1 else ''} left: {', '.join(left).lower()}. Open Sanad, Home, Setup."


# ------------------------------------------------------------------ actions
def save_groq_key(text: str) -> str:
    key = (text or "").strip()
    if not GROQ_KEY.fullmatch(key):
        raise ValueError("That doesn't look like a Groq key (it starts with gsk_).")
    GROQ_KEY_FILE.write_text(key + "\n", encoding="utf-8")
    log.info("Groq key saved")                      # never the key
    return "Groq key saved. Jarvis can use Groq now (pick it in Jarvis → Brain)."


def _download(url: str, target: Path) -> None:
    """One file (stream to .part, then rename). Replaced in tests."""
    import httpx
    part = target.with_name(target.name + ".part")
    target.parent.mkdir(parents=True, exist_ok=True)
    with httpx.stream("GET", url, follow_redirects=True, timeout=60, headers={"User-Agent": "Sanad"}) as r:
        r.raise_for_status()
        with part.open("wb") as fh:
            for chunk in r.iter_bytes(1 << 20):
                fh.write(chunk)
    part.replace(target)


def _run(cmd: list[str], timeout: float = 300) -> int:
    """A setup program (install_autostart.ps1, install_hooks.py). Replaced in tests."""
    try:
        return subprocess.run(cmd, cwd=APP_DIR, capture_output=True, timeout=timeout,
                              creationflags=CREATE_NO_WINDOW).returncode
    except (OSError, subprocess.TimeoutExpired) as e:
        log.warning("setup step failed: %s", e)
        return 1


def _job(name: str, fn) -> str:
    if jobs.get(name) == "running":
        return "Already downloading."

    def work():
        jobs[name] = "running"
        try:
            fn()
            jobs[name] = "done"
        except Exception as e:                   # network, disk
            log.warning("%s download failed: %s", name, e)
            jobs[name] = f"failed: {e}"[:200]
    threading.Thread(target=work, daemon=True, name="setup-" + name).start()
    return "Downloading in the background: this page shows when it's done."


def download_voices() -> str:
    return _job("voices", lambda: [_download(VOICES[n], MODELS_DIR / n) for n in missing_voices()])


def download_ffmpeg() -> str:
    def work():
        zpath = TOOLS_DIR / "ffmpeg.zip"
        _download(FFMPEG_URL, zpath)
        dest = TOOLS_DIR / "ffmpeg"
        dest.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(zpath) as z:
            for name in z.namelist():
                if re.search(r"/bin/(ffmpeg|ffprobe)\.exe$", name):
                    (dest / Path(name).name).write_bytes(z.read(name))
        zpath.unlink(missing_ok=True)
        config.add_tools_to_path()
    return _job("ffmpeg", work)


def turn_on_autostart() -> str:
    ps = Path(subprocess.os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    code = _run([str(ps), "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(APP_DIR / "install_autostart.ps1")])
    return "Sanad starts with Windows now." if code == 0 else "Couldn't add the startup shortcut (see the hub log)."


def connect_hooks() -> str:
    code = _run([sys.executable, str(APP_DIR / "install_hooks.py")])
    return ("Connected: Claude Code and Codex sessions show on the panel (restart open sessions)." if code == 0
            else "Couldn't add the hooks (see the hub log).")


async def act(do: str, body: dict, settings: dict, save) -> str:
    """One Setup button. save(settings) stores settings."""
    setup = settings.setdefault("setup", {})
    if do == "groq_key":
        return save_groq_key(str(body.get("key") or ""))
    if do == "voices":
        return download_voices()
    if do == "ffmpeg":
        return download_ffmpeg()
    if do == "autostart":
        return await asyncio.to_thread(turn_on_autostart)
    if do == "hooks":
        return await asyncio.to_thread(connect_hooks)
    if do in ("prayer_ok", "skip", "unskip", "finish"):
        if do == "prayer_ok":
            setup["confirmed"] = sorted(set(setup.get("confirmed") or []) | {"prayer"})
        elif do == "finish":
            setup["done"] = True
        else:
            sid = str(body.get("id") or "")
            s = set(setup.get("skipped") or [])
            s = s | {sid} if do == "skip" else s - {sid}
            setup["skipped"] = sorted(x for x in s if x)
        save(settings)
        return {"prayer_ok": "Saved.", "finish": "Setup closed. It's always in Home → Setup.",
                "skip": "Skipped.", "unskip": "Back on the list."}[do]
    raise ValueError(f"Unknown setup step: {do}")
