"""Set up Sanad: the first-run checklist (2026-12-05, user: "make sure when anyone uses the exe he can set up the app
with every aspect they need").

/admin → Home → Setup (#setup) shows every step with a live state (done / to do / optional), what to do, and a
button that does it or opens the right page. It opens by itself until the required steps are done (Sanad-Setup.exe
opens the window on it). Jarvis: tool `setup_guide` ("what's left to set up").

steps(facts, settings) is pure (tests feed it facts); gather() reads this PC. Actions (POST /api/admin/setup/<do>):
groq_key / gemini_key (write-only: keys are never sent back), voices / ffmpeg (downloads in the background), autostart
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
VOICE_GROUP = "Voice assistant (Jarvis)"
EXTRAS_GROUP = "Extras"
# Measured from the four downloaded model files: 416,952,964 bytes in total.
VOICES_MB = 417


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

    def add(id, title, required, done, text, how=(), go="", action=None, warn="", links=(), apk=False):
        group = "First steps" if required else VOICE_GROUP if id in ("brain", "mic", "voices", "ffmpeg") else EXTRAS_GROUP
        out.append({"id": id, "title": title, "required": required, "done": bool(done),
                    "group": group,
                    "skipped": id in skipped and not done, "text": text, "how": list(how), "go": go,
                    "action": action, "warn": warn, "links": list(links), "apk": bool(apk)})

    devices = f.get("devices") or []
    unauthorized = [s for s, st in devices if st == "unauthorized"]
    add("phone", "Plug in the desk phone", True, f.get("phone_linked"),
        "The old Android phone is Sanad's touch panel. Unlock the phone and tap Allow for USB debugging. "
        "Sanad ignores other phones: pick the desk phone in Phone. If the cable reads unknown, replug it. "
        "If the phone drops, Sanad reconnects by itself; no restart needed.",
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
        "Sanad shows its buttons and clock in the phone's Chrome. If USB permission is waiting, unlock the phone "
        "and tap Allow. Pick the desk phone in Phone if several are connected. Replug a cable read as unknown. "
        "Sanad reconnects by itself after a dropped connection; no restart needed.",
        how=["Press the button: Sanad opens Chrome on the phone and keeps the screen on.",
             "You can try the buttons without AI, microphone or camera permission. Allow those later if you use Jarvis or the webcam."],
        go="phone", action={"do": "open_panel", "label": "Open on the phone"} if f.get("phone_linked") else None)
    add("try_button", "Try a button", True, setup.get("button_tried"),
        "Tap Volume up on the desk phone and check that the PC volume changes. Any panel button completes this step. "
        "No AI setup is needed. You can edit the layout in Buttons.", go="buttons")
    brains = [n for n, ok in (("a local model", f.get("local_brain")), ("Groq", f.get("groq_ready")),
                              ("your custom provider", f.get("custom_brain")), ("Claude", f.get("claude_cli"))) if ok]
    add("brain", "Give Jarvis a brain", False, brains,
        ("Jarvis can think with " + " and ".join(brains) + "." if brains else
         "Jarvis needs an AI to understand you. Pick one (or more: the others are backups)."),
        how=["Local model: runs on this PC. Use LM Studio with a small model, server on port 1235.",
             "Groq: cloud AI; what you say is sent to Groq. Create a key at console.groq.com and paste it below.",
             "Claude: cloud AI through Claude Code. Install it and sign in (type claude once in a terminal).",
             "Custom provider: local or cloud, depending on the URL you choose. Jarvis → Settings → Brain → Add an API; test it, then Use."],
        go="voice", action={"do": "groq_key", "label": "Save Groq key", "input": "gsk_…"})
    mic = f.get("mic_source") or "phone"
    add("mic", "Pick Jarvis's microphone", False,
        f.get("pc_mic_ok") if mic == "pc" else f.get("panels"),
        f"Jarvis listens through the {'PC microphone' if mic == 'pc' else 'phone microphone'}. Say \"Hey Jarvis\" to try it.",
        how=["Phone mic: works once the panel is open and Chrome may use the microphone.",
             "PC mic: Jarvis → Settings → Hearing → Microphone → pick your PC microphone."],
        go="voice")
    missing = f.get("missing_voices", list(VOICES))
    add("voices", "Jarvis's voice", False, not missing,
        "Jarvis speaks with the Kokoro voice (Piper is the backup)." if not missing else
        f"{len(missing)} voice file(s) missing ({jobs.get('voices', 'not downloaded')}).",
        go="voice", action=None if not missing else {"do": "voices", "label": f"Download voices (~{VOICES_MB} MB)"})
    add("ffmpeg", "Sound and video tools (ffmpeg)", False, f.get("ffmpeg"),
        "Needed for the adhan, the webcam, phone audio and video previews." if not f.get("ffmpeg") else
        "ffmpeg is installed.",
        action=None if f.get("ffmpeg") else {"do": "ffmpeg", "label": "Download ffmpeg (~150 MB)"},
        warn=jobs.get("ffmpeg", "") if jobs.get("ffmpeg", "").startswith("failed") else "")
    add("autostart", "Start Sanad with Windows", False, f.get("autostart"),
        "The hub starts hidden when you sign in, so the panel and Jarvis are always ready.",
        action=None if f.get("autostart") else {"do": "autostart", "label": "Start with Windows"})
    prayer = settings.get("prayer") or {}
    add("prayer", "Prayer times location", False,
        "prayer" in confirmed or not prayer.get("enabled", True),
        f"Prayer times are for {prayer.get('city') or 'your coordinates'}. Pick your city, or turn them off.",
        go="prayer", action={"do": "prayer_ok", "label": f"{prayer.get('city') or 'This'} is right"})
    add("gemini", "Gemini Live voice", False, f.get("gemini_ready"),
        "Jarvis can talk through Google's Gemini Live: it hears you and answers in one of 30 natural voices, and "
        "still uses all his tools. What you say goes to Google." if not f.get("gemini_ready") else
        "The Gemini key is saved. Turn it on in Jarvis → Settings → Brain → Talks with.",
        how=["Create a free key at aistudio.google.com (Get API key) and paste it below.",
             "Then Jarvis → Settings → Brain → Talks with → Gemini Live, and pick a voice."],
        go="voice", action=None if f.get("gemini_ready") else
        {"do": "gemini_key", "label": "Save Gemini key", "input": "AIza… or AQ.…"})
    add("github", "Your GitHub account in the Brain", False, f.get("github_ready"),
        "Connect GitHub so the Brain knows your repos and Jarvis can answer about them." if not f.get("github_ready")
        else "GitHub is connected. Brain → GitHub shows your account, Check again and Disconnect.",
        how=["On github.com: Settings → Developer settings → Personal access tokens → Fine-grained tokens → "
             "Generate (an expiry, read-only Metadata).",
             "Paste it below or in Brain → GitHub. It's checked with GitHub, then kept encrypted on this PC."],
        go="brain", action=None if f.get("github_ready") else
        {"do": "github_token", "label": "Connect GitHub", "input": "github_pat_… or ghp_…"})
    add("pocket", "Sanad Pocket on your main phone", False, f.get("pocket_seen"),
        "Send files and notes between your phone and the PC, ask Jarvis, use the buttons and control the PC.",
        how=[f"On your main phone (same Wi-Fi), open {f.get('pocket_url') or 'http://<PC IP>:8765/pocket.apk'} "
             "and install it (allow installs from your browser).",
             "Open Sanad Pocket → Find my PC."],
        # the links + APK used to be a card on the Files page (moved here: Files Q&A, 2026-12-07); shown even when done
        links=f.get("pocket_links") or [], apk=f.get("pocket_apk"))
    add("remote", "Remote control password", False, f.get("remote_password"),
        "See and control this PC from your phone or a laptop. Set a password first.", go="remote")
    add("tailscale", "Use Sanad away from home", False, f.get("tailscale"),
        "Install Tailscale (tailscale.com) on this PC and your phone, signed in to the same account. Never "
        "port-forward 8765.", go="remote")
    add("hooks", "Connect your AI agents", False, f.get("hooks"),
        "Detected coding agents are listed under AI agents at the bottom of this page. Choose Connect activity for session updates or Add Sanad MCP for hub status.", go="")
    add("router", "Connect your router", False, (settings.get("router") or {}).get("address"),
        "Network detects your default gateway. Save another address if needed. Device and website controls need a supported Huawei router. Open ports uses UPnP.", go="network")
    add("webcam", "Phone camera as a webcam", False, f.get("obs"),
        "Install OBS Studio (it brings the virtual camera), then turn the webcam on in Phone → Webcam.", go="cam")
    return out


def summary(items: list[dict]) -> dict:
    req = [s for s in items if s["required"]]
    left = [s for s in req if not s["done"]]
    voice_left = [s for s in items if s.get("group") == VOICE_GROUP and not s["done"] and not s["skipped"]]
    next_step = next(iter(left or voice_left), None)
    return {"required": len(req), "required_done": len(req) - len(left), "complete": not left,
            "group": next_step["group"] if next_step else "", "next": next_step,
            "optional_left": [s["title"] for s in items if not s["required"] and not s["done"] and not s["skipped"]]}


def describe(items: list[dict]) -> str:
    """For Jarvis: what's left, in one short answer."""
    state = summary(items)
    step = state["next"]
    if state["complete"]:
        return ("Your phone panel is ready. " + (f"Optional next: {step['title']}. " if step else "") +
                "Jarvis and extras can be set up any time in Home, Setup.")
    return f"Next: {step['title']}. Open Sanad, Home, Setup for help."


def record_button_press(settings: dict, save, via: str = "phone") -> None:
    """Latch the first panel press in existing settings; voice/admin tests do not count.

    Call from routes_phone.run_button after its action returns, passing S.settings / S.save_settings.
    """
    if via != "phone" or (settings.get("setup") or {}).get("button_tried"):
        return
    settings.setdefault("setup", {})["button_tried"] = True
    save(settings)


# ------------------------------------------------------------------ actions
def save_groq_key(text: str) -> str:
    key = (text or "").strip()
    if not GROQ_KEY.fullmatch(key):
        raise ValueError("That doesn't look like a Groq key (it starts with gsk_).")
    GROQ_KEY_FILE.write_text(key + "\n", encoding="utf-8")
    log.info("Groq key saved")                      # never the key
    return "Groq key saved. Jarvis can use Groq now (Use on Groq in Jarvis → Settings → Brain)."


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
    if do == "gemini_key":
        import gemini_live
        return gemini_live.save_key(str(body.get("key") or ""))
    if do == "github_token":
        import github_account
        try:
            return (await asyncio.to_thread(github_account.connect, str(body.get("key") or "")))["text"]
        except github_account.GitHubError as e:
            raise ValueError(str(e)) from None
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
