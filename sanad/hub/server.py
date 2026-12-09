"""Sanad (سند) hub core: settings, UIHub, PC sound, background loops, app + middleware. Endpoints live in
routes_phone.py / routes_admin.py / routes_net.py (split out 2026-11-22); main.py only starts it.
Serves the phone UI and connects buttons, AI status, voice assistant and webcam mode.

Map of this file, top to bottom (search for the names):
- logging + settings: DEFAULT_SETTINGS (every key commented; the settings schema), load_settings / save_settings,
  load_history (the /admin conversation, config.HISTORY_FILE)
- PC sound: _Clip, pc_play / pc_stop (the ONLY way to play on the PC, never sd.play), output devices, adhan files,
  chime, voice_volume, play_on_pc
- phrase helpers: norm_phrase, apply_corrections, button_for_phrase, apply_vocab (Whisper words)
- class UIHub: the phone/admin broadcast hub (send_all, say/speak, heard -> brain, night, dictation, power, timers,
  status_report...); `ui` is the one instance
- callbacks + background loops: approvals, learn_loop, quota, media, pcaudio_watch_loop, soundboard, special_action
  (hub-only button actions), onair_loop, discord_loop, apply_brain, mic source, phone link (open_panel,
  on_link_change), power, night_loop, mic_watch_loop, screen_keep_loop, idle_unload_loop, pc_stats_loop, pc_alert_loop,
  deck states + deck_loop, prayer_loop, reminders_loop
- lifespan (starts every loop, tray, phone link), `app`, middleware: RevalidateUIFiles, LanOnly, SameOriginOnly
- the two pages served here: /pocket and / (the phone panel); every other endpoint is in routes_*.py
Route modules reach this core as `S.<name>` (`import server as S`). Importing it opens hub.log, audio and adb:
tests never import it (pre-brain rules live in phrases.py)."""
import asyncio
import base64
import io
import ipaddress
import itertools
import json
import math
import logging
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import wave
from collections import deque
from contextlib import asynccontextmanager
from datetime import datetime
from urllib.parse import quote, urlsplit
from logging.handlers import RotatingFileHandler

from fastapi import FastAPI, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from fastapi.staticfiles import StaticFiles

import actions
import adb_link
import agent_runner
import tailnet
import remote_view
import deck
import device
import kiosk
import night as night_mod
import onair
import discordmute
import router as router_mod
import groq
import models
import gemini_live
import pcaudio
import pcmic
import soundboard
import pcstats
import pctools
import phone
import power
import prayer
import reminders
import tasklist
import updates
import drive as drive_mod
import aialerts
import journal
import me
import learn
import tts
import weather
from agents import Agents
from approvals import Approvals
from brain import NOT_UNDERSTOOD, Brain, fix_heard
from media import NowPlaying
from quota import Quota
from config import (ADHAN_DIR, BUTTON_STATES_FILE, CREATE_NO_WINDOW, DEFAULT_PROFILE, HISTORY_FILE, LOG_DIR, SETTINGS_FILE,
                    WEB_DIR)
from voice import Voice
from webcam import DEFAULTS as CAM_DEFAULTS, RESOLUTIONS, cam

if sys.stdout is None:   # started hidden with pythonw.exe (Task Scheduler): no console
    sys.stdout = sys.stderr = open(LOG_DIR / "console.log", "a", encoding="utf-8", buffering=1)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(name)-8s %(levelname)s %(message)s",
    # tests (conftest sets SANAD_TESTS) never write to, or rotate, the running hub's real log
    handlers=[logging.StreamHandler(sys.stdout)] + ([] if os.environ.get("SANAD_TESTS") else
              [RotatingFileHandler(LOG_DIR / "hub.log", maxBytes=1_000_000, backupCount=2, encoding="utf-8")]),
)
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("hub")

from phrases import (  # noqa: F401  (rules moved out of the hub so tests can import them)
    YES, NO, ALLOW, ALWAYS, DENY, REPEAT, CANT_HEAR,
    SPEAK_PHONE, PC_AUDIO_ON, PC_AUDIO_OFF, DICTATE_ON, DICTATE_META, DICTATE_OFF, DICTATE_OFF_AR,
    DICTATE_ENTER, DICTATE_PARA, DICTATE_UNDO, DICTATE_CMD, DICTATE_AGAIN, dictation_request, dictation_request_lang, PHONE_TAIL,
    format_dictation, split_phone_suffix, STOP_ADHAN, SPEAK_PC,
)

# SETTINGS_FILE (config) = sanad/settings.json
DEFAULT_SETTINGS = {
    "speaker": "pc",                 # where Jarvis talks: pc | phone
    "audio_device": "",              # PC output device name ("" = Windows default)
    "mic": "phone",                  # where Jarvis listens: phone (the panel's mic) | pc (a PC microphone)
    "pc_mic_device": "",             # PC input device name when mic = pc ("" = Windows default recording device)
    "voice_volume": 250,             # Jarvis loudness on the PC in % (100 = normalized, up to 400 = very loud, below 100 = quieter)
    "tts": dict(tts.DEFAULT),        # Jarvis's voice: engine kokoro (natural) | piper (old, robotic); Kokoro voice name; speed 0.6-1.5
    "voice_volume_phone": 250,       # same, when Jarvis speaks from the phone (Android 7 has no `media volume` to set it there)
    "router": {"address": ""},  # empty uses the detected default gateway
    "screensaver": {"motion": "drift", "mode": "idle", "idle_minutes": 5, "every_minutes": 15, "show_seconds": 60,
                    "fit": "fill",              # fill = full screen (crop) | fit = full screen (no crop) | drift = small, moving
                    "clock": "off",             # clock over the screensaver: off | small | big
                    "clock_date": True, "clock_prayer": False,
                    "clock_color": "#ffffff"},  # any CSS hex color
    "webcam": dict(CAM_DEFAULTS),
    "phone": {"brightness": 40,      # screen brightness 1-255 (AMOLED: keep it low)
              "idle_dim": 50},       # idle (screensaver / dimmed): brightness drops to this % of normal (100 = no change)
    "night": {"enabled": False,      # scheduled night mode (also "Hey Jarvis, good night" / "good morning")
              "start": "00:30",      # HH:MM
              "end": "fajr",         # HH:MM | fajr | sunrise: the panel comes back by itself
              "style": "off"},       # off = screen off (Jarvis sleeps too) | dim = black + tiny dim clock, Jarvis listens
    "dictation_timeout_minutes": 10,  # typing mode ends after this long without speech (0 = only "stop" ends it)
    "power": {"follow_shutdown": True,   # PC shuts down / sleeps -> phone screen off; PC back -> panel back
              "follow_display": False},  # PC monitor off/on -> phone screen off/on (the phone mic pauses too)
    "brain": {"idle_unload_minutes": 10,    # unload Gemma from the GPU after this long without use (0 = never)
              "engine": "gemma",            # claude (subscription CLI kept open, ~1 s) | gemma (local, Bionic) | groq (cloud, ~1 s)
              "claude_model": "sonnet",     # sonnet | haiku | opus
              "groq_model": groq.DEFAULT,   # groq.MODELS (key in sanad/groq.key, gitignored)
              "local_model": "",            # Bionic model key for the local brain ("" = the first LLM in Bionic)
              "chain": []},                 # AI models page: brains tried in order (models.py; [] = engine, local, Claude)
    "reply_display": "big",          # big = reply fills the phone screen for a few seconds | line = small text only
    "wake_sound": True,              # soft chime when "Hey Jarvis" is heard (where Jarvis speaks)
    "talk_mode": "talk",             # talk = Jarvis listens + speaks | type = no mic, answers as text only (tray switch)
    "dictation_language": "en",      # auto | en | ar: the default; "type in Arabic" picks Arabic for one session
    "jarvis": {"aliases": {},        # spoken nickname -> app name ("the editor" -> "DaVinci Resolve")
               "words": [],          # extra names for Whisper (people, projects, games)
               "corrections": [],    # [{"heard": "web camp", "means": "webcam"}] fixed before Jarvis reads it
               "hidden": []},        # apps Jarvis should not know about
    "phone_ui": {"pc_stats": False,   # show CPU / GPU / RAM on the phone panel (off by default; toggle in /admin → Phone)
                 "buttons": True,      # the button grid; off = the panel gives its space to AI sessions, usage, Jarvis
                 "now_playing": True,  # what the PC plays + prev / play / next (Windows media sessions)
                 "onair": True},       # red "On air" in the phone header while an app uses the PC mic / camera
    "onair_ignore": list(onair.DEFAULT_IGNORE),   # apps that always hold the mic (Voicemeeter…): not "on air"
    "approvals": {"enabled": True,     # Claude Code permission prompts → Allow / Deny on the phone
                  "phone_alerts": True,  # a notification on the user's phone (Sanad Pocket) when an AI asks something
                  "timeout_seconds": 300,  # no answer by then → Claude Code just keeps asking in the terminal
                  "only_when_away": False,  # only when the PC keyboard/mouse were idle for 60 s
                  "sound": True,        # chime where Jarvis speaks when a prompt arrives
                  "rules": True},       # "Always" rules (approval_rules.json) allow matching requests at once
    "memory": {"learn": "ask",        # facts Jarvis learns by himself (learn.py): off | ask (Keep/Skip) | auto
               "journal": True},      # keep a diary of conversations (journal.py, 60 days, this PC only)
    "chats": {"delete_after_days": 0},  # Jarvis's chats (pocket_chat): delete those not used for N days; 0 = keep all
    "quota": {"enabled": False},      # Claude 5-hour / weekly usage per profile (reads the OAuth token; off by default)
    "prayer": {"enabled": True,       # full-screen alert on the phone at each prayer time (Umm al-Qura)
               "adhan": "off",        # where the adhan plays: pc | phone | off (user wants a silent alert)
               "file": "azan1.mp3",   # in sanad/adhan/
               "volume": 100,         # % (PC only)
               "show_next": True,     # next prayer + countdown in the phone header
               "city": "Riyadh", "lat": 24.7136, "lon": 46.6753},
    "soundboard": {"krisp": False},   # True = turn Discord's noise suppression off while a sound plays (opens Discord; off by user request 2026-11-23)
    "remote": {"enabled": True},      # Sanad Remote (remote_view.py, /remote: Pocket -> Remote, a laptop's browser)
    "gemini": dict(gemini_live.DEFAULTS),  # Gemini Live (gemini_live.py): talk = Jarvis talks through it; model; voice
    "vision": {"engine": "claude"},   # who reads a screenshot when you ask about the screen: local (free) | claude | codex
    "drive": {"enabled": True,        # Sanad Drive: files in sanad/drive/ get a public download link
              "port": 8770,           # public port (opened on the router with UPnP + Windows Firewall)
              "https": True,
              "card_encrypt": False,  # encrypt Sanad's files on the memory card (key sanad/drive_card.key); off: phone stays home          # free Let's Encrypt certificate for the public IP; links become https://<IP>/...
              "trash_days": 30,       # deleted Drive files wait this many days in the trash (0 = delete at once)
              "phone_gb": "auto"},    # GB of the phone's own storage Drive may use (plus the whole microSD); "auto" = half of whatever phone
    "setup": {"done": False,          # Home -> Setup (setup_guide.py): True = closed with Finish (it opens by itself until then)
              "skipped": [],          # optional steps the user skipped
              "confirmed": []},       # steps the user confirmed by hand ("prayer": the city is right)
    "updates": {"check": True},       # installed copies: ask GitHub Releases daily for a newer Sanad (updates.py)
    "pc_alerts": dict(pctools.ALERT_DEFAULTS),   # warnings on the phone panel (pctools.Alerts): enabled; CPU/GPU temp
                                      # >= temp_c; RAM >= ram_percent for ram_minutes; a drive under disk_free_gb free
}


def load_settings() -> dict:
    s = json.loads(json.dumps(DEFAULT_SETTINGS))
    try:
        saved = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
    except Exception:
        saved = {}
    for k, v in saved.items():
        if isinstance(v, dict) and isinstance(s.get(k), dict):
            s[k].update(v)
        else:
            s[k] = v
    return s


def save_settings(s: dict) -> None:
    SETTINGS_FILE.write_text(json.dumps(s, indent=2), encoding="utf-8")


settings = load_settings()
router_mod.router.configure(settings["router"]["address"])
learn.configure(lambda: settings, save_settings, lambda: _learn_changed())
aialerts.configure(lambda: settings)
journal.configure(lambda: settings)
tts.config = settings["tts"]        # same dict: /admin changes reach the next sentence
kiosk.BRIGHTNESS = int(settings["phone"].get("brightness", 40))


def apply_prayer() -> None:
    p = settings["prayer"]
    prayer.LAT, prayer.LON = float(p.get("lat", 24.7136)), float(p.get("lon", 46.6753))
    weather.CITY = p.get("city") if p.get("city") not in (None, "", "Custom") else "your area"


apply_prayer()
START_TS = time.time()
HISTORY_TYPES = ("heard", "reply", "toast", "agent_result", "event", "screen")   # screen = what Jarvis looked at
# the admin page's conversation + activity feed, kept across hub restarts (2026-11-24: it was empty after each one)
# HISTORY_FILE (config) = sanad/.jarvis/history.json


def load_history() -> list[dict]:
    try:
        items = json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
        return [i for i in items if isinstance(i, dict) and i.get("type") in HISTORY_TYPES][-150:]
    except FileNotFoundError:
        return []
    except (OSError, ValueError):
        log.warning("history.json unreadable; starting empty")
        return []
_pc_audio_lock = threading.Lock()   # one spoken clip at a time (sentences stay in order)
_sd_lock = threading.Lock()         # every PortAudio open/start/close goes through this
_clips: set = set()


class _Clip:
    """One sound on the PC with its own output stream. Never use sounddevice's global sd.play/sd.stop here:
    they share one stream between threads, and stop + play from different threads crashed the hub
    (access violation in ntdll, 2026-11-19 barge-in). Stopping = a flag the audio callback reads."""

    def __init__(self, audio, rate: int, device, kind: str):
        import sounddevice as sd
        self.audio, self.pos, self.kind = audio.reshape(-1, 1), 0, kind
        self.stopped = False
        self.done = threading.Event()
        self.stream = sd.OutputStream(samplerate=rate, channels=1, dtype="int16", device=device,
                                      callback=self._cb, finished_callback=self.done.set)

    def _cb(self, out, frames, _t, _status):
        import sounddevice as sd
        if self.stopped:
            out.fill(0)
            raise sd.CallbackAbort
        n = min(frames, len(self.audio) - self.pos)
        out[:n] = self.audio[self.pos:self.pos + n]
        out[n:] = 0
        self.pos += n
        if self.pos >= len(self.audio):
            raise sd.CallbackStop


def _close_clip(clip: "_Clip") -> None:
    clip.done.wait()
    with _sd_lock:
        _clips.discard(clip)
        try:
            clip.stream.close()
        except Exception:
            log.exception("closing a PC sound failed")


def pc_play(audio, rate: int, device=None, kind: str = "speech", wait: bool = False) -> None:
    """Play int16 mono audio on the PC. wait=False returns at once (a helper thread closes the stream)."""
    with _sd_lock:
        clip = _Clip(audio, rate, device, kind)
        _clips.add(clip)
        try:
            clip.stream.start()
        except Exception:
            _clips.discard(clip)
            clip.stream.close()
            raise
    if wait:
        _close_clip(clip)
    else:
        threading.Thread(target=_close_clip, args=(clip,), daemon=True).start()


def pc_stop(*kinds: str) -> None:
    """Silence PC sounds of these kinds (speech | chime | adhan); none given = all. Safe from any thread."""
    for clip in list(_clips):
        if not kinds or clip.kind in kinds:
            clip.stopped = True


def output_devices() -> list[str]:
    """Output devices of the default host API (MME), so each device appears once."""
    import sounddevice as sd
    api = sd.default.hostapi
    return [d["name"] for d in sd.query_devices() if d["max_output_channels"] > 0 and d["hostapi"] == api]


def pc_device():
    """sounddevice index of the output picked in /admin (None = Windows default)."""
    import sounddevice as sd
    want = settings.get("audio_device") or ""
    if not want:
        return None
    api = sd.default.hostapi
    return next((i for i, d in enumerate(sd.query_devices())
                 if d["max_output_channels"] > 0 and d["hostapi"] == api and d["name"] == want), None)


# ---------------------------------------------------------------- adhan
# ADHAN_DIR (config) = sanad/adhan/
ADHAN_DIR.mkdir(exist_ok=True)
ADHAN_RATE = 44100
AUDIO_EXT = (".mp3", ".m4a", ".ogg", ".opus", ".wav", ".aac")
FFMPEG = shutil.which("ffmpeg") or "ffmpeg"
adhan_until = 0.0          # time.time() when the current adhan ends (0 = none playing)


def adhan_files() -> list[str]:
    return sorted(p.name for p in ADHAN_DIR.iterdir() if p.suffix.lower() in AUDIO_EXT)


def adhan_path():
    files = adhan_files()
    want = settings["prayer"].get("file") or ""
    name = want if want in files else (files[0] if files else None)
    return ADHAN_DIR / name if name else None


def decode_audio(path) -> "np.ndarray":
    """Any audio file -> int16 mono at ADHAN_RATE (ffmpeg)."""
    import numpy as np
    out = subprocess.run([FFMPEG, "-v", "error", "-i", str(path), "-ac", "1", "-ar", str(ADHAN_RATE), "-f", "s16le", "-"],
                         capture_output=True, creationflags=CREATE_NO_WINDOW).stdout
    return np.frombuffer(out, np.int16)


def play_adhan_pc(path, volume: float) -> float:
    """Start the adhan on the PC (doesn't block; pc_stop("adhan") ends it). Returns its length in seconds."""
    import numpy as np
    audio = decode_audio(path).astype(np.float32) * (volume / 100)
    audio = np.clip(audio, -32768, 32767).astype(np.int16)
    pc_play(audio, ADHAN_RATE, pc_device(), kind="adhan")
    return len(audio) / ADHAN_RATE


def _make_chime() -> bytes:
    """Two soft rising notes, ~0.22 s, quiet (the 'I'm listening' cue)."""
    import numpy as np
    rate = 24000
    parts = []
    for freq, dur in ((880.0, 0.09), (1318.5, 0.13)):
        t = np.arange(int(rate * dur)) / rate
        env = np.minimum(1, t / 0.008) * np.exp(-t * 14)          # quick attack, smooth decay
        parts.append(np.sin(2 * np.pi * freq * t) * env)
    audio = (np.concatenate(parts) * 0.32 * 32767).astype(np.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(audio.tobytes())
    return buf.getvalue()


CHIME_WAV = _make_chime()


def voice_volume(where: str) -> int:
    """Jarvis loudness in % for "pc" or "phone" (each has its own slider in /admin → Jarvis)."""
    if where == "phone":
        return int(settings.get("voice_volume_phone", settings.get("voice_volume", 250)))
    return int(settings.get("voice_volume", 250))


def scale_wav(wav: bytes, gain: float) -> bytes:
    import numpy as np
    with wave.open(io.BytesIO(wav)) as r:
        params, audio = r.getparams(), np.frombuffer(r.readframes(r.getnframes()), np.int16)
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setparams(params)
        w.writeframes(np.clip(audio * gain, -32768, 32767).astype(np.int16).tobytes())
    return out.getvalue()


def play_chime_pc(wav: bytes = CHIME_WAV) -> None:
    """Non-blocking; doesn't take the speech lock (a reply starting right after simply replaces it)."""
    import numpy as np
    with wave.open(io.BytesIO(wav)) as w:
        rate, audio = w.getframerate(), np.frombuffer(w.readframes(w.getnframes()), np.int16)
    gain = voice_volume("pc") / 250          # follows Jarvis's loudness setting
    pc_play(np.clip(audio * gain, -32768, 32767).astype(np.int16), rate, pc_device(), kind="chime")


def play_on_pc(wav: bytes) -> None:
    import numpy as np
    with wave.open(io.BytesIO(wav)) as w:
        rate = w.getframerate()
        audio = np.frombuffer(w.readframes(w.getnframes()), np.int16)
    want = settings.get("audio_device") or ""
    device = pc_device()
    with _pc_audio_lock:
        try:
            pc_play(audio, rate, device, kind="speech", wait=True)
            log.info("spoke on PC (%s, %.1fs)", want or "default device", len(audio) / rate)
        except Exception:
            log.exception("PC playback failed")


BUILTIN = re.compile(r"^(volume (up|down)|turn (it|the volume) (up|down)|louder|quieter|mute|unmute|play|pause|resume|"
                     r"next|skip|previous|lock (the )?(pc|computer|screen)|(search|google|look up) |(find|look for|where is) |"
                     r"(press|hit|push|tap) |(type|write) |(start |stop )?dictation)|\b(web ?cam|camera)\b")


def fmt_duration(seconds: float) -> str:
    """125 -> '2 minutes 5 seconds', 3600 -> '1 hour'."""
    s = max(0, int(round(seconds)))
    h, m, sec = s // 3600, s % 3600 // 60, s % 60
    parts = [f"{v} {n}{'s' if v != 1 else ''}" for v, n in ((h, "hour"), (m, "minute"), (sec, "second")) if v]
    if h:
        parts = parts[:2]                       # "1 hour 30 minutes", not the seconds
    return " ".join(parts) or "0 seconds"


def norm_phrase(t: str) -> str:
    t = re.sub(r"[^\w\s']", " ", t.lower())
    t = re.sub(r"\s+", " ", t).strip()
    t = re.sub(r"^(hey |ok |okay )?(jarvis )?(please |can you |could you )?", "", t)
    return re.sub(r"\s+(please|for me|now)$", "", t).strip()


def apply_corrections(text: str) -> str:
    """User-taught fixes for words Whisper keeps getting wrong ("web camp" -> "webcam")."""
    for c in settings["jarvis"].get("corrections") or []:
        heard, means = (c.get("heard") or "").strip(), (c.get("means") or "").strip()
        if heard:
            text = re.sub(r"(?<!\w)" + re.escape(heard) + r"(?!\w)", lambda _m: means, text, flags=re.I)
    return re.sub(r"\s+", " ", text).strip()


def button_for_phrase(text: str) -> dict | None:
    """A button whose voice phrase matches what was said ("movie time" -> the button with say: "movie time")."""
    t = norm_phrase(text)
    for b in deck.walk(routes_phone.load_buttons()):         # folders too
        for ph in re.split(r"[,;\n]", b.get("say") or ""):
            if ph.strip() and norm_phrase(ph) == t:
                return b
    return None


def apply_vocab() -> dict:
    """Tell Whisper, Gemma and the app finder about installed apps + the user's words (startup, rescan, settings)."""
    j = settings["jarvis"]
    aliases = {k.strip(): v.strip() for k, v in (j.get("aliases") or {}).items() if k.strip() and v.strip()}
    actions.USER_ALIASES = aliases
    names = actions.app_names(j.get("hidden"))
    brain.apps, brain.aliases = names, aliases
    button_apps = [b.get("args", {}).get("name", "") for b in deck.walk(routes_phone.load_buttons()) if b.get("action") == "open_app"]
    first = [w.strip() for w in (j.get("words") or []) if w.strip()]
    first += ["Fajr", "Dhuhr", "Asr", "Maghrib", "Isha", "adhan"]          # "when is Maghrib?"
    first += ["Soundboard"]                     # was heard as "Soundworld" / "Sound World" (2026-11-19)
    first += actions.vocab_words(list(aliases) + list(aliases.values()) + button_apps)
    seen, vocab = set(), []
    for w in first + actions.vocab_words(names):
        if w.lower() not in seen:
            seen.add(w.lower())
            vocab.append(w)
    voice.vocab = vocab
    log.info("vocabulary: %d apps, %d words for whisper, %d nicknames", len(names), len(vocab), len(aliases))
    if brain.engine == "claude":          # its system prompt lists the apps: restart it warm, not on the next question
        threading.Thread(target=brain.warm_claude, daemon=True).start()
    return {"apps": len(names), "words": len(vocab)}


_closing: set = set()       # close tasks of dropped pages (a reference so they aren't garbage-collected)
SEND_TIMEOUT = 8.0           # s a page may take to accept one broadcast (a big TTS clip over the J6's slow Wi-Fi)


async def _close_quietly(ws) -> None:
    try:
        await asyncio.wait_for(ws.close(1011), 5)
    except (TimeoutError, RuntimeError, OSError, WebSocketDisconnect):
        pass


async def broadcast(sockets: set, data: str) -> None:
    """Send one text message to every page in `sockets` at the same time. A dead page (closed, unplugged, a phone
    asleep on Wi-Fi) is dropped and closed (it reconnects by itself) and never raises or holds up the others; one
    stuck page used to block every broadcast until its TCP gave up (2026-12-06)."""
    targets = list(sockets)
    if not targets:
        return

    async def one(ws) -> None:
        try:
            await asyncio.wait_for(ws.send_text(data), SEND_TIMEOUT)
            return
        except asyncio.TimeoutError:
            why = f"no answer in {SEND_TIMEOUT:.0f} s"
        except asyncio.CancelledError:
            raise
        except Exception as e:                     # WebSocketDisconnect, RuntimeError after close, OSError...
            why = type(e).__name__
        if ws in sockets:
            sockets.discard(ws)
            client = getattr(ws, "client", None)
            log.info("ws: dropped a page that can't take messages (%s, %s)", client[0] if client else "?", why)
            task = asyncio.create_task(_close_quietly(ws))
            _closing.add(task)
            task.add_done_callback(_closing.discard)

    await asyncio.gather(*(one(ws) for ws in targets))


class UIHub:
    """All connected phone screens + the glue between voice, brain and agents."""
    _live_pcm: bytes | None = None   # this voice turn's recording, for Talks with: Gemini Live (heard -> _heard)
    _voice_turn = False              # heard -> _heard: this turn was spoken (brain.voice_turn)

    def __init__(self):
        self.clients: set[WebSocket] = set()
        self.phone_linked = False
        self.allowed_files: set[str] = set()
        self.pending: dict[str, dict] = {}
        self._ids = itertools.count(1)
        self.agents: Agents | None = None
        self.admins: set[WebSocket] = set()          # open /admin pages (live activity feed)
        self.history: deque[dict] = deque(load_history(), maxlen=150)
        self._history_save: asyncio.TimerHandle | None = None
        self.screen_looks = 0
        self.last_reply = ""                          # what Jarvis said last ("repeat that")
        self._speech: asyncio.Queue | None = None     # (wav, "pc"|"phone") clips, played one after another
        self._reply_where: str | None = None          # set while answering "..., phone"
        self._speech_until = 0.0
        self._speech_gen = 0                          # +1 when "Jarvis" interrupts: queued / coming sentences are dropped
        self._typed_last = ""                         # last dictated phrase (for "scratch that")
        self._idle_dimmed = False                     # phone brightness lowered because the panel is idle
        self.timers: list[dict] = []                  # {"id", "at", "label", "secs"}
        self.power_until = 0.0                        # a voice shutdown / restart is counting down until then
        self.ai_watch: set[str] = set()               # session keys: say so when they finish ("tell me when Claude is done")
        self._quiet = 0                               # > 0 while answering a quiet typed request: nothing is spoken

    # ------------------------------------------------------------ read by Brain (state for the LLMs, quick path)
    @property
    def webcam_on(self) -> bool:
        return bool(cam.on)

    def brain_context(self) -> str:
        parts = ["webcam mode is ON (the phone is the PC's camera)" if cam.on else "webcam mode is off"]
        st = now_playing.state
        if st:
            parts.append(f"{st['app']} is {'playing' if st.get('playing') else 'paused on'} \"{st['title']}\"")
        else:
            parts.append("no media is playing")
        working = [s for s in self.agents.snapshot()["sessions"] if s["state"] == "working"] if self.agents else []
        if working:
            parts.append(", ".join(f"{s['kind']} is working on {s['project'] or '?'}" for s in working))
        parts.append(f"your voice plays on the {settings.get('speaker', 'pc')}")
        return "; ".join(parts)

    async def router_address(self, address=None):
        if address is not None:
            try:
                router_mod.router.configure(address)
            except ValueError as exc:
                return str(exc)
            settings["router"]["address"] = router_mod.lan.router_address(address)
            save_settings(settings)
        return "Router address is " + router_mod.router.address

    async def saver_motion(self, motion):
        if motion not in ("drift", "bounce"):
            return "Choose Drift or Bounce."
        settings["screensaver"]["motion"] = motion
        save_settings(settings)
        await self.push_settings()
        return "The screensaver now uses " + motion + "."

    async def panel_buttons(self, on) -> str:
        """Voice / admin → Phone: show or hide the button grid on the phone panel (off = more room for the rest)."""
        settings["phone_ui"]["buttons"] = bool(on)
        save_settings(settings)
        await self.push_settings()
        return "The phone shows its buttons again." if on else "Buttons hidden: the phone panel uses the space for the rest."

    async def set_engine(self, engine: str, model: str | None = None) -> str:
        """Voice: "change the model to Gemma" / "switch to Claude" (same as admin → Jarvis → Settings → Brain → Use)."""
        b = settings["brain"]
        models.put_first(b, engine)                 # #1 of the AI models chain, the rest keep their order
        if model:
            b["claude_model"] = model
        save_settings(settings)
        await asyncio.to_thread(apply_brain, True)
        await self.event("brain", f"Brain: {brain.engine_label()} (voice)")
        if engine.startswith("provider:"):
            return "Jarvis now uses " + brain.engine_label() + "."
        if engine == "claude":
            return f"Okay, I'm thinking with Claude {brain.claude.model.title()} now."
        if engine == "groq":
            if not groq.ready():
                return "Okay, Groq is selected, but its key is missing, so another brain answers for now."
            return f"Okay, I'm thinking with {groq.name(brain.groq_model)} on Groq now."
        if await brain.lm_up():
            return f"Okay, I'm thinking with {brain.local_name()} now."
        if time.time() - brain._bionic_started < 5:
            return f"Okay, {brain.local_name()} is starting. It answers in a few seconds."
        return f"Okay, {brain.local_name()} is selected. Bionic didn't start, so Claude answers until you open it."

    async def ai_models(self, do: str = "list", eid: str = "") -> str:
        """Voice: "what are your backup models" / "remove Claude from your backups" (= Jarvis → Settings → Brain)."""
        import routes_models
        if do in ("add", "remove"):
            b = settings["brain"]
            try:
                (models.add if do == "add" else models.drop)(b, eid)
            except ValueError as e:
                return str(e)
            save_settings(settings)
            await asyncio.to_thread(apply_brain, True)
            await self.push_settings()
        rows = routes_models.state()["chain"]
        names = [r["name"] + ("" if r["status"] == "Ready" else f" ({r['status'].lower()})") for r in rows]
        used = sum(r["today"]["requests"] for r in rows)
        order = names[0] + (", then " + ", then ".join(names[1:]) if names[1:] else "")
        lead = {"add": "Added. ", "remove": "Removed. "}.get(do, "")
        return (f"{lead}I think with {order}; Claude Haiku is the last resort. "
                f"{used} question{'s' if used != 1 else ''} today.")

    def watch_ai(self) -> str:
        working = [s for s in self.agents.snapshot()["sessions"] if s["state"] == "working"] if self.agents else []
        if not working:
            return "No AI is working right now."
        self.ai_watch = {s["key"] for s in working}
        names = " and ".join(sorted({"Codex" if s["kind"] == "codex" else "Claude" for s in working}))
        return f"Okay, I'll tell you when {names} finishes."

    # ------------------------------------------------------------ Jarvis knows himself (skills.py, 2026-11-26)
    def screen_look_msg(self) -> dict:
        return {"type": "screen_look", "active": self.screen_looks > 0}

    async def screen_look(self, active: bool) -> None:
        was_active = self.screen_looks > 0
        self.screen_looks += 1 if active else -1
        if was_active != (self.screen_looks > 0):
            await self.send_all(self.screen_look_msg())

    async def screen_seen(self, name: str, where: str) -> None:
        """What Jarvis looked at, in his conversation in /admin (a small copy, screen.keep_for_chat); not the phone."""
        await self.send_admins({"type": "screen", "text": f"Looked at {where}", "img": name})

    async def interim(self, text: str) -> None:
        """'One moment.' before a slow tool (web lookup, Claude): spoken and shown, never the final reply."""
        await self.send_all({"type": "reply", "text": text, "partial": True})
        await self.speak(text)

    def button_labels(self) -> list[str]:
        """The phone panel's button labels (folders too), for the AI's prompt and press_button."""
        try:
            return [str(b["label"]) for b in deck.walk(routes_phone.load_buttons()) if b.get("label")]
        except Exception:
            return []

    def sound_names(self) -> list[str]:
        try:
            return [s["name"] for s in board.sounds()]
        except Exception:
            return []

    async def press_button_named(self, label: str) -> str:
        """press_button tool: by label, then voice phrase, then the closest label (≥ 0.75)."""
        import difflib
        q = norm_phrase(label)
        buttons = list(deck.walk(routes_phone.load_buttons()))
        b = (next((b for b in buttons if norm_phrase(b.get("label") or "") == q), None)
             or button_for_phrase(label)
             or next((b for b in buttons if q and len(q) > 2 and q in norm_phrase(b.get("label") or "")), None))
        if b is None and q:
            near = difflib.get_close_matches(q, [norm_phrase(x.get("label") or "") for x in buttons], 1, 0.75)
            b = next((x for x in buttons if near and norm_phrase(x.get("label") or "") == near[0]), None)
        if b is None:
            return f"I couldn't find a button called {label}."
        return await routes_phone.run_button(b, "voice")

    async def set_mic(self, source: str, device_name: str = "") -> str:
        """set_mic tool: listen with the phone's mic or a PC mic (optionally a named one: 'fifine')."""
        if source == "pc":
            want = (device_name or "").strip().lower()
            if want:
                names = await asyncio.to_thread(pcmic.input_devices)
                hit = next((n for n in names if want in n.lower()), None)
                if not hit:
                    return f"I couldn't find a PC microphone called {device_name}."
                settings["pc_mic_device"] = hit
            settings["mic"] = "pc"
        else:
            settings["mic"] = "phone"
        save_settings(settings)
        apply_mic()
        await self.push_settings()
        where = ("the PC mic " + (settings.get("pc_mic_device") or "(Windows default)")) if source == "pc" \
            else "the phone's mic"
        await self.event("voice", f"Jarvis listens through {where} (voice)")
        if source != "pc" and not self.clients:
            return "Okay, I'll listen with the phone's mic, but the phone panel isn't open right now."
        return f"Okay, I'm listening with {where} now."

    async def remote_desktop(self, do: str) -> str:
        """remote_desktop tool: Sanad Remote on/off/status, end the live sessions (remote_view.py; /admin -> PC ->
        Remote too). Never says or changes the password by voice (a new one could lock the user out while away)."""
        rs = settings.setdefault("remote", {})
        if do in ("on", "off"):
            rs["enabled"] = do == "on"
            save_settings(settings)
            await self.push_settings()
            if do == "off":
                remote_view.end_sessions(None, "Remote control was turned off on the PC.")
                text = "Remote control is off. Nobody can see or control this PC from another device."
            else:
                text = "Remote control is on. On your phone open Sanad and tap Remote."
            await self.event("remote", text + " (voice)")
            return text
        if do == "end":
            n = remote_view.end_sessions(None, "Ended at the PC.")
            if n:
                await self.event("remote", f"Ended {n} remote session(s) (voice)")
            return f"Done, I ended {n} remote session{'s' if n != 1 else ''}." if n else "Nobody is connected right now."
        return remote_view.describe(rs.get("enabled", True), await asyncio.to_thread(tailnet.self_ip))

    async def setup_status(self) -> str:
        """setup_guide tool: what's left to set up (Home -> Setup)."""
        import routes_admin
        import setup_guide
        return setup_guide.describe(await routes_admin.setup_items())

    async def sanad_update(self, do: str) -> str:
        """sanad_update tool: is a newer Sanad out (installed copies), and install it."""
        if do == "install":
            text = await asyncio.to_thread(updates.install)
            await self.event("update", text + " (voice)")
            return text
        return updates.describe(await asyncio.to_thread(updates.check))

    async def github(self, do: str) -> str:
        """github tool: Sanad on GitHub (github_sync.py; /admin -> PC -> System -> GitHub too). update restarts the hub
        a few seconds after the reply when the hub's own code changed, so the answer is still spoken."""
        import github_sync
        if do == "status":
            return github_sync.describe(await asyncio.to_thread(github_sync.status))
        if do in ("account", "disconnect"):             # the user's own account in the Brain (github_account.py)
            import github_account
            if do == "account":
                return await asyncio.to_thread(github_account.describe)
            try:
                r = await asyncio.to_thread(github_account.disconnect)
            except github_account.GitHubError as e:
                return str(e)
            await self.event("github", r["text"] + " (voice)")
            return r["text"]
        r = await asyncio.to_thread(github_sync.upload if do == "upload" else github_sync.update)
        await self.event("github", r["text"] + " (voice)")
        if r.get("restart"):
            import routes_admin
            asyncio.get_running_loop().call_later(8, lambda: asyncio.ensure_future(routes_admin.admin_restart()))
        return r["text"]

    async def set_phone_alerts(self, on: bool) -> str:
        """phone_alerts tool: Sanad Pocket's notifications when Claude Code / Codex asks the user (aialerts.py)."""
        settings.setdefault("approvals", {})["phone_alerts"] = bool(on)
        save_settings(settings)
        await self.push_settings()
        await self.event("approval", "Phone notifications for AI requests " + ("on" if on else "off") + " (voice)")
        return ("Okay, your phone gets a notification when Claude Code or Codex asks you something." if on
                else "Okay, no more phone notifications when an AI asks something.")

    async def set_pc_alerts(self, on: bool) -> str:
        """pc_health alerts_on / alerts_off: the phone panel's hot / RAM / disk warnings (pctools.Alerts)."""
        settings.setdefault("pc_alerts", dict(pctools.ALERT_DEFAULTS))["enabled"] = bool(on)
        save_settings(settings)
        await self.push_settings()
        await self.event("pc", "PC alerts " + ("on" if on else "off") + " (voice)")
        return ("Okay, the phone panel warns you when the PC runs hot, RAM stays full or a drive is almost full."
                if on else "Okay, no more PC warnings on the phone panel.")

    async def set_vision(self, engine: str) -> str:
        """set_vision tool / "use Codex for the screen": who reads a screenshot (/admin → Jarvis → Settings → Brain → Model settings too)."""
        settings.setdefault("vision", {})["engine"] = engine
        save_settings(settings)
        brain.set_vision(engine)
        await self.push_settings()
        name = {"codex": "Codex", "local": "the local model"}.get(engine, "Claude")
        await self.event("brain", f"Jarvis sees the screen with {name} (voice)")
        free = " It's free and stays on this PC." if engine == "local" else ""
        return f"Okay, I'll read your screen with {name}.{free} If it can't, another one will."

    async def status_report(self, topic: str = "all") -> str:
        """jarvis_status tool: his own live state, in short sentences (mic, voice, brain, phone, PC, modes...)."""
        topic = (topic or "all").lower()
        out: list[str] = []
        if topic in ("all", "mic"):
            if mic_source() == "pc":
                st = pc_mic.status()
                dev = st.get("device") or settings.get("pc_mic_device") or "Windows' default recording device"
                out.append(f"I listen with the PC microphone \"{dev}\""
                           + (f" (problem: {st['error']})" if st.get("error") else "") + ".")
            else:
                name = (device.current() or {}).get("name") or "the phone"
                out.append(f"I listen with the phone's microphone ({name})"
                           + ("" if self.clients else ", but the phone panel isn't open") + ".")
            if voice.last_audio:
                quiet = time.time() - voice.last_audio
                if quiet > 30:
                    out.append(f"No sound has reached me for {int(quiet // 60)} minutes {int(quiet % 60)} seconds.")
        if topic in ("all", "voice"):
            where = settings.get("speaker", "pc")
            dev = settings.get("audio_device") or "the default speakers"
            t = settings.get("tts") or {}
            out.append(f"My voice plays on the {'phone' if where == 'phone' else 'PC (' + dev + ')'}, "
                       f"voice {t.get('voice') or t.get('engine') or 'default'}, loudness "
                       f"{settings.get('voice_volume_phone' if where == 'phone' else 'voice_volume')} percent.")
        if topic in ("all", "brain"):
            if brain.engine == "claude":
                out.append(f"I think with Claude {brain.claude.model.title()}, in the cloud.")
            elif brain.engine == "groq":
                busy = [groq.name(m) for m in groq.MODELS if groq.busy_for(m)]
                out.append(f"I think with {groq.name(brain.groq_model)} on Groq, in the cloud." if groq.ready() else
                           "Groq is picked, but its key is missing, so another brain answers.")
                if busy:
                    out.append(f"Groq's free limit is used up for a moment on {', '.join(busy)}.")
            elif await brain.lm_up():
                out.append(f"I think with {brain.local_name()}, running locally in Bionic.")
            else:
                out.append(f"{brain.local_name()} is picked, but Bionic is closed, so Claude answers for now.")
            out.append("When you ask about your screen, " + {"codex": "Codex", "local": "the local model (free)"}.get(
                brain.vision, "Claude") + " reads it.")
        if topic in ("all", "modes"):
            modes = []
            if night.active:
                modes.append(f"night mode is on ({night.style})")
            if cam.on:
                modes.append("webcam mode is on")
            if voice.state == "dictating":
                modes.append("typing mode is on")
            if pc_audio.on:
                modes.append("the PC's sound plays on the phone")
            if onair_state.get("discord"):
                modes.append(f"your Discord mic is {onair_state['discord']}")
            if self.timers:
                modes.append(self.timer_left().rstrip("."))
            rem = reminders.upcoming()
            if rem:
                modes.append(f"{len(rem)} reminder{'s' if len(rem) > 1 else ''}, next "
                             f"{reminders.when(rem[0]['at'], rem[0].get('daily'))}"
                             + (f" ({rem[0]['label']})" if rem[0].get("label") else ""))
            n = await asyncio.to_thread(tasklist.count)
            if n:
                modes.append(f"{n} task{'s' if n > 1 else ''} on your list")
            out.append(("Right now: " + "; ".join(modes) + ".") if modes else
                       "No special modes are on, and no timers or reminders.")
        if topic in ("all", "media"):
            st = now_playing.state
            out.append(f"{st['app']} is {'playing' if st.get('playing') else 'paused on'} \"{st['title']}\""
                       + (f" by {st['artist']}" if st.get("artist") else "") + "." if st else "Nothing is playing.")
        if topic in ("all", "phone"):
            p = await asyncio.to_thread(phone.info, 30)
            if not p.get("linked"):
                out.append("The phone isn't connected.")
            elif p.get("battery"):
                b = p["battery"]
                charge = ("charging paused to protect the battery" if b.get("paused")
                          else b.get("status") or "")
                out.append(f"The phone ({(p.get('device') or {}).get('name') or 'panel'}) is at {b['level']} "
                           f"percent battery, {charge}, {b.get('temp')} degrees; screen {p.get('screen')}.")
        if topic in ("all", "pc"):
            s = await asyncio.to_thread(pcstats.sample)
            line = f"The PC: CPU {s['cpu']} percent, RAM {s['ram']} percent ({s['ram_used']} of {s['ram_total']} GB)"
            if "gpu" in s:
                line += (f", GPU {s['gpu']} percent at {s['gpu_temp']} degrees, video memory {s['vram_used']} of "
                         f"{s['vram_total']} GB")
            out.append(line + ".")
        if topic in ("all", "disk"):
            import psutil
            disks = []
            for part in psutil.disk_partitions(all=False):
                try:
                    u = psutil.disk_usage(part.mountpoint)
                    disks.append(f"{part.mountpoint[:1]} drive {round(u.free / 2**30)} GB free")
                except OSError:
                    continue
            disks += [f"{d['path'].lower()} {d['free'] / 2**30:.1f} GB free"
                      for d in await asyncio.to_thread(pcstats.phone_disks)]
            up = (time.time() - psutil.boot_time()) / 3600
            out.append("Free space: " + (", ".join(disks) or "unknown") + f". The PC has been on for {up:.0f} hours.")
        if topic in ("all", "claude"):
            snap = self.agents.snapshot()["sessions"] if self.agents else []
            busy = [s for s in snap if s["state"] in ("working", "waiting")]
            out.append(f"{len(busy)} AI session{'s' if len(busy) != 1 else ''} active." if snap else
                       "No AI sessions are active.")
            if quota.enabled:
                out.append(quota.summary())
            elif topic == "claude":
                out.append("Claude usage tracking is off (admin → Phone).")
        return " ".join(out) or "I have nothing to report on that."

    async def send_all(self, msg: dict) -> None:
        await asyncio.gather(broadcast(self.clients, json.dumps(msg, default=str)), self.send_admins(msg))

    def _save_history_soon(self) -> None:
        """Write history.json a few seconds after the last change (hook events can come in bursts)."""
        if self._history_save is None:
            self._history_save = asyncio.get_running_loop().call_later(3, self._save_history)

    def _save_history(self) -> None:
        self._history_save = None
        try:
            HISTORY_FILE.parent.mkdir(parents=True, exist_ok=True)
            tmp = HISTORY_FILE.with_suffix(".tmp")
            tmp.write_text(json.dumps(list(self.history), ensure_ascii=False), encoding="utf-8")
            tmp.replace(HISTORY_FILE)
        except OSError as e:
            log.warning("history.json not saved: %s", e)

    async def send_admins(self, msg: dict) -> None:
        if msg.get("type") in HISTORY_TYPES and not msg.get("partial"):
            item = {"ts": time.time(), "type": msg["type"],
                    "text": msg.get("text", ""), "who": msg.get("who", ""), "kind": msg.get("kind", "")}
            if msg.get("img"):
                item["img"] = msg["img"]
            if item["type"] in ("reply", "toast") and msg.get("route"):
                try:
                    secs = round(float(msg.get("secs") or 0), 1)
                except (TypeError, ValueError, OverflowError):
                    secs = 0.0
                if not math.isfinite(secs):
                    secs = 0.0
                item["route"], item["secs"] = msg["route"], secs
                if msg.get("source"):
                    item["source"] = msg["source"]
                if msg.get("looked_at_screen"):
                    item["looked_at_screen"] = True
            self.history.append(item)
            self._save_history_soon()
            msg = {"type": "history", "item": item}
        elif msg.get("type") == "audio":
            return                                     # big, useless on the PC page
        await broadcast(self.admins, json.dumps(msg, default=str))

    async def event(self, kind: str, text: str) -> None:
        """Something worth showing in the admin activity feed (not sent to the phone)."""
        await self.send_admins({"type": "event", "kind": kind, "text": text})

    async def push_state(self) -> None:
        snap = self.agents.snapshot()
        await self.send_all({"type": "state", **snap})
        if self.ai_watch:
            now = {s["key"]: s for s in snap["sessions"]}
            for key in list(self.ai_watch):
                s = now.get(key)
                if s is None or s["state"] in ("done", "waiting"):
                    self.ai_watch.discard(key)
                    who = "Codex" if key.startswith("codex:") else "Claude"
                    where = f" on {s['project']}" if s and s.get("project") else ""
                    what = "needs you" if s and s["state"] == "waiting" else "finished"
                    log.info("ai watch: %s%s %s", who, where, what)
                    asyncio.create_task(self.say(f"{who}{where} {what}."))

    async def toast(self, text: str) -> None:
        await self.send_all({"type": "toast", "text": text})

    # ------------------------------------------------------------ used by Brain
    async def show_files(self, query: str, files: list[dict]) -> None:
        self.allowed_files = {f["path"] for f in files}
        await self.send_all({"type": "files", "query": query, "files": files})

    async def request_confirm(self, args: dict) -> str:
        cid = str(next(self._ids))
        agent = args.get("agent", "claude")
        profile = args.get("profile") or DEFAULT_PROFILE
        who = "Codex" if agent == "codex" else f"Claude ({profile})"
        where = f" in {args['project']}" if args.get("project") else ""
        self.pending = {cid: {**args, "profile": profile}}       # only the latest request is pending
        await self.send_all({"type": "confirm", "id": cid,
                             "title": f"Send to {who}{where}?", "text": args.get("prompt", "")})
        return f"Confirm on the phone to send this to {who}."

    async def webcam(self, on: bool) -> str:
        if on:
            c = settings["webcam"]
            await asyncio.to_thread(cam.start_output, c["resolution"], c["fps"])
            cam.on = True
            await self.send_all(self.webcam_msg())
            return "Webcam on. Choose OBS Virtual Camera in your app."
        cam.on = False
        await self.send_all({"type": "webcam", "on": False})
        await asyncio.to_thread(cam.stop_output)
        return "Webcam off."

    async def open_soundboard(self) -> str:
        """Jarvis: "play soundboard" / "open sound board" (module function, defined further down)."""
        return await open_soundboard()

    async def play_sound_named(self, name: str) -> str:
        """Jarvis: "play has has on the soundboard" (module function, defined further down)."""
        return await play_sound_named(name)

    async def has_sound_named(self, name: str) -> bool:
        """Jarvis: is "play has has" (no "soundboard" said) one of Safi's sounds? Near-exact names only, so
        "play despacito" still goes to the AI."""
        sounds = await asyncio.to_thread(board.sounds)
        return bool(sounds) and soundboard.sound_number(name) is None and \
            soundboard.find_by_name(name, sounds, min_score=0.85) is not None

    @property
    def soundboard_busy(self) -> bool:
        """A soundboard sound is playing: a plain "stop" is for it, not for the video."""
        return bool(board.playing)

    async def stop_sounds(self) -> str:
        """Jarvis: "stop soundboard"."""
        if not board.playing:
            return "No sound is playing."
        await board.stop()
        return "Stopped the soundboard."

    def webcam_msg(self) -> dict:
        c = settings["webcam"]
        w, h = RESOLUTIONS.get(c["resolution"], RESOLUTIONS["720p"])
        return {"type": "webcam", "on": cam.on, "width": w, "height": h, "fps": int(c["fps"]),
                "bitrate": int(c["bitrate"]) * 1000, "camera": c["camera"]}

    def settings_msg(self) -> dict:
        p = settings["prayer"]
        upcoming = [[prayer.spoken(n), prayer.ARABIC.get(n, ""), int(t.timestamp() * 1000), prayer.clock(t)]
                    for n, t in prayer.upcoming(n=8)]
        return {"type": "settings", "screensaver": settings["screensaver"], "gifs": routes_phone.list_gifs(),
                "reply_display": settings.get("reply_display", "big"), "phone_ui": settings["phone_ui"],
                "phone_name": device.current().get("name") or "Phone panel",
                "mic": mic_source(),     # "pc": the page releases the phone's mic (no Chrome "using your microphone")
                "prayer": {"show": bool(p.get("show_next", True)), "upcoming": upcoming},
                "timers": self.timers_list(),
                "reminders": reminders.panel_list(),
                "night": {"on": night.active, "style": night.style,
                          "until": prayer.clock(night.until) if night.until else ""}}

    async def prayer_alert(self, name: str, at: datetime, test: bool = False) -> None:
        """Prayer time: full-screen card on the phone + the adhan (PC or phone)."""
        global adhan_until
        p = settings["prayer"]
        where = p.get("adhan", "pc")
        path = adhan_path() if where in ("pc", "phone") else None
        seconds = 0.0
        try:
            if path and where == "pc":
                seconds = await asyncio.to_thread(play_adhan_pc, path, float(p.get("volume", 100)))
            elif path:
                seconds = len(await asyncio.to_thread(decode_audio, path)) / ADHAN_RATE
        except Exception:
            log.exception("adhan playback failed")
        if seconds:
            adhan_until = time.time() + seconds
            voice.hold(seconds + 2)                 # the adhan must not trigger "Hey Jarvis"
        audio = f"/adhan/{quote(path.name)}" if path and where == "phone" else ""
        await self.send_all({"type": "prayer", "name": prayer.spoken(name), "ar": prayer.ARABIC.get(name, ""),
                             "time": prayer.clock(at), "audio": audio, "seconds": round(seconds)})
        await self.event("prayer", f"{prayer.spoken(name)} {prayer.clock(at)}{' (test)' if test else ''}"
                                   + (f": adhan on {where}" if seconds else ""))
        log.info("prayer alert %s %s (adhan %s, %.0fs)", name, prayer.clock(at), where, seconds)
        await self.push_settings()                  # next prayer in the phone header

    async def stop_adhan(self) -> None:
        global adhan_until
        pc_stop("adhan")
        adhan_until = 0.0
        voice.hold(0)
        voice._cooldown_until = time.time() + 0.5
        await self.send_all({"type": "prayer_done"})

    async def push_settings(self) -> None:
        await self.send_all(self.settings_msg())

    async def drive_phone_space(self, gb) -> str:
        """Jarvis's drive_phone_space: how much of the desk phone's own storage Drive may use (routes_net.set_phone_gb)."""
        import routes_net
        try:
            return routes_net.set_phone_gb(gb if gb not in (None, "") else "auto")
        except ValueError as e:
            return str(e)

    async def old_chats(self, days) -> str:
        """Jarvis's old_chats: how long his chats are kept when nobody uses them (settings chats.delete_after_days,
        0 = forever; /admin → Jarvis → Settings → Brain → Chats). No days = say the current setting."""
        import routes_chat
        cur = int((settings.get("chats") or {}).get("delete_after_days") or 0)
        if days in (None, ""):
            return ("Chats are kept forever." if not cur else
                    f"Chats not used for {cur} day{'s' * (cur != 1)} are deleted.")
        try:
            want = float(days)
        except (TypeError, ValueError):
            return "Say a number of days, or never."
        if not 0 <= want <= 3650:
            return "Pick 0 (keep them forever) to 3650 days."
        settings["chats"]["delete_after_days"] = int(round(want))
        save_settings(settings)
        await self.push_settings()
        gone = await asyncio.to_thread(routes_chat.prune)
        n = settings["chats"]["delete_after_days"]
        if not n:
            return "Chats are kept forever now."
        return (f"Chats not used for {n} day{'s' * (n != 1)} will be deleted."
                + (f" {gone} old chat{'s' * (gone != 1)} deleted now." if gone else ""))

    async def set_talk_mode(self, mode: str) -> str:
        """Talk / Type (2026-12-05, user: "change if I talk or type, because sometimes I don't put my headphones on").
        Type = the mic stops listening for "Hey Jarvis" and Jarvis answers in text only (no sound); chimes for timers
        and reminders still play. The tray icon shows which one (tray.py); Talk turns both back on."""
        mode = "type" if str(mode).lower().startswith(("type", "text", "quiet", "silent", "write")) else "talk"
        settings["talk_mode"] = mode
        save_settings(settings)
        voice.enabled = mode == "talk"
        if mode == "type":
            self._speech_gen += 1                     # stop anything he's saying now
            await self.send_all({"type": "audio_stop"})
            try:
                pc_stop("speech")
            except Exception:
                log.exception("stopping speech for Type mode failed")
        await self.voice_state(voice.state if voice.enabled else "off", {})
        await self.push_settings()
        await self.event("voice", "Type mode: no mic, answers as text" if mode == "type" else "Talk mode: listening and speaking")
        return ("Okay, type mode: I won't listen or speak, I'll answer in text." if mode == "type"
                else "Okay, talk mode: I'm listening and I'll answer out loud.")

    async def set_speaker(self, where: str) -> str:
        settings["speaker"] = "phone" if where == "phone" else "pc"
        save_settings(settings)
        return "I'll speak from the phone." if settings["speaker"] == "phone" else "I'll speak from the PC."

    # ------------------------------------------------------------ PC sound out of the phone speaker
    async def phone_audio(self, on: bool | None = None) -> str:
        """on: True / False / None = toggle."""
        if on is None:
            on = not pc_audio.on
        if on and not self.clients:
            return "The phone panel isn't open, so I can't play the sound there."
        text = await (pc_audio.start() if on else pc_audio.stop())
        actions.MEDIA_HOOK = phone_media_key if pc_audio.on else None
        await self.send_all(self.pcaudio_msg())
        await self.event("pcaudio", text)
        return text

    def pcaudio_msg(self) -> dict:
        return {"type": "pcaudio", "on": pc_audio.on, "rate": pc_audio.rate, "device": pc_audio.device}

    # ------------------------------------------------------------ "turn off the PC" (confirm, then a 10 s countdown)
    async def request_power(self, kind: str) -> str:
        cid = str(next(self._ids))
        label = "Restart" if kind == "restart" else "Shut down"
        self.pending = {cid: {"kind": "power", "power": kind, "expires": time.time() + 30}}
        await self.send_all({"type": "confirm", "id": cid, "ok": label, "title": f"{label} the PC?",
                             "text": "Save your work first.\nSay “yes” or tap the button (30 s)."})
        asyncio.create_task(self._expire_confirm(cid, 30))
        return f"{label} the PC? Say yes to confirm."

    # ------------------------------------------------------------ Jarvis: "end Chrome", "clean up my PC" (confirm first)
    async def request_pc_fix(self, do: str, target: str, title: str, text: str) -> str:
        """End task / clean asked by voice: a Yes on the phone (or "yes") first, like power (2026-12-07)."""
        cid = str(next(self._ids))
        self.pending = {cid: {"kind": "pcfix", "do": do, "target": target, "expires": time.time() + 30}}
        ok = "End" if do == "end_app" else "Clean"
        await self.send_all({"type": "confirm", "id": cid, "ok": ok, "title": title,
                             "text": text + "\nSay “yes” or tap the button (30 s)."})
        asyncio.create_task(self._expire_confirm(cid, 30))
        return title + " Say yes to confirm."

    async def _expire_confirm(self, cid: str, seconds: float) -> None:
        await asyncio.sleep(seconds)
        if cid in self.pending:                       # nobody answered: never shut down later by surprise
            self.pending.pop(cid, None)
            await self.send_all({"type": "confirm_done", "id": cid})

    async def _power(self, kind: str) -> str:
        if not await asyncio.to_thread(actions.pc_power, kind):
            await self.say("Windows refused the request.")
            return "Windows refused the request."
        self.power_until = time.time() + actions.POWER_DELAY + 1
        verb = "Restarting" if kind == "restart" else "Shutting down"
        await self.event("power", f"PC {kind} in {actions.POWER_DELAY} s (voice)")
        await self.send_all({"type": "power", "kind": kind, "seconds": actions.POWER_DELAY})
        await self.say(f"{verb} in {actions.POWER_DELAY} seconds. Say cancel to stop.")
        return f"{verb} the PC in {actions.POWER_DELAY} seconds. Say cancel to stop it."

    async def abort_power(self) -> str:
        self.power_until = 0.0
        ok = await asyncio.to_thread(actions.pc_power_abort)
        await self.send_all({"type": "power_done"})
        await self.event("power", "PC shutdown cancelled")
        return "Cancelled. The PC stays on." if ok else "Nothing to cancel."

    # ------------------------------------------------------------ confirm + run agent
    async def resolve_confirm(self, cid: str, ok: bool) -> str:
        """A Yes / No on a pending confirm (voice, the phone's button, a typed yes in Pocket chat) -> what was said."""
        req = self.pending.pop(cid, None)
        await self.send_all({"type": "confirm_done", "id": cid})
        if req is None:
            return ""
        if req.get("kind") == "power":
            if not ok:
                await self.say("Okay, the PC stays on.")
            elif time.time() > req["expires"]:
                await self.say("That request expired. Say it again if you still want it.")
            else:
                return await self._power(req["power"])
            return "Okay, the PC stays on." if not ok else "That request expired. Ask again if you still want it."
        if req.get("kind") == "pcfix":
            if not ok:
                await self.say("Okay, I left it.")
            elif time.time() > req["expires"]:
                await self.say("That request expired. Say it again if you still want it.")
            else:
                fn = pctools.end_app if req["do"] == "end_app" else pctools.clean
                out = await asyncio.to_thread(fn, req["target"])
                await self.event("pc", out)
                await self.say(out)
                return out
            return "Okay, I left it." if not ok else "That request expired. Ask again if you still want it."
        if not ok:
            await self.say("Cancelled.")
            return "Cancelled."
        who = "Codex" if req.get("agent") == "codex" else "Claude"
        await self.say(f"Sent to {who}. I'll tell you when it's done.")
        asyncio.create_task(self._run_agent(req, who))
        return f"Sent to {who}. The answer will show on the phone."

    async def _run_agent(self, req: dict, who: str) -> None:
        out = await asyncio.to_thread(agent_runner.run, req.get("agent", "claude"), req["prompt"],
                                      req.get("project"), req.get("profile", DEFAULT_PROFILE))
        await self.send_all({"type": "agent_result", "who": who, "prompt": req["prompt"], "text": out[:3000]})
        await self.say(f"{who} finished. The answer is on the screen.")

    # ------------------------------------------------------------ voice
    async def voice_state(self, state: str, extra: dict) -> None:
        await self.send_all({"type": "voice", "state": state, **extra})

    async def _answer(self, route: str, text: str, say: bool = True, short: bool = False) -> None:
        """An answer from one of _heard's own routes: a `reply [route]` line in hub.log like the brain's answers
        (before 2026-11-24 "Sound on the PC." / "Speak on the phone." / buttons had no answer in the log).
        short: say only "Done." for a plain success (routes_phone.done_only); the log keeps the whole answer."""
        log.info("reply [%s 0.0s] %r", route, (text or "")[:200])
        if say and text:
            await self.say(routes_phone.done_only(text) if short else text, route=route)

    async def heard(self, text: str, quiet: bool = False) -> None:
        """quiet: a typed request whose answer is shown but not spoken (POST /api/ask {"quiet": true})."""
        if quiet:
            self._quiet += 1
            try:
                return await self.heard(text)
            finally:
                self._quiet -= 1
        # the recording these words came from (voice.py): Gemini Live hears it itself, never a typed request
        rec = voice.last_pcm
        self._live_pcm = rec[1] if (rec and rec[0] == text and not self._quiet
                                    and settings.get("talk_mode") != "type") else None
        # a SPOKEN turn (voice.py; "" = it heard only noise): nonsense is dropped silently (brain._drop_noise)
        self._voice_turn = not self._quiet and (text == "" or bool(rec and rec[0] == text))
        fixed = fix_heard(apply_corrections(text))          # the user's corrections, then the built-in ones
        if fixed != text:
            log.info("corrected %r -> %r", text, fixed)
            text = fixed
        to_phone = False
        if not (SPEAK_PHONE.search(text) or SPEAK_PC.search(text) or PC_AUDIO_ON.search(text)):
            text, to_phone = split_phone_suffix(text)     # "..., phone" -> this answer plays on the phone
        self._reply_where = "phone" if to_phone else None
        try:
            await self._heard(text, to_phone)
        finally:
            self._reply_where = None

    async def _heard(self, text: str, to_phone: bool) -> None:
        await self.send_all({"type": "heard", "text": text + ("  📱" if to_phone else "")})
        if adhan_until > time.time() and STOP_ADHAN.search(text):
            await self.stop_adhan()
            await self._answer("adhan", "Stopped the adhan.", say=False)
            return
        wants_typing, first, lang = dictation_request_lang(text)
        if wants_typing:
            await self.dictation(True, first=first, replay=True, lang=lang)
            await self._answer("typing", "Typing mode on" + (f" ({lang})" if lang else ""), say=False)
            return
        if night_mod.Night.handle_phrase(text):
            await self.night_phrase(text)
            await self._answer("night", "Night mode phrase", say=False)
            return
        if PC_AUDIO_ON.search(text) or PC_AUDIO_OFF.search(text):
            await self._answer("pc sound", await self.phone_audio(
                bool(PC_AUDIO_ON.search(text)) and not PC_AUDIO_OFF.search(text)), short=True)
            return
        if SPEAK_PHONE.search(text) or SPEAK_PC.search(text):
            await self._answer("speaker", await self.set_speaker("phone" if SPEAK_PHONE.search(text) else "pc"),
                               short=True)
            return
        if self.power_until > time.time() and (NO.match(text) or STOP_ADHAN.search(text)
                                               or re.search(r"\b(cancel|abort|don't|wait)\b|لا|الغ", text, re.I)):
            await self._answer("power", await self.abort_power())
            return
        if approvals.snapshot():                  # a Claude Code permission prompt is on the phone
            verdict = ("always" if ALWAYS.match(text) else "allow" if ALLOW.match(text)
                       else "deny" if DENY.match(text) else None)
            if verdict:
                first = approvals.snapshot()[0]
                if verdict == "always" and not first.get("always"):
                    verdict = "allow"                 # nothing to remember for this kind (plans): just allow it
                    note = " I can't always allow this kind, so only this once."
                else:
                    note = ""
                a = approvals.decide_oldest(verdict)     # in the loop: it resolves an asyncio future
                if a:
                    said = {"always": f"Allowed. From now on I'll allow {a['always']} by myself.",
                            "allow": "Allowed.", "deny": "Denied."}[verdict]
                    await self._answer("approval", said + note + (" One more is waiting." if approvals.snapshot() else ""))
                    if verdict == "always":
                        await self.send_admins({"type": "approval_rules"})
                    return
        if self.pending:
            cid = next(iter(self.pending))
            if YES.match(text):
                await self.resolve_confirm(cid, True)
                await self._answer("confirm", "Yes", say=False)
                return
            if NO.match(text):
                await self.resolve_confirm(cid, False)
                await self._answer("confirm", "No", say=False)
                return
        b = button_for_phrase(text)
        if b:
            await self._answer("button", await routes_phone.run_button(b, "voice"), short=True)
            return
        if REPEAT.search(text) and len(text.split()) <= 12:
            last = self.last_reply
            if CANT_HEAR.search(text):
                await self.set_voice_volume("up")
            log.info("reply [repeat 0.0s] %r", last[:200])
            await self.say(last or "I haven't said anything yet.", route="repeat")
            return
        spoken: list[str] = []
        gen = self._speech_gen

        async def on_sentence(part: str) -> None:      # speak while the model is still writing
            if gen != self._speech_gen:                # "Jarvis" was said over it: stay quiet
                return
            spoken.append(part)
            await self.send_all({"type": "reply", "text": " ".join(spoken), "partial": True})
            await self.speak(part, gen)

        t0 = time.time()
        brain.unsure = voice.unsure                    # Whisper guessed these words: the LLM may say "didn't catch that"
        if brain.unsure:
            log.info("unsure transcript (Whisper fell back to sampling)")
        brain.live_audio, self._live_pcm = self._live_pcm, None   # Talks with Gemini Live: it hears this
        by_voice = brain.voice_turn = self._voice_turn
        self._voice_turn = False
        reply = await brain.handle(text, on_sentence)
        # heard -> answer pairs in hub.log (before 2026-11-18 only the admin page's memory had the answers)
        log.info("reply [%s %.1fs] %r", brain.route, time.time() - t0, reply[:200])
        if by_voice and text and brain.route not in ("", "ignored") and reply != NOT_UNDERSTOOD:
            try:                       # the chat list on the PC and the phone shows it (pocket_chat "Hey Jarvis" chats)
                import routes_chat
                routes_chat.chat().voice_turn(text, reply, brain.route, time.time() - t0)
            except Exception:
                log.exception("could not keep the voice turn in the chats")
        details = {"route": brain.route or "?", "secs": time.time() - t0}
        if brain.screen_reader:
            details["looked_at_screen"] = True
            if brain.route == "quick":
                details["source"] = brain.screen_reader
        if brain.silent:                 # typed text / pressed keys: no voice, no big overlay
            await self.send_all({"type": "toast", "text": reply, **details})
            return
        if brain.streamed:
            self.last_reply = reply
            await self.send_all({"type": "reply", "text": reply, **details})     # final text (history, phone)
        else:
            await self.say(routes_phone.done_only(reply), gen, **details)

    # ------------------------------------------------------------ dictation (type what I say)
    async def dictation(self, on: bool, first: str = "", replay: bool = False, discard: bool = False,
                        quiet: bool = False, lang: str | None = None) -> str:
        """Typing mode: everything said is typed at the cursor until "stop" (or the silence timeout).
        first: text that came with the command ("type hello" -> "hello"). replay: keep what was said
        while the command itself was being processed. discard: on stop, drop phrases not typed yet."""
        if on:      # "type in Arabic" -> Arabic until "stop"; plain "type" -> the default (English)
            voice.dict_lang = lang or settings.get("dictation_language", "en")
        voice.dict_timeout_min = float(settings.get("dictation_timeout_minutes", 10) or 0)
        if on:
            was = voice.state == "dictating"
            if not was:
                self._typed_last = ""
                await voice.start_dictation(replay=replay)
                asyncio.create_task(self.cue(CHIME_WAV))
            if first:
                await self.type_phrase(first)
            in_ar = " in Arabic" if voice.dict_lang == "ar" else ""
            text = f"Typing what you say{in_ar}. Say “stop” when you're done." if not was else f"Still typing{in_ar}."
        else:
            was = voice.state == "dictating"
            await voice.stop_dictation(discard=discard)
            text = "Stopped typing." if was else "Typing was off."
        await self.send_all({"type": "toast", "text": text})
        await self.event("voice", text)
        if not on and was and not quiet:
            await self.speak("Stopped typing.")
        return text

    async def dictation_timed_out(self) -> None:
        mins = settings.get("dictation_timeout_minutes", 10)
        text = f"Typing stopped: nothing was said for {mins:g} minutes."
        await self.send_all({"type": "toast", "text": text})
        await self.event("voice", text)

    async def type_phrase(self, text: str) -> None:
        text = format_dictation(text)
        if not text:
            return
        out = text + " "
        await asyncio.to_thread(actions.type_text, out)
        self._typed_last = out
        await self.event("dictation", text)

    async def dictated(self, text: str) -> None:
        """One dictated phrase: a command ("stop", "new line", "scratch that", "Jarvis, ..."), or text typed
        where the cursor is."""
        await self.send_all({"type": "heard", "text": text, "dictation": True})
        if DICTATE_OFF.match(text) or (voice.dict_lang == "ar" and DICTATE_OFF_AR.match(text)):
            await self.dictation(False, discard=True)
            return
        if DICTATE_ENTER.match(text):
            await asyncio.to_thread(actions.hotkey, "enter")
            self._typed_last = ""
            await self.event("dictation", "↵ Enter")
            return
        if DICTATE_PARA.match(text):
            await asyncio.to_thread(actions.hotkey, "enter")
            await asyncio.to_thread(actions.hotkey, "enter")
            self._typed_last = ""
            await self.event("dictation", "↵↵ New paragraph")
            return
        if DICTATE_UNDO.match(text):
            n = len(getattr(self, "_typed_last", "") or "")
            if n:
                await asyncio.to_thread(actions.press_times, "backspace", n)
                await self.event("dictation", f"⌫ removed “{self._typed_last.strip()}”")
                self._typed_last = ""
            return
        if DICTATE_AGAIN.match(text):                  # "Hey Jarvis" / "type" while typing: not text
            log.info("dictation: not typed %r (typing is already on)", text)
            await self.send_all({"type": "toast", "text": "Still typing. Say “stop” when you're done."})
            return
        m = DICTATE_CMD.match(text)
        if m:                                          # "Jarvis, open Chrome": a command, typing ends
            cmd = m.group("cmd").strip()
            await self.dictation(False, discard=True, quiet=True)
            await self.heard(cmd)
            return
        await self.type_phrase(text)

    async def cue(self, wav: bytes) -> None:
        """A short sound where Jarvis speaks (no TTS): wake chime, typing started."""
        try:
            if settings.get("speaker", "pc") == "phone":
                wav = scale_wav(wav, voice_volume("phone") / 250)
                await self.send_all({"type": "audio", "data": base64.b64encode(wav).decode()})
            else:
                await asyncio.to_thread(play_chime_pc, wav)
        except Exception:
            log.exception("cue sound failed")

    # ------------------------------------------------------------ night mode ("good night" / "good morning")
    async def night_phrase(self, text: str) -> None:
        if night_mod.GOOD_MORNING.match(text):
            if not night.active:
                await self.say("Good morning. " + await asyncio.to_thread(weather.report, "now"))
                return
            await night.leave("voice")
            await asyncio.sleep(1.5)                   # screen + page wake up before the greeting plays
            await self.say("Good morning. " + await asyncio.to_thread(weather.report, "now") + " " + prayer.next_text())
            return
        until = night.end_time()
        when = prayer.clock(until) if until else "morning"
        style = settings["night"].get("style", "off")
        line = (f"Good night. The panel is off until {when}." if style == "off"
                else f"Good night. I'll keep a dim clock until {when}.")
        await self.send_all({"type": "reply", "text": line})
        seconds = await self.speak(line)
        await asyncio.sleep(seconds + 0.4)             # let it finish before the screen (and its speaker) sleeps
        await night.enter("voice")

    async def night_enter(self, style: str, was: bool) -> None:
        if not was:
            await self.adopt_manual_brightness(entering_night=True)
        if pc_audio.on:
            await self.phone_audio(False)
        await self.send_all({"type": "night", "on": True, "style": style,
                             "until": prayer.clock(night.until) if night.until else ""})
        await self.event("night", f"Night mode on ({'screen off' if style == 'off' else 'dim clock'})"
                                  + (f" until {prayer.clock(night.until)}" if night.until else ""))
        if not self.phone_linked:
            return
        if style == "off":
            await asyncio.to_thread(kiosk.sleep_phone)
        else:
            await asyncio.to_thread(phone.set_brightness, 1)

    async def night_leave(self) -> None:
        await self.send_all({"type": "night", "on": False})
        await self.event("night", "Night mode off")
        if self.phone_linked:
            await asyncio.to_thread(kiosk.wake_phone)
            await asyncio.to_thread(phone.set_brightness, kiosk.BRIGHTNESS)
        self._idle_dimmed = False

    # ------------------------------------------------------------ idle: the phone dims a little
    async def adopt_manual_brightness(self, entering_night: bool = False) -> None:
        """The user may move the brightness slider on the phone (quick panel). Before Sanad changes the
        brightness itself (idle dim, night), keep that value as the new normal so it isn't undone."""
        if getattr(self, "_idle_dimmed", False) or (night.active and not entering_night) or not self.phone_linked:
            return
        try:
            now = await asyncio.to_thread(phone.get_brightness)
        except Exception:
            return
        if now and now != kiosk.BRIGHTNESS:
            kiosk.BRIGHTNESS = now
            settings["phone"]["brightness"] = now
            save_settings(settings)
            log.info("phone brightness changed on the phone: %d (kept)", now)

    async def phone_idle(self, idle: bool) -> None:
        if night.active or not self.phone_linked or idle == getattr(self, "_idle_dimmed", False):
            return
        if idle:
            await self.adopt_manual_brightness()
        pct = int(settings["phone"].get("idle_dim", 50) or 100)
        self._idle_dimmed = idle
        if pct >= 100:
            return
        value = max(1, round(kiosk.BRIGHTNESS * pct / 100)) if idle else kiosk.BRIGHTNESS
        await asyncio.to_thread(phone.set_brightness, value)
        log.info("phone %s: brightness %d", "idle" if idle else "active", value)

    # ------------------------------------------------------------ timers ("set a timer for 10 minutes")
    def timers_list(self) -> list:
        return [[t["label"], int(t["at"] * 1000)] for t in sorted(self.timers, key=lambda t: t["at"])]

    async def add_timer(self, seconds: float, label: str = "") -> str:
        seconds = max(5, min(float(seconds), 24 * 3600))
        t = {"id": next(self._ids), "at": time.time() + seconds, "label": label.strip()[:40], "secs": seconds}
        self.timers.append(t)
        asyncio.create_task(self._timer_wait(t))
        await self.push_settings()
        await self.event("timer", f"Timer {fmt_duration(seconds)}" + (f": {t['label']}" if t["label"] else ""))
        return f"Timer set for {fmt_duration(seconds)}" + (f" for {t['label']}." if t["label"] else ".")

    async def cancel_timers(self) -> str:
        n = len(self.timers)
        self.timers.clear()
        await self.push_settings()
        return "Timer cancelled." if n == 1 else f"{n} timers cancelled." if n else "There's no timer running."

    def timer_left(self) -> str:
        if not self.timers:
            return "There's no timer running."
        t = min(self.timers, key=lambda x: x["at"])
        return f"{fmt_duration(t['at'] - time.time())} left" + (f" on {t['label']}." if t["label"] else ".")

    async def _timer_wait(self, t: dict) -> None:
        await asyncio.sleep(max(0, t["at"] - time.time()))
        if t not in self.timers:                       # cancelled
            return
        self.timers.remove(t)
        await self.push_settings()
        text = f"Time's up: {t['label']}." if t["label"] else f"Time's up. Your {fmt_duration(t['secs'])} timer is done."
        await self.event("timer", text)
        await self.cue(CHIME_WAV)
        await asyncio.sleep(0.4)
        await self.say(text)

    # ------------------------------------------------------------ reminders at a clock time (hub/reminders.py)
    async def reminders_changed(self) -> None:
        await self.push_settings()

    async def reminder_due(self, r: dict, now: float) -> None:
        if now - r["at"] > reminders.MISSED_KEEP_H * 3600:
            log.info("reminder dropped, %.1f h late: %r", (now - r["at"]) / 3600, r.get("label"))
            return
        text = reminders.due_text(r, now)
        log.info("reminder due (%.0f s late): %s", now - r["at"], text)
        await self.event("timer", text)
        await self.cue(CHIME_WAV)
        await asyncio.sleep(0.4)
        await self.say(text)

    async def say(self, text: str, gen: int | None = None, *, route: str = "", secs: float = 0.0,
                  source: str = "", looked_at_screen: bool = False) -> None:
        if gen is not None and gen != self._speech_gen:     # the user said "Jarvis" over this answer
            return
        if not text.startswith(("Sorry, I didn't catch", "I haven't said")):
            self.last_reply = text                          # "repeat that" says it again
        msg = {"type": "reply", "text": text}
        if route:
            msg.update(route=route, secs=secs)
        if source:
            msg["source"] = source
        if looked_at_screen:
            msg["looked_at_screen"] = True
        await self.send_all(msg)
        gen = self._speech_gen if gen is None else gen
        for part in tts.split_for_speech(text):             # the first clause plays while the rest is made
            if gen != self._speech_gen:                     # "Jarvis" said over it: the rest isn't said
                return
            await self.speak(part, gen)

    async def set_voice_volume(self, change: str = "", percent: int | None = None) -> str:
        """Jarvis's OWN loudness (not the PC volume): "speak louder", "lower your voice", "your volume to 300"."""
        where = settings.get("speaker", "pc")
        key = "voice_volume_phone" if where == "phone" else "voice_volume"
        cur = int(settings.get(key) or settings.get("voice_volume") or 250)
        new = int(percent) if percent else cur + (50 if change == "up" else -50 if change == "down" else 0)
        new = max(25, min(400, int(round(new / 25) * 25)))
        settings[key] = new
        save_settings(settings)
        await self.event("voice", f"Jarvis loudness on the {where}: {new}%")
        if new == cur:
            return "That's already my loudest." if new >= 400 else "That's already my quietest." if new <= 25 else "Okay."
        return f"Okay, I'm {'louder' if new > cur else 'quieter'} now."

    async def stop_speaking(self, why: str = "you said Jarvis") -> None:
        """Barge-in: "(Hey) Jarvis" while he talks. Silence at once on the PC and the phone; the rest of the
        answer being written is dropped too (speak/say compare the generation)."""
        self._speech_gen += 1
        self._speech_until = 0.0
        voice.talking_until = 0.0
        self.barged_at = time.time()     # brain: a short "stop" said right after this is about his voice
        if self._speech is not None:
            while not self._speech.empty():
                self._speech.get_nowait()
        await self.send_all({"type": "audio_stop"})
        try:
            pc_stop("speech", "chime")
        except Exception:
            log.exception("stopping PC speech failed")
        await self.event("voice", f"Stopped talking ({why})")

    async def wake_cue(self) -> None:
        """Short soft chime the moment "Hey Jarvis" is heard, so the user knows we're listening."""
        if live.on() and not call.active:          # his reply may be a quick line in the Gemini voice: open it now
            asyncio.create_task(reader.warm())
        if not settings.get("wake_sound", True):
            return
        await self.cue(CHIME_WAV)

    async def answer_nothing(self) -> float:
        """Only "Hey Jarvis" was said: answer "Yes?" and return how long it takes, so voice listens right after."""
        await self.send_all({"type": "reply", "text": "Yes?"})
        return await self.speak("Yes?")

    async def speak(self, text: str, gen: int | None = None, kokoro: str | None = None) -> float:
        """Synthesize now, play after whatever is already queued (sentences stay in order).
        Returns seconds until this clip has finished playing (0 if nothing is played).
        gen: the speech generation the answer started in; "Jarvis" since then (stop_speaking) = don't say it.
        kokoro: a Kokoro voice just this once (AI models → Voice → Hear him). Not `voice`: that's the listener."""
        if voice.state == "dictating" or self._quiet or settings.get("talk_mode") == "type":
            return 0.0                              # typing what the mic hears / a quiet typed request / Type mode
        gen = self._speech_gen if gen is None else gen
        if gen != self._speech_gen:
            return 0.0
        where = self._reply_where or settings.get("speaker", "pc")
        if kokoro is None and (live.on() or call.active):  # Talks with Gemini: ONE voice, his too (gemini_live.Reader)
            try:
                pcm = await reader.read(text)
                if gen != self._speech_gen:
                    return 0.0
                loud = await asyncio.to_thread(gemini_live.louder, pcm, voice_volume(where) / 100)
                return await self._queue_wav(gemini_live.wav(loud), where, gen, barge="jarvis" not in text.lower())
            except asyncio.CancelledError:
                raise
            except Exception as e:
                log.info("Gemini voice couldn't say %r (%s): Kokoro says it", text[:60], str(e)[:120])
        try:
            wav = await asyncio.to_thread(tts.speak, text, voice_volume(where) / 100, kokoro)
            if gen != self._speech_gen:            # interrupted while Piper was synthesizing
                return 0.0
            return await self._queue_wav(wav, where, gen, barge="jarvis" not in text.lower())
        except Exception:
            log.exception("tts failed")
            return 0.0

    async def _queue_wav(self, wav: bytes, where: str, gen: int, barge: bool = True) -> float:
        """Play after whatever is already queued (Kokoro sentences and Gemini Live pieces share this queue)."""
        with wave.open(io.BytesIO(wav)) as w:
            seconds = w.getnframes() / w.getframerate()
        now = time.time()
        self._speech_until = max(now, self._speech_until) + seconds
        voice.hold(self._speech_until - now + 1.0)       # don't wake on our own voice
        if barge:                                        # ..but "Jarvis" now stops it (barge-in), unless
            voice.talking_until = self._speech_until     # he says his own name (the phone mic hears him)
        if self._speech is None:
            self._speech = asyncio.Queue()
            asyncio.create_task(self._speech_worker())
        await self._speech.put((wav, where, gen))
        # The panel animates for queued speech on either output. audio_stop clears it on interruption.
        await self.send_all({"type": "talking", "ms": int((self._speech_until - now) * 1000)})
        return max(0.0, self._speech_until - time.time())

    async def play_pcm(self, pcm: bytes, rate: int, gen: int | None = None) -> float:
        """A piece of Gemini Live's voice (16-bit mono PCM), at Jarvis's loudness, where he speaks."""
        if voice.state == "dictating" or self._quiet or settings.get("talk_mode") == "type":
            return 0.0
        gen = self._speech_gen if gen is None else gen
        if gen != self._speech_gen:                  # "Jarvis" was said over it
            return 0.0
        where = self._reply_where or settings.get("speaker", "pc")
        loud = await asyncio.to_thread(gemini_live.louder, pcm, voice_volume(where) / 100)
        return await self._queue_wav(gemini_live.wav(loud, rate), where, gen)

    async def set_talk_with(self, engine: str, gvoice: str = "", model: str = "") -> str:
        """Voice / AI models page: Jarvis talks through Gemini Live, or with Sanad's own brains + Kokoro."""
        g = settings.setdefault("gemini", dict(gemini_live.DEFAULTS))
        if gvoice:
            match = next((v for v in gemini_live.VOICE_NAMES if v.lower() == gvoice.strip().lower()), "")
            if not match:
                return "I don't know a Gemini voice called " + gvoice + ". Pick one in Jarvis → Settings → Voice."
            g["voice"] = match
        if model in gemini_live.MODEL_IDS:
            g["model"] = model
        if engine == "gemini":
            if not gemini_live.ready():
                save_settings(settings)
                return "Gemini Live needs its key first: Home → Setup → Gemini key, or put it in sanad/gemini.key."
            g["talk"] = True
        elif engine == "sanad":
            g["talk"] = False
        save_settings(settings)
        await live.close()                              # the next turn opens a session with the new choice
        await reader.close()
        await self.push_settings()
        await self.event("brain", "Talks with: " + ("Gemini Live (" + g["voice"] + ")" if g.get("talk") else "Sanad voice"))
        if engine == "gemini":
            return f"Okay, I'm talking through Gemini Live now, with the {g['voice']} voice."
        if engine == "sanad":
            return "Okay, back to my own voice and brains."
        return "Okay, Gemini's voice is " + g["voice"] + " now." if gvoice else "Okay."

    # ------------------------------------------------------------ live call with Gemini (gemini_live.LiveCall)
    async def start_call(self) -> str:
        """"Hey Jarvis, live": from now on everything said goes to Gemini Live, no wake word, until bye."""
        if call.active:
            return "We're already on a live call. Just talk."
        if not voice.enabled or voice.state in ("off", "loading") or settings.get("talk_mode") == "type":
            return "Turn on Jarvis listening first, then say: Hey Jarvis, live."
        if not gemini_live.ready():
            return "A live call needs a Gemini key first: Home → Setup → Gemini Live voice."
        if voice.state == "dictating":
            await self.dictation(False, quiet=True)
        try:
            await call.start()
        except gemini_live.Failed as e:
            log.warning("live call: %s", e)
            await self.event("voice", "Live call failed: " + str(e)[:160])
            return "I couldn't start the live call: " + str(e)[:160]
        voice.talking_until = max(voice.talking_until, time.time() + 0.6)   # the chime (+ his voice) isn't sent
        await voice.start_call()
        asyncio.create_task(self.cue(CHIME_WAV))
        text = f"Live call with Gemini ({live.voice()} voice). Just talk; say bye to hang up."
        await self.send_all({"type": "toast", "text": text})
        await self.event("voice", "Live call with Gemini started")
        return text

    async def end_call(self) -> str:
        if not call.active:
            return "There's no live call right now."
        await call.stop("hung up")
        return "Call ended."

    async def call_ended(self, why: str = "") -> None:
        """LiveCall stopped (bye, hang up, quiet, Gemini dropped it): the mic goes back to "Hey Jarvis"."""
        await voice.stop_call()
        text = "Live call ended" + (f" ({why})" if why and why != "hung up" else "") + "."
        await self.send_all({"type": "toast", "text": text})
        await self.event("voice", text)
        if why.startswith("Gemini dropped"):
            await self.say("Sorry, Gemini dropped the call.")
        elif why != "you said bye":            # bye: his goodbye is still playing; else a chime says it's over
            asyncio.create_task(self.cue(CHIME_WAV))

    async def call_interrupted(self) -> None:
        await self.stop_speaking("you talked over Gemini")

    async def call_turn(self, user: str, reply: str, secs: float) -> None:
        """One exchange of a live call: shown on the phone and /admin, kept in the chats, memory and diary like a
        spoken turn (Gemini already said it out loud)."""
        if user:
            await self.send_all({"type": "heard", "text": user})
        log.info("reply [gemini call %.1fs] %r -> %r", secs, user[:120], reply[:200])
        if reply:
            self.last_reply = reply
            await self.send_all({"type": "reply", "text": reply, "route": "gemini", "secs": secs})
        if not (user and reply):
            return
        try:
            brain.remember(user[:1000], reply[:1500])
            journal.add(user, reply, "gemini")
            import routes_chat
            routes_chat.chat().voice_turn(user, reply, "gemini", secs)
        except Exception:
            log.exception("could not keep the call turn")

    async def _speech_worker(self) -> None:
        while True:
            wav, where, gen = await self._speech.get()
            if gen != self._speech_gen:                 # interrupted: drop what was still queued
                continue
            try:
                if where == "phone":
                    log.info("spoke on phone (%d KB)", len(wav) // 1024)
                    await self.send_all({"type": "audio", "data": base64.b64encode(wav).decode()})  # phone queues it
                else:
                    await asyncio.to_thread(play_on_pc, wav)
            except Exception:
                log.exception("playback failed")


ui = UIHub()
night = night_mod.Night(lambda: settings["night"], ui.night_enter, ui.night_leave)
agents = Agents(notify=ui.push_state)
ui.agents = agents
brain = Brain(ui)
live = gemini_live.LiveTalk(ui, brain, lambda: settings.get("gemini") or {})   # Talks with: Gemini Live
brain.live = live
call = gemini_live.LiveCall(live, ui)              # "Hey Jarvis, live": a live call, no wake word until bye
reader = gemini_live.Reader(live)                  # his other lines in the same Gemini voice (speak)


# ---------------------------------------------------------------- ideas taken from PhoneBox
async def on_approvals(items: list, new: dict | None) -> None:
    """Pending Claude Code permission prompts changed (new = the one that just arrived)."""
    await ui.send_all({"type": "approvals", "items": items})
    if new:
        await ui.event("approval", f"Claude ({new['profile']}) asks: {new['title']} in {new['project']}")
        if settings["approvals"].get("sound", True):
            asyncio.create_task(ui.cue(CHIME_WAV))


async def on_learned() -> None:
    """Facts Jarvis learned that wait for Keep / Skip (learn.py) → phone bar + /admin Memory card."""
    await ui.send_all({"type": "learned", "items": learn.pending(), "mode": learn.mode()})


def _learn_changed() -> None:                    # any thread
    if MAIN_LOOP and MAIN_LOOP.is_running():
        MAIN_LOOP.call_soon_threadsafe(lambda: asyncio.create_task(on_learned()))


async def me_scan_loop() -> None:
    """The Me folder (me.py): rescan projects + AI skills at start and every me.SCAN_EVERY (files only, free)."""
    await asyncio.sleep(5)
    while True:
        try:
            await asyncio.to_thread(me.ensure)
            await asyncio.to_thread(me.scan, True)
        except Exception:
            log.exception("me scan")
        await asyncio.sleep(me.SCAN_EVERY)


async def chats_prune_loop() -> None:
    """Jarvis's chats not used for settings chats.delete_after_days go (routes_chat.prune; 0 = keep them all)."""
    await asyncio.sleep(60)
    while True:
        try:
            import routes_chat
            await asyncio.to_thread(routes_chat.prune)
        except Exception:
            log.exception("chats prune")
        await asyncio.sleep(3600)


async def learn_loop() -> None:
    """When Jarvis has been quiet for a while, read the queued conversations for lasting facts (learn.py)."""
    while True:
        await asyncio.sleep(20)
        if not learn.ready() or voice.state in ("recording", "thinking"):
            continue
        batch = learn.take_batch()
        try:
            system, user = await asyncio.to_thread(learn.build_prompt, batch)
            out = await brain.extract_facts(system, user)
        except Exception:
            log.exception("learning failed")
            out = None
        if out is None:                          # no model free now: try again in a few minutes
            learn.put_back(batch)
            await asyncio.sleep(300)
            continue
        new = await asyncio.to_thread(learn.offer, learn.parse(out))
        log.info("learning: %d exchange(s) read, %d new fact(s)", len(batch), len(new))
        for item in new:
            await ui.event("memory", ("Learned: " if learn.mode() == "auto" else "Learned (Keep / Skip?): ") + item["text"])
        if new and learn.mode() == "auto":
            await ui.toast("Learned: " + new[0]["text"] + (f" (+{len(new) - 1})" if len(new) > 1 else ""))


async def on_quota() -> None:
    await ui.send_all({"type": "quota", "profiles": quota.snapshot()})


async def on_media(state: dict | None) -> None:
    await ui.send_all({"type": "media", "media": state})


pc_audio = pcaudio.PCAudio()
MAIN_LOOP: asyncio.AbstractEventLoop | None = None


def phone_media_key(key: str, times: int) -> str:
    """actions.MEDIA_HOOK while PC sound plays on the phone (runs in a worker thread): the PC is muted,
    so volume keys move the phone's media volume and mute silences the phone stream."""
    if key == "mute":
        asyncio.run_coroutine_threadsafe(ui.send_all({"type": "pcaudio_mute"}), MAIN_LOOP)
        return "Phone sound mute toggled."
    code = "KEYCODE_VOLUME_UP" if key == "volume_up" else "KEYCODE_VOLUME_DOWN"
    kiosk.sh("; ".join([f"input keyevent {code}"] * max(1, min(int(times or 1), 15))))
    return "Phone volume up." if key == "volume_up" else "Phone volume down."


async def pcaudio_watch_loop() -> None:
    """The phone page went away (unplugged, Chrome closed, phone asleep): give the PC its sound back."""
    missing = 0
    while True:
        await asyncio.sleep(5)
        if not pc_audio.on:
            missing = 0
            continue
        missing = 0 if (pc_audio.clients and ui.clients) else missing + 5
        if missing >= 15:
            log.info("phone audio: no phone page for 15 s, sound back to the PC")
            await ui.phone_audio(False)


approvals = Approvals(notify=on_approvals)
quota = Quota(notify=on_quota)
quota.enabled = bool(settings["quota"].get("enabled"))
now_playing = NowPlaying(notify=on_media)
ui.quota, ui.now_playing = quota, now_playing        # read by Brain.quick ("what's playing", "Claude usage")
onair_state: dict = {"mic": [], "cam": [], "discord": None}     # discord: "live" | "muted" | None (not in a call)


async def on_sounds(state: dict) -> None:
    await ui.send_all({"type": "sounds", **state})

board = soundboard.Soundboard(notify=on_sounds)       # Safi's sounds -> Discord (VB-Cable) + headphones, Krisp off


async def play_sound(sid: str) -> str:
    board.krisp_enabled = bool(settings["soundboard"].get("krisp", False))
    return await board.play(sid)


async def play_sound_named(name: str) -> str:
    sounds = await asyncio.to_thread(board.sounds)
    clip = soundboard.find_by_name(name, sounds)
    if clip is None:
        if not sounds:
            return "No sounds in Safi yet"
        n = soundboard.sound_number(name)
        if n is not None:
            return f"There's no sound number {n}, the soundboard has {len(sounds)}."
        return f"There's no sound called {name} in the soundboard."
    if clip["id"] in board.playing:          # by voice "play" always plays (a second tap on the phone stops it)
        await board.play(clip["id"])         # this call stops it ...
    return await play_sound(clip["id"])      # ... and this one starts it again


async def open_soundboard() -> str:
    sounds = await asyncio.to_thread(board.sounds)
    await ui.send_all({"type": "soundboard", "sounds": sounds, **board.state()})
    return f"Soundboard ({len(sounds)} sounds)" if sounds else "No sounds in Safi yet"


async def special_action(action: str, args: dict) -> str | None:
    """Actions that run in the hub itself (not actions.py). None = not one of them."""
    if action == "webcam_mode":
        return await ui.webcam(bool(args.get("on", True)))
    if action == "dictation":
        return await ui.dictation(voice.state != "dictating")
    if action == "phone_audio":
        return await ui.phone_audio()
    if action == "soundboard":
        return await open_soundboard()
    if action == "play_sound":
        return await play_sound(str(args.get("id") or ""))
    if action == "stop_sounds":
        return await board.stop()
    return None


async def onair_loop() -> None:
    """PC mic / camera in use → the phone header (only while a page is open)."""
    global onair_state
    while True:
        await asyncio.sleep(3)
        if not (ui.clients or ui.admins) or not settings["phone_ui"].get("onair", True):
            new = {"mic": [], "cam": []}
        else:
            try:
                new = await asyncio.to_thread(onair.read, settings.get("onair_ignore") or [])
            except Exception:
                log.exception("on air check failed")
                continue
        new["discord"] = onair_state.get("discord")       # owned by discord_loop
        if new != onair_state:
            if new["mic"] or new["cam"]:
                log.info("on air: mic %s, camera %s", new["mic"] or "-", new["cam"] or "-")
            onair_state = new
            await ui.send_all({"type": "onair", **new})


async def discord_loop() -> None:
    """Discord mic on / muted, read from its tray icon every second (discordmute.py) → the phone header."""
    global onair_state
    loop = asyncio.get_running_loop()
    fails = 0
    while True:
        await asyncio.sleep(1)
        new = None
        if (ui.clients or ui.admins) and settings["phone_ui"].get("onair", True):
            try:
                new = await loop.run_in_executor(discordmute.EXEC, discordmute.read)
                fails = 0
            except Exception:
                fails += 1
                if fails in (1, 30):
                    log.exception("discord mute check failed")
                await asyncio.sleep(min(fails, 30))
                continue
        if new != onair_state.get("discord"):
            log.info("discord mic: %s", new or "not in a call")
            onair_state = {**onair_state, "discord": new}
            await ui.send_all({"type": "onair", **onair_state})


def apply_brain(restart: bool = False) -> None:
    """Blocking (may start the Claude process): engine + model from settings."""
    b = settings["brain"]
    brain.chain = models.chain(b)                  # the AI models page's order; engine = #1
    brain.engine = b["engine"] = brain.chain[0]
    brain.set_vision((settings.get("vision") or {}).get("engine") or "claude")   # warms the eyes
    brain.local_model = b.get("local_model") or ""
    brain.groq_model = b.get("groq_model") if b.get("groq_model") in groq.MODELS else groq.DEFAULT
    if brain.engine.startswith("provider:"):
        threading.Thread(target=brain.claude.stop, daemon=True).start()
    elif brain.engine == "groq":
        threading.Thread(target=brain.claude.stop, daemon=True).start()
        log.info("brain: Groq %s (%s)", brain.groq_model, "key found" if groq.ready() else "NO KEY: sanad/groq.key")
    elif brain.engine == "claude":
        if restart:
            brain.claude.stop()
        brain.warm_claude(b.get("claude_model", "sonnet"))
        log.info("brain: Claude %s (kept open)", brain.claude.model)
    else:
        threading.Thread(target=brain.claude.stop, daemon=True).start()
        log.info("brain: local (%s)", brain.local_model or "first model in Bionic")
        brain.start_bionic()              # hidden, tray only: so the local model answers, not Claude


async def on_wake() -> None:
    await asyncio.gather(ui.wake_cue(), brain.preload())


voice = Voice(on_state=ui.voice_state, on_text=ui.heard, on_wake=on_wake, on_dictation=ui.dictated,
              on_nothing=ui.answer_nothing)
voice.on_dict_timeout = ui.dictation_timed_out
voice.arabic_ok = live.on                          # Gemini Live on: Arabic is heard as Arabic and goes to Gemini
voice.on_barge = ui.stop_speaking
voice.on_call_audio = call.send
pc_mic = pcmic.PCMic(_sd_lock)
voice.enabled = settings.get("talk_mode", "talk") != "type"   # Type mode: no listening


def mic_source() -> str:
    """Where Jarvis listens: "pc" or "phone" (the other source's audio is ignored)."""
    return "pc" if settings.get("mic") == "pc" else "phone"


def apply_mic() -> None:
    pc_mic.configure(mic_source() == "pc", settings.get("pc_mic_device") or "")


def pc_mic_paused() -> bool:
    """Jarvis sleeps with the panel in night mode "off" (same as the phone mic)."""
    return night.active and night.style == "off"


def open_panel() -> None:
    """Blocking: (re)open Sanad on the phone; at night (screen-off style) it goes back to sleep after."""
    kiosk.setup_and_open()
    if night.active:
        if night.style == "off":
            kiosk.sleep_phone()
        else:
            phone.set_brightness(1)


async def on_link_change(ok: bool) -> None:
    ui.phone_linked = ok
    log.info("phone link: %s", "up" if ok else "down")
    if ok:
        ui._idle_dimmed = False
        asyncio.create_task(asyncio.to_thread(open_panel))
        asyncio.create_task(learn_phone())


async def learn_phone() -> None:
    """Read which phone this is (device.py). A different phone from last time gets prepared and announced,
    so swapping phones needs no code or settings changes."""
    p = await asyncio.to_thread(device.probe)
    if not p:
        return
    is_new = device.remember(p)
    log.info("phone: %s", device.summary(p))
    routes_net.apply_phone_quota()                                   # "auto" Drive space follows the phone's size
    if is_new:
        done = await asyncio.to_thread(device.prepare, p)
        device.remember(p)                                # watchdog flag may have changed
        await ui.event("phone", f"New phone: {device.summary(p)}. " + "; ".join(done) + ".")


def on_power(kind: str) -> None:
    """Runs on the power thread (power.py). Shutdown must finish within a few seconds."""
    p = settings.get("power", {})
    if kind in ("shutdown", "suspend") and pc_audio.on and MAIN_LOOP:
        try:                                    # unmute the PC before it goes away
            asyncio.run_coroutine_threadsafe(ui.phone_audio(False), MAIN_LOOP).result(3)
        except Exception:
            log.exception("phone audio off before %s failed", kind)
    if kind in ("shutdown", "suspend") and p.get("follow_shutdown", True):
        kiosk.sleep_phone()
    elif kind == "resume" and p.get("follow_shutdown", True):
        def later():
            time.sleep(6)                       # USB / adb come back a moment after wake
            open_panel()
        threading.Thread(target=later, daemon=True).start()
    elif kind == "display_off" and p.get("follow_display"):
        kiosk.sleep_phone()
    elif kind == "display_on" and p.get("follow_display") and not (night.active and night.style == "off"):
        threading.Thread(target=kiosk.wake_phone, daemon=True).start()


async def night_loop() -> None:
    while True:
        try:
            await night.tick()
        except Exception:
            log.exception("night mode tick failed")
        await asyncio.sleep(30)


async def mic_watch_loop() -> None:
    """The phone page is open but no mic audio arrives (recorder stalled, permission hiccup): ask it to restart
    the mic. Skipped while the screen is meant to be off (night, webcam, Jarvis switched off)."""
    asked = 0.0
    while True:
        await asyncio.sleep(30)
        if mic_source() != "phone" or not ui.clients or not voice.enabled or cam.on                 or (night.active and night.style == "off"):
            continue
        quiet = time.time() - (voice.last_audio or START_TS)
        if quiet > 90 and time.time() - asked > 180:
            asked = time.time()
            log.warning("no mic audio from the phone for %.0f s; asking the page to restart its mic", quiet)
            await ui.send_all({"type": "mic_restart"})


async def screen_keep_loop() -> None:
    """The panel screen stays on: undo Samsung lowering the screen timeout (kiosk.keep_awake), and reopen the panel
    if its page is gone. Not while the screen is meant to be off (night "off" style, webcam, PC asleep)."""
    gone_since = 0.0
    while True:
        await asyncio.sleep(60)
        if not ui.phone_linked or (night.active and night.style == "off"):
            gone_since = 0.0
            continue
        try:
            await asyncio.to_thread(kiosk.keep_awake)
        except Exception:
            log.exception("phone screen timeout check failed")
        # 2026-11-25: right after a phone boot Play auto-updated Chrome; the install killed Chrome 15 s after the
        # kiosk opened the panel and the phone sat on its home screen. No page socket for 2 checks = reopen it.
        if ui.clients or kiosk.paused or kiosk.asleep or cam.on or time.time() - kiosk.opened_at < 120:
            gone_since = 0.0
            continue
        if not gone_since:
            gone_since = time.time()
        elif time.time() - gone_since >= 60:
            gone_since = 0.0
            log.warning("panel page not connected for a minute; reopening Sanad on the phone")
            try:
                await asyncio.to_thread(open_panel)
            except Exception:
                log.exception("reopening the panel failed")


async def idle_unload_loop() -> None:
    while True:
        await asyncio.sleep(60)
        minutes = float(settings.get("brain", {}).get("idle_unload_minutes", 10) or 0)
        if voice.state in ("recording", "thinking"):
            continue
        if await brain.unload_if_idle(minutes):
            await ui.event("brain", f"{brain.local_name()} unloaded after {minutes:g} min idle (GPU freed)")


async def pc_stats_loop() -> None:
    """CPU / GPU / RAM to the phone panel and /admin every 3 s, only while a page is open."""
    while True:
        await asyncio.sleep(3)
        if not (ui.clients or ui.admins) or not settings["phone_ui"].get("pc_stats", False):
            continue
        try:
            await ui.send_all(await asyncio.to_thread(pcstats.sample))
        except Exception:
            log.exception("pc stats failed")


async def pc_alert_loop() -> None:
    """Warnings on the phone panel when the PC runs hot, RAM stays full or a drive is almost full (pctools.Alerts,
    settings.pc_alerts; 2026-12-07). Every 20 s; drives every 5 min. Only the panel gets them (+ /admin's feed)."""
    n = 0
    while True:
        await asyncio.sleep(20)
        cfg = settings.get("pc_alerts") or {}
        if not cfg.get("enabled", True):
            pctools.alerts.check({}, [], cfg)
            continue
        try:
            s = await asyncio.to_thread(pcstats.sample)
            s["cpu_temp"] = (pcstats._dashboard or {}).get("cpu_temp")
            disks = None
            if n % 15 == 0:
                disks = (await asyncio.to_thread(pcstats.dashboard))["disks"]
            n += 1
            for a in pctools.alerts.check(s, disks, cfg):
                log.info("pc alert: %s: %s", a["title"], a["text"])
                await ui.send_all({"type": "pc_alert", **a})
                await ui.event("pc", f"{a['title']}: {a['text']}")
        except Exception:
            log.exception("pc alert check failed")


# ---------------------------------------------------------------- buttons: two states + live values (deck.py)
toggles = deck.Toggles(BUTTON_STATES_FILE)
_deck_sent: dict = {"states": None, "vars": None}


def deck_live() -> dict:
    """What the live two-state buttons follow (deck.LIVE_STATES)."""
    st = now_playing.state or {}
    return {"webcam": bool(cam.on), "dictation": voice.state == "dictating", "pc_sound": bool(pc_audio.on),
            "playing": bool(st.get("playing")), "night": bool(night.active),
            "listening": bool(voice.enabled) and voice.state != "off",
            "discord_muted": onair_state.get("discord") == "muted", "muted": bool(_deck_sent.get("muted"))}


def deck_states(buttons: list | None = None) -> dict:
    return deck.states(routes_phone.load_buttons() if buttons is None else buttons, deck_live(), toggles)


async def push_deck_states(force: bool = False) -> None:
    """Lit / not lit of every two-state button → the phone, only when something changed."""
    try:
        now = deck_states()
    except Exception:
        log.exception("button states failed")
        return
    if force or now != _deck_sent["states"]:
        _deck_sent["states"] = now
        await ui.send_all({"type": "button_states", "states": now})


def _volume() -> tuple[int | None, bool | None]:
    def read():
        v = pcaudio._endpoint()
        return round(v.GetMasterVolumeLevelScalar() * 100), bool(v.GetMute())
    try:
        return pcaudio._com.submit(read).result(3)
    except Exception:
        return None, None


async def deck_loop() -> None:
    """Every second: two-state buttons; every 3 s: live values in labels ({cpu}, {volume}…), only while a page
    is open and only the values some label uses."""
    n = 0
    while True:
        await asyncio.sleep(1)
        if not (ui.clients or ui.admins):
            _deck_sent["states"] = _deck_sent["vars"] = None      # a new page gets everything again
            continue
        n += 1
        try:
            buttons = routes_phone.load_buttons()
        except Exception:
            continue
        used = deck.vars_used(buttons) & set(deck.HUB_VARS)
        if n % 3 == 0 and (used or any(b.get("state") == "muted" for b in deck.walk(buttons))):
            try:
                pc = await asyncio.to_thread(pcstats.sample) if used & {"cpu", "ram", "gpu", "gpu_temp", "vram"} else None
                vol, muted = await asyncio.to_thread(_volume)
                _deck_sent["muted"] = muted
                vals = deck.hub_vars(pc, vol, muted, now_playing.state)
                if vals != _deck_sent["vars"]:
                    _deck_sent["vars"] = vals
                    await ui.send_all({"type": "vars", "vars": vals})
            except Exception:
                log.exception("button values failed")
        await push_deck_states()


async def prayer_loop() -> None:
    """Fire the alert within 2 minutes after each prayer time; refresh the phone's next-prayer list."""
    fired: set[str] = set()
    last_push = time.time()
    while True:
        await asyncio.sleep(10)
        if time.time() - last_push > 1800:
            last_push = time.time()
            await ui.push_settings()
        if not settings["prayer"].get("enabled", True):
            continue
        now = datetime.now()
        for name, at in prayer.times(now.date()):
            key = f"{at:%Y-%m-%d} {name}"
            if name != "Sunrise" and 0 <= (now - at).total_seconds() < 120 and key not in fired:
                fired.add(key)
                asyncio.create_task(ui.prayer_alert(name, at))


async def reminders_loop() -> None:
    """Say each reminder when its time comes (and, after the PC was off, the ones missed less than 12 h ago)."""
    while True:
        try:
            now = time.time()
            due = await asyncio.to_thread(reminders.pop_due, now)
            for r in due:
                await ui.reminder_due(r, now)
            if due:
                await ui.push_settings()
        except Exception:
            log.exception("reminders loop")
        await asyncio.sleep(5)


quiet_resets = drive_mod.quiet_resets   # also on the Drive servers' own loops


@asynccontextmanager
async def lifespan(app: FastAPI):
    global MAIN_LOOP
    MAIN_LOOP = asyncio.get_running_loop()
    MAIN_LOOP.set_exception_handler(quiet_resets)
    import loopwatch
    loopwatch.start(MAIN_LOOP)              # logs what blocks the loop (it made the phone's PC sound stutter)
    await asyncio.to_thread(pcaudio.restore_after_crash)
    try:                                    # Share's old folder -> Drive's (one place, 2026-12-05)
        import share as share_mod
        moved = await asyncio.to_thread(share_mod.migrate)
        if moved:
            log.info("share: moved %d shelf file(s) into the Drive folder (private links)", moved)
    except Exception as e:
        log.warning("share migrate: %r", e)
    try:                                    # shared folders never expire (Files Q&A, 2026-12-07)
        import drive as drive_once
        cleared = await asyncio.to_thread(drive_once.req_never_expire)
        if cleared:
            log.info("drive: %d shared folder(s) never expire now", cleared)
    except Exception as e:
        log.warning("drive never-expire: %r", e)
    power.start(on_power)
    apply_mic()
    tasks = [
        asyncio.create_task(idle_unload_loop()),
        asyncio.create_task(adb_link.keep_alive(on_link_change)),
        asyncio.create_task(agents.poll_loop()),
        asyncio.create_task(asyncio.to_thread(lambda: (apply_vocab(), apply_brain()))),  # apps -> vocabulary, then brain
        asyncio.create_task(pc_stats_loop()),
        asyncio.create_task(pc_alert_loop()),
        asyncio.create_task(deck_loop()),
        asyncio.create_task(prayer_loop()),
        asyncio.create_task(reminders_loop()),
        asyncio.create_task(learn_loop()),
        asyncio.create_task(chats_prune_loop()),
        asyncio.create_task(me_scan_loop()),
        asyncio.create_task(night_loop()),
        asyncio.create_task(mic_watch_loop()),
        asyncio.create_task(screen_keep_loop()),
        asyncio.create_task(onair_loop()),
        asyncio.create_task(discord_loop()),
        asyncio.create_task(pcaudio_watch_loop()),
        asyncio.create_task(quota.loop()),
        asyncio.create_task(now_playing.loop(lambda: bool(ui.clients or ui.admins)
                                             and settings["phone_ui"].get("now_playing", True))),
        asyncio.create_task(voice.start()),   # voice.enabled follows Talk / Type (set before, below the Voice)
        asyncio.create_task(pc_mic.run(voice.feed, pc_mic_paused)),
        asyncio.create_task(asyncio.to_thread(tts.warm)),
        asyncio.create_task(routes_net.net_keep_loop()),
        asyncio.create_task(updates.loop(settings, lambda text: ui.event("update", text))),
    ]
    board.start()                               # Krisp restore left over from a crash
    try:
        import tray                             # the cloud in the Windows tray (mood, menu, phone notifications)
        tray.start(lambda: voice.state if voice.enabled else "off", lambda: bool(night.active),
                   lambda: settings.get("talk_mode", "talk"),
                   lambda mode: asyncio.run_coroutine_threadsafe(ui.set_talk_mode(mode), MAIN_LOOP),
                   lambda: {"phone": bool(ui.phone_linked), "wifi": ":" in os.environ.get("ANDROID_SERIAL", ""),
                            "waiting": len(approvals.waiting())})
    except Exception as e:
        log.warning("tray: %r", e)
    yield
    for t in tasks:
        t.cancel()
    await asyncio.to_thread(drive_mod.share.stop)
    if pc_audio.on:
        await pc_audio.stop()                   # never leave the PC muted
    brain.claude.stop()
    brain.eyes.stop()                           # the screen reader's kept-open Claude


import mimetypes  # noqa: E402

mimetypes.add_type("application/manifest+json", ".webmanifest")   # the PC app's and Pocket's manifests (StaticFiles)
app = FastAPI(lifespan=lifespan)


async def _http_error(request: Request, exc: StarletteHTTPException):
    """A 4xx with a text reason (routes_share.BadRequest: bad or missing data from a page / phone / script): the
    {"ok": false, "text": ...} every Sanad page shows, plus FastAPI's usual "detail". Anything else as FastAPI does."""
    if isinstance(exc.detail, str) and 400 <= exc.status_code < 500:
        return JSONResponse({"ok": False, "text": exc.detail, "detail": exc.detail}, status_code=exc.status_code,
                            headers=getattr(exc, "headers", None))
    return await http_exception_handler(request, exc)


async def _bad_json(request: Request, exc: ValueError):
    """An endpoint that reads request.json() itself got junk (/api/ask with a cut-off body...): the sender's mistake,
    a 400, not a crash. On a GET it can only be the hub's own file: a real error."""
    if request.method in ("GET", "HEAD"):
        return await _crash(request, exc)
    log.info("bad JSON body for %s %s: %s", request.method, request.url.path, str(exc)[:120])
    return JSONResponse({"ok": False, "text": "The request isn't valid JSON."}, status_code=400)


async def _crash(request: Request, exc: Exception):
    """Anything else an endpoint didn't expect: the page gets a clear JSON answer it can show (Starlette still logs
    the traceback once in hub.log), never a bare "Internal Server Error"."""
    return JSONResponse({"ok": False, "text": "Something went wrong on the PC. The details are in the hub log."},
                        status_code=500)


ERROR_HANDLERS = {StarletteHTTPException: _http_error, json.JSONDecodeError: _bad_json,
                  UnicodeDecodeError: _bad_json, Exception: _crash}   # tests/test_bad_input.py: same on its app
for _exc, _handler in ERROR_HANDLERS.items():
    app.add_exception_handler(_exc, _handler)


class TextFramesOnly:
    """/ws/ui and /ws/admin take only the pages' text keepalive, "ping". Anything else (a binary frame made Starlette's
    receive_text() raise KeyError and killed the page's socket) is dropped here, logged once per socket; a socket that
    sends nothing but junk is ended (it can never spin the loop)."""
    PATHS = frozenset(("/ws/ui", "/ws/admin"))
    JUNK_LIMIT = 500

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "websocket" or scope.get("path", "").rstrip("/") not in self.PATHS:
            return await self.app(scope, receive, send)
        warned = False

        async def receive_text_only():
            nonlocal warned
            for _ in range(self.JUNK_LIMIT):
                msg = await receive()
                if msg["type"] != "websocket.receive" or msg.get("text") == "ping":
                    return msg
                if not warned:
                    warned = True
                    log.info("ws %s: ignored an invalid keepalive from %s", scope["path"], scope.get("client"))
            log.info("ws %s: ended a page that sent only junk (%s)", scope["path"], scope.get("client"))
            return {"type": "websocket.disconnect", "code": 1008}

        await self.app(scope, receive_text_only, send)


app.add_middleware(TextFramesOnly)


class RevalidateUIFiles:
    """Phone Chrome caches app.js/style.css/icons.js heuristically; make it ask every time (cheap 304s via ETag),
    so a hub update can never mix an old script with a new page.
    Plain ASGI on purpose: @app.middleware("http") (BaseHTTPMiddleware) hides client disconnects from endpoints,
    and /api/hooks/permission needs request.is_disconnected() (the user answered in the terminal)."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not scope["path"].endswith((".js", ".css", ".html", ".json")):
            return await self.app(scope, receive, send)

        async def send_no_cache(msg):
            if msg["type"] == "http.response.start":
                headers = [(k, v) for k, v in msg.get("headers", []) if k.lower() != b"cache-control"]
                msg = {**msg, "headers": headers + [(b"cache-control", b"no-cache")]}
            await send(msg)

        await self.app(scope, receive, send_no_cache)


app.add_middleware(RevalidateUIFiles)


class LanOnly:
    """The hub listens on 0.0.0.0 with no login, so only this PC and devices on the home network get in.
    Anything else (a forwarded port, the internet) is refused before it reaches an endpoint."""

    def __init__(self, app):
        self.app = app

    @staticmethod
    def allowed(host: str | None) -> bool:
        try:
            ip = ipaddress.ip_address(host or "")
        except ValueError:
            return False
        if ip.version == 6 and ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        return ip.is_loopback or ip.is_private or ip.is_link_local

    @staticmethod
    def tailnet_candidate(host: str | None) -> str | None:
        """A 100.64.0.0/10 client (as plain IPv4): one of the user's Tailscale devices OR an ISP CGNAT
        stranger; tailnet.is_member tells them apart."""
        try:
            ip = ipaddress.ip_address(host or "")
        except ValueError:
            return None
        if ip.version == 6 and ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        return str(ip) if ip in tailnet.CGNAT else None

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket"):
            client = scope.get("client")
            host = client[0] if client else None
            ok = self.allowed(host)
            if not ok:
                ts_ip = self.tailnet_candidate(host)
                ok = bool(ts_ip) and await asyncio.to_thread(tailnet.is_member, ts_ip)
            if not ok:
                log.warning("refused non-LAN client %s %s", client, scope.get("path"))
                if scope["type"] == "websocket":
                    return await send({"type": "websocket.close", "code": 1008})
                await send({"type": "http.response.start", "status": 403,
                            "headers": [(b"content-type", b"text/plain")]})
                return await send({"type": "http.response.body", "body": b"Home network only"})
        await self.app(scope, receive, send)


app.add_middleware(LanOnly)


class LoopbackOnly:
    """The AI profile is local to this PC; forwarded headers never grant access."""
    PATHS = frozenset(('/api/brain/profile', '/api/brain/search', '/api/brain/skills', '/api/brain/skill'))

    def __init__(self, app):
        self.app = app

    @staticmethod
    def allowed(scope) -> bool:
        client = scope.get('client')
        try:
            ip = ipaddress.ip_address(client[0] if client else '')
        except ValueError:
            return False
        if ip.version == 6 and ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        return str(ip) in ('127.0.0.1', '::1')

    async def __call__(self, scope, receive, send):
        if scope['type'] in ('http', 'websocket') and scope.get('path', '').rstrip('/') in self.PATHS:
            if not self.allowed(scope):
                if scope['type'] == 'websocket':
                    return await send({'type': 'websocket.close', 'code': 1008})
                await send({'type': 'http.response.start', 'status': 403,
                            'headers': [(b'content-type', b'text/plain'), (b'cache-control', b'no-store')]})
                return await send({'type': 'http.response.body', 'body': b'Local PC only'})
        await self.app(scope, receive, send)


app.add_middleware(LoopbackOnly)


class SameOriginOnly:
    """LanOnly checks WHO connects, not which web page sent the request. Any website open in a browser on
    this PC (or on the S22) is a LAN client too, so without this it could:
      - send requests to http://localhost:8765 (CSRF: a hidden form, fetch() with text/plain, a WebSocket)
        -> make Jarvis press keys / click, approve a Claude permission, open router ports, delete Drive links;
      - point its own domain at 127.0.0.1 (DNS rebinding) and READ the replies: webcam and phone snapshots,
        every Drive link token, logs.
    So: the Host must be an IP, localhost or this PC's name (a rebinding page's Host is its own domain), and
    a browser request that comes from another page (Origin / Sec-Fetch-Site) is refused, except simply opening
    a Sanad page from a link. curl, the Claude/Codex hooks and scripts send neither header: not affected."""

    NAV_OK = ("/api/", "/ws/")      # a link from another site may open pages, never these

    def __init__(self, app):
        self.app = app
        name = socket.gethostname().lower().rstrip(".")
        self.names = {"localhost", name, name + ".local", name + ".lan", name + ".home"}

    def host_ok(self, host: str) -> bool:
        host = host.strip().lower()
        if not host:
            return True                             # HTTP/1.0 without Host: not a browser
        h = host[1:host.find("]")] if host.startswith("[") else host.rsplit(":", 1)[0] if host.count(":") == 1 else host
        h = h.rstrip(".")
        try:
            ipaddress.ip_address(h)
            return True
        except ValueError:
            return h in self.names or h.endswith(".localhost")

    def why_refused(self, scope) -> str | None:
        hd = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers") or []}
        host = hd.get("host", "")
        if not self.host_ok(host):
            return f"host {host!r}"
        origin = hd.get("origin")
        if origin is not None:
            if origin == "null" or urlsplit(origin).netloc.lower() != host.strip().lower():
                return f"origin {origin!r}"
        site = hd.get("sec-fetch-site", "")
        if site in ("cross-site", "same-site"):
            nav = (scope["type"] == "http" and scope.get("method") in ("GET", "HEAD")
                   and hd.get("sec-fetch-mode") == "navigate" and not scope.get("path", "").startswith(self.NAV_OK))
            if not nav:
                return f"sec-fetch-site {site}"
        return None

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket"):
            why = self.why_refused(scope)
            if why:
                log.warning("refused request from another web page (%s) %s %s", why, scope.get("client"), scope.get("path"))
                if scope["type"] == "websocket":
                    return await send({"type": "websocket.close", "code": 1008})
                await send({"type": "http.response.start", "status": 403,
                            "headers": [(b"content-type", b"text/plain")]})
                return await send({"type": "http.response.body", "body": b"Open Sanad directly, not from another site"})
        await self.app(scope, receive, send)


app.add_middleware(SameOriginOnly)


import routes_phone  # noqa: E402  (after everything they reach as S.<name>)
import routes_admin  # noqa: E402
import routes_net  # noqa: E402
import routes_share  # noqa: E402
import routes_remote  # noqa: E402
import routes_chat  # noqa: E402
import routes_models  # noqa: E402

app.include_router(routes_phone.router)
app.include_router(routes_admin.router)
app.include_router(routes_net.router)
app.include_router(routes_share.router)
app.include_router(routes_remote.router)
app.include_router(routes_chat.router)
app.include_router(routes_models.router)


@app.get("/pocket")
async def pocket(request: Request):
    """Sanad Pocket: the phone app (the S22): share files/notes with the PC and control it (2026-12-03)."""
    routes_share.note_pocket(request)
    # ?v=<file time> like the J6 panel: the S22's WebView kept showing an old pocket.css after a fix (2026-12-05)
    html = (WEB_DIR / "pocket.html").read_text(encoding="utf-8")
    html = re.sub(r'(src|href)="/(pocket\.js|pocket-net\.js|pocket-chat\.js|pocket\.css|theme\.css|icons\.js)"',
                  lambda m: f'{m[1]}="/{m[2]}?v={int((WEB_DIR / m[2]).stat().st_mtime)}"', html)
    return Response(html, media_type="text/html", headers={"Cache-Control": "no-store"})


@app.get("/")
async def index():
    """The phone page, with ?v=<file time> on its scripts/styles: an updated file is always a new URL,
    so the phone's Chrome can't keep running an old copy from its cache."""
    html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
    html = re.sub(r'(src|href)="(app\.js|icons\.js|style\.css)"',
                  lambda m: f'{m[1]}="{m[2]}?v={int((WEB_DIR / m[2]).stat().st_mtime)}"', html)
    return Response(html, media_type="text/html", headers={"Cache-Control": "no-store"})


app.mount("/", StaticFiles(directory=WEB_DIR), name="web")
