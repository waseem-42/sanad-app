"""Sanad (سند) hub core: settings, UIHub, PC sound, callbacks, app + middleware. Endpoints live in
routes_phone.py / routes_admin.py / routes_net.py (split out 2026-11-22); main.py only starts it.
Serves the phone UI and connects buttons, AI status, voice assistant and webcam mode.

Map of this file, top to bottom (search for the names):
- logging + settings: DEFAULT_SETTINGS (every key commented; the settings schema), load_settings / save_settings,
  load_history (the /admin conversation, config.HISTORY_FILE)
- PC sound: _Clip, pc_play / pc_stop (the ONLY way to play on the PC, never sd.play), output devices, adhan files,
  chime, voice_volume, play_on_pc
- phrase helpers: norm_phrase, apply_corrections, button_for_phrase, apply_vocab (Whisper words)
- class UIHub: the phone/admin broadcast hub; `ui` is the one instance. Here only its core (send_all, send_admins +
  history, event, push_state, toast, settings_msg / push_settings); the rest are mixins by area in ui/ (review step 3.2):
  ui_voice.py (heard -> brain, dictation, say / speak, speech queue), ui_call.py (Gemini Live, live calls),
  ui_power.py (confirm-first actions, voice shutdown, night, idle dim), ui_timers.py (timers, reminders, adhan),
  ui_controls.py (Jarvis's tools that change settings), ui_status.py (brain_context, status_report)
- callbacks: approvals, learn, quota, media, phone_media_key, soundboard, special_action (hub-only button actions),
  apply_brain, mic source, phone link (open_panel, on_link_change), power, deck states (deck_live, deck_states,
  push_deck_states). Every background loop (*_loop) is in ui/loops.py (review step 3.2)
- init() (the import-time setup, called by main.py), lifespan (starts every loop, tray, phone link), `app`,
  middleware: RevalidateUIFiles, LanOnly, SameOriginOnly
- the two pages served here: /pocket and / (the phone panel); every other endpoint is in routes/routes_*.py
Route modules reach this core as `S.<name>` (`import server as S`). Importing it has no side effects (review step
3.1, tests/test_server_import.py): `init()` (main.py, before uvicorn; lifespan again, a no-op) sets up console.log +
hub.log, reads settings.json (until then `settings` holds the defaults), configures router / learn / journal / tts /
kiosk / prayer, makes sanad/adhan/ and loads the /admin history. Audio, adb and every loop start in `lifespan`."""
import asyncio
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
from urllib.parse import urlsplit
from logging.handlers import RotatingFileHandler

from fastapi import FastAPI, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from fastapi.staticfiles import StaticFiles

from pc import actions
from phone import adb_link
from background import spawn, spawn_soon
from net import tailnet
from pc import deck
from phone import device
from phone import kiosk
from phone import night as night_mod
from pc import onair
from net import router as router_mod
from jarvis import groq
from jarvis import models
from jarvis import gemini_live
from phone import pcaudio
from jarvis import pcmic
from pc import soundboard
from pc import pctools
from phone import phone
from phone import power
from jarvis import prayer
from jarvis import reminders
import updates
from drive import drive as drive_mod
from aitools import aialerts
from jarvis import journal
from jarvis import learn
from jarvis import tts
from jarvis import weather
from aitools.agents import Agents
from aitools.approvals import Approvals
from jarvis.brain import Brain
from pc.media import NowPlaying
from aitools.quota import Quota
from aitools import aisync
from config import (ADHAN_DIR, BUTTON_STATES_FILE, BUTTONS_FILE, CREATE_NO_WINDOW, DATA_DIR, HISTORY_FILE, LOG_DIR,
                    SETTINGS_FILE, STARTER_BUTTONS_FILE, WEB_DIR, CappedLog, atomic_write_json, atomic_write_text, read_json)
from jarvis.voice import Voice
from phone.webcam import DEFAULTS as CAM_DEFAULTS, RESOLUTIONS, cam
from ui import loops         # the background loops (review step 3.2)
from ui import ui_call       # UIHub, split by area (review step 3.2): mixins with S.<name> access to this module
from ui import ui_controls
from ui import ui_power
from ui import ui_status
from ui import ui_timers
from ui import ui_voice

log = logging.getLogger("hub")


def setup_logging() -> None:
    """console.log (when started hidden) + hub.log. Called by init(), never at import (review step 3.1)."""
    if sys.stdout is None:   # started hidden with pythonw.exe (Task Scheduler): no console
        sys.stdout = sys.stderr = CappedLog(LOG_DIR / "console.log")      # ~1 MB + console.log.1, never grows forever
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(name)-8s %(levelname)s %(message)s",
        # tests (conftest sets SANAD_TESTS) never write to, or rotate, the running hub's real log
        handlers=[logging.StreamHandler(sys.stdout)] + ([] if os.environ.get("SANAD_TESTS") else
                  [RotatingFileHandler(LOG_DIR / "hub.log", maxBytes=1_000_000, backupCount=2, encoding="utf-8")]),
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)

from jarvis.phrases import (  # noqa: F401  (rules moved out of the hub so tests can import them)
    YES, NO, ALLOW, ALWAYS, DENY, REPEAT, CANT_HEAR,
    SPEAK_PHONE, PC_AUDIO_ON, PC_AUDIO_OFF, DICTATE_ON, DICTATE_META, DICTATE_OFF, DICTATE_OFF_AR,
    DICTATE_ENTER, DICTATE_PARA, DICTATE_UNDO, DICTATE_CMD, DICTATE_AGAIN, dictation_request, dictation_request_lang, PHONE_TAIL,
    format_dictation, split_phone_suffix, STOP_ADHAN, SPEAK_PC,
)

# SETTINGS_FILE (config) = sanad/data/settings.json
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
              "groq_model": groq.DEFAULT,   # groq.MODELS (key in sanad/data/groq.key, gitignored)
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
    "quota": {"enabled": False,       # AI 5-hour / weekly usage per account (quota.py; off by default)
              "auto": True,           # Check for AI: signed-in AIs with readable usage join Usage by themselves
              "added": [], "removed": []},   # aidetect ids the user added / removed with one click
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
    "drive": {"enabled": True,        # Sanad Drive: files in sanad/data/drive/ get a public download link
              "port": 8770,           # public port (opened on the router with UPnP + Windows Firewall)
              "https": True,
              "card_encrypt": False,  # encrypt Sanad's files on the memory card (key sanad/data/drive_card.key); off: phone stays home          # free Let's Encrypt certificate for the public IP; links become https://<IP>/...
              "trash_days": 30,       # deleted Drive files wait this many days in the trash (0 = delete at once)
              "phone_gb": "auto"},    # GB of the phone's own storage Drive may use (plus the whole microSD); "auto" = half of whatever phone
    "setup": {"done": False,          # Home -> Setup (setup_guide.py): True = closed with Finish (it opens by itself until then)
              "skipped": [],          # optional steps the user skipped
              "confirmed": [],        # steps the user confirmed by hand ("prayer": the city is right)
              "mode": ""},            # "panel" (with a desk phone) | "remote" (none: a laptop controls the PC) | "" = not asked yet
    "updates": {"check": True},       # installed copies: ask GitHub Releases daily for a newer Sanad (updates.py)
    "pc_alerts": dict(pctools.ALERT_DEFAULTS),   # warnings on the phone panel (pctools.Alerts): enabled; CPU/GPU temp
                                      # >= temp_c; RAM >= ram_percent for ram_minutes; a drive under disk_free_gb free
}


def default_settings() -> dict:
    return json.loads(json.dumps(DEFAULT_SETTINGS))   # a deep copy


def load_settings() -> dict:
    s = default_settings()
    saved = read_json(SETTINGS_FILE, {}, dict)    # damaged = <name>.bad + a logged error, never a silent reset
    for k, v in saved.items():
        if isinstance(v, dict) and isinstance(s.get(k), dict):
            s[k].update(v)
        else:
            s[k] = v
    return s


def save_settings(s: dict) -> None:
    atomic_write_json(SETTINGS_FILE, s, indent=2)


# the defaults until init() reads settings.json into this same dict (in place: every holder keeps seeing it)
settings = default_settings()


def configure_settings() -> None:
    """Read settings.json and hand it to the modules that follow it. Called by init(), never at import."""
    settings.clear()
    settings.update(load_settings())
    router_mod.router.configure(settings["router"]["address"])
    learn.configure(lambda: settings, save_settings, lambda: _learn_changed())
    aialerts.configure(lambda: settings)
    journal.configure(lambda: settings)
    tts.config = settings["tts"]        # same dict: /admin changes reach the next sentence
    kiosk.BRIGHTNESS = int(settings["phone"].get("brightness", 40))
    apply_prayer()


def apply_prayer() -> None:
    p = settings["prayer"]
    prayer.LAT, prayer.LON = float(p.get("lat", 24.7136)), float(p.get("lon", 46.6753))
    weather.CITY = p.get("city") if p.get("city") not in (None, "", "Custom") else "your area"


START_TS = time.time()                  # set again by init(): the hub's start, for uptime
HISTORY_TYPES = ("heard", "reply", "toast", "agent_result", "event", "screen")   # screen = what Jarvis looked at
# the admin page's conversation + activity feed, kept across hub restarts (2026-11-24: it was empty after each one)
# HISTORY_FILE (config) = sanad/data/.jarvis/history.json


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


class _PcStream:
    """Gemini Live's streamed voice on the PC through ONE output stream that stays open (2026-12-10, user: "the
    audio cuts out between every sentence"). Each ~1.6 s piece used to open its own stream, play it to the end and
    close it: ~0.25 s of silence between every piece (hub.log: a 1.7 s piece every 1.95 s). Now pieces are appended
    to a buffer the audio callback reads; silence plays only while nothing is waiting. It closes after
    STREAM_IDLE_S without audio. pc_stop("speech") empties it (the `stopped` setter), like any clip."""
    kind = "speech"

    def __init__(self, rate: int, device):
        import sounddevice as sd
        self.rate, self.device = rate, device
        self._buf = bytearray()
        self._lock = threading.Lock()
        self.last = time.time()
        self.closed = False
        self.stream = sd.OutputStream(samplerate=rate, channels=1, dtype="int16", device=device,
                                      callback=self._cb)

    @property
    def stopped(self) -> bool:
        return False

    @stopped.setter
    def stopped(self, value: bool) -> None:
        if value:
            with self._lock:
                self._buf.clear()

    def write(self, pcm: bytes) -> None:
        with self._lock:
            self._buf.extend(pcm)
            self.last = time.time()

    def pending(self) -> float:
        """Seconds of voice still waiting to be played."""
        with self._lock:
            return len(self._buf) / (2 * self.rate)

    def _cb(self, out, frames, _t, _status):
        import numpy as np
        with self._lock:
            n = min(len(self._buf), frames * 2) // 2 * 2
            chunk = bytes(self._buf[:n])
            del self._buf[:n]
            if n:
                self.last = time.time()
        a = np.frombuffer(chunk, np.int16)
        out[:len(a), 0] = a
        out[len(a):] = 0


STREAM_IDLE_S = 15          # the PC voice stream closes after this long without Gemini audio
_pc_stream: _PcStream | None = None


def _pc_stream_watch(st: _PcStream) -> None:
    while not st.closed:
        time.sleep(1)
        if st.pending() == 0 and time.time() - st.last > STREAM_IDLE_S:
            _pc_stream_close(st)


def _pc_stream_close(st: _PcStream) -> None:
    global _pc_stream
    with _sd_lock:
        if st.closed:
            return
        st.closed = True
        _clips.discard(st)
        if _pc_stream is st:
            _pc_stream = None
        try:
            st.stream.close()
        except Exception:
            log.exception("closing the PC voice stream failed")


def pc_stream_write(pcm: bytes, rate: int, device=None) -> float:
    """Append Gemini voice (16-bit mono PCM) to the PC's open voice stream (opened on first use, reopened when the
    rate or output device changed). Returns at once with the seconds now waiting. Faked in tests (conftest)."""
    global _pc_stream
    st = _pc_stream
    if st is not None and (st.closed or st.rate != rate or st.device != device):
        _pc_stream_close(st)
        st = None
    if st is None:
        with _sd_lock:
            st = _PcStream(rate, device)
            _clips.add(st)
            try:
                st.stream.start()
            except Exception:
                _clips.discard(st)
                st.stream.close()
                raise
            _pc_stream = st
        threading.Thread(target=_pc_stream_watch, args=(st,), daemon=True).start()
    st.write(pcm)
    return st.pending()


def pc_stream_drain(limit: float = 30.0) -> None:
    """Blocking: wait until the streamed voice has played (a Kokoro sentence queued after it must not overlap)."""
    end = time.time() + limit
    st = _pc_stream
    while st is not None and not st.closed and st.pending() > 0 and time.time() < end:
        time.sleep(0.02)
    if st is not None and not st.closed:
        time.sleep(min(0.15, max(0.0, end - time.time())))      # the device's own buffer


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
# ADHAN_DIR (config) = sanad/adhan/ (made by init())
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


def decode_audio(path) -> "np.ndarray":  # noqa: F821 (a string annotation; numpy is imported lazily)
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


def stream_on_pc(wav: bytes) -> None:
    """A Gemini Live piece into the PC's open voice stream (pc_stream_write), on the picked output device."""
    with wave.open(io.BytesIO(wav)) as w:
        rate, pcm = w.getframerate(), w.readframes(w.getnframes())
    try:
        pc_stream_write(pcm, rate, pc_device())
    except Exception:
        log.exception("PC voice stream failed")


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
            text = re.sub(r"(?<!\w)" + re.escape(heard) + r"(?!\w)", lambda _m: means, text, flags=re.I)  # noqa: B023 (re.sub calls it right here)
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
            spawn(_close_quietly(ws), "close a dropped page")

    await asyncio.gather(*(one(ws) for ws in targets))


class UIHub(ui_voice.VoiceMixin, ui_call.CallMixin, ui_power.PowerMixin, ui_timers.TimersMixin,
            ui_controls.ControlsMixin, ui_status.StatusMixin):
    """All connected phone screens + the glue between voice, brain and agents. The methods by area live in the
    ui_*.py mixins (see the map at the top); __init__ holds every instance attribute they share."""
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
        self.history: deque[dict] = deque(maxlen=150)   # init() loads history.json into it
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
                    spawn(self.say(f"{who}{where} {what}."))

    async def toast(self, text: str) -> None:
        await self.send_all({"type": "toast", "text": text})

    # ------------------------------------------------------------ used by Brain
    async def show_files(self, query: str, files: list[dict]) -> None:
        self.allowed_files = {f["path"] for f in files}
        await self.send_all({"type": "files", "query": query, "files": files})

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

    async def push_settings(self) -> None:
        await self.send_all(self.settings_msg())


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
            spawn(ui.cue(CHIME_WAV))


async def on_learned() -> None:
    """Facts Jarvis learned that wait for Keep / Skip (learn.py) → phone bar + /admin Memory card."""
    await ui.send_all({"type": "learned", "items": learn.pending(), "mode": learn.mode()})


def _learn_changed() -> None:                    # any thread
    if MAIN_LOOP and MAIN_LOOP.is_running():
        spawn_soon(MAIN_LOOP, on_learned)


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


approvals = Approvals(notify=on_approvals)
quota = Quota(notify=on_quota, conf=lambda: settings["quota"])
now_playing = NowPlaying(notify=on_media)
ui.quota, ui.now_playing = quota, now_playing        # read by Brain.quick ("what's playing", "Claude usage")
agents.on_turn = quota.nudge                         # a finished turn moved that account's usage (aisync.py)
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
        log.info("brain: Groq %s (%s)", brain.groq_model, "key found" if groq.ready() else "NO KEY: sanad/data/groq.key")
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
        spawn(asyncio.to_thread(open_panel), "open_panel")
        spawn(learn_phone())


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


quiet_resets = drive_mod.quiet_resets   # also on the Drive servers' own loops


_ready = False


def data_folder() -> None:
    """sanad/data/ (review step 3.4b): hub.log gets every move / skip / failure of the startup migration (main.py ran
    datadir.migrate() before config was imported), then the folder is made and a fresh install (no buttons.json
    anywhere) gets the starter buttons."""
    import datadir
    for level, text in datadir.REPORT:
        getattr(log, level)(text)
    datadir.REPORT.clear()
    left = datadir.leftovers()
    if left and not datadir.ran:      # `uvicorn server:app`: no migration in this process, the items work from there
        log.warning("data folder: %d item(s) still in %s, used from there until main.py moves them: %s",
                    len(left), datadir.OLD_DIR, ", ".join(left))
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    drive_mod.DRIVE_DIR.mkdir(parents=True, exist_ok=True)
    if not BUTTONS_FILE.exists() and STARTER_BUTTONS_FILE.is_file():
        atomic_write_text(BUTTONS_FILE, STARTER_BUTTONS_FILE.read_text(encoding="utf-8"))
        log.info("data folder: no buttons yet, the starter buttons are in %s", BUTTONS_FILE)


def init() -> None:
    """Everything that importing this module used to do (review step 3.1), so `import server` has no side effects
    (tests import it freely). main.py calls it once before uvicorn starts the app (lifespan calls it too, a no-op
    then). Same order as before: console.log + hub.log, the data folder (data_folder: what the startup migration
    moved, starter buttons), settings.json -> the modules that follow it, uptime start, sanad/adhan/, the /admin
    history, then the switches read from settings."""
    global START_TS, _ready
    if _ready:
        return
    _ready = True
    setup_logging()
    data_folder()               # before anything reads settings.json: the migration's report, starter buttons
    configure_settings()
    START_TS = time.time()
    ADHAN_DIR.mkdir(exist_ok=True)
    ui.history.extend(load_history())
    quota.enabled = bool(settings["quota"].get("enabled"))
    voice.enabled = settings.get("talk_mode", "talk") != "type"   # Type mode: no listening


@asynccontextmanager
async def lifespan(app: FastAPI):
    global MAIN_LOOP
    init()                                  # main.py already did (no-op): `uvicorn server:app` too
    MAIN_LOOP = asyncio.get_running_loop()
    MAIN_LOOP.set_exception_handler(quiet_resets)
    import loopwatch
    loopwatch.start(MAIN_LOOP)              # logs what blocks the loop (it made the phone's PC sound stutter)
    await asyncio.to_thread(pcaudio.restore_after_crash)
    try:                                    # Share's old folder -> Drive's (one place, 2026-12-05)
        from drive import share as share_mod
        moved = await asyncio.to_thread(share_mod.migrate)
        if moved:
            log.info("share: moved %d shelf file(s) into the Drive folder (private links)", moved)
    except Exception as e:
        log.warning("share migrate: %r", e)
    try:                                    # shared folders never expire (Files Q&A, 2026-12-07)
        from drive import drive as drive_once
        cleared = await asyncio.to_thread(drive_once.req_never_expire)
        if cleared:
            log.info("drive: %d shared folder(s) never expire now", cleared)
    except Exception as e:
        log.warning("drive never-expire: %r", e)
    power.start(on_power)
    apply_mic()
    tasks = [
        spawn(loops.idle_unload_loop()),
        spawn(adb_link.keep_alive(on_link_change)),
        spawn(agents.poll_loop()),
        spawn(asyncio.to_thread(lambda: (apply_vocab(), apply_brain())), "apply vocabulary + brain"),  # apps -> vocabulary, then brain
        spawn(loops.pc_stats_loop()),
        spawn(loops.pc_alert_loop()),
        spawn(loops.deck_loop()),
        spawn(loops.prayer_loop()),
        spawn(loops.reminders_loop()),
        spawn(loops.learn_loop()),
        spawn(loops.chats_prune_loop()),
        spawn(loops.me_scan_loop()),
        spawn(loops.night_loop()),
        spawn(loops.mic_watch_loop()),
        spawn(loops.screen_keep_loop()),
        spawn(loops.onair_loop()),
        spawn(loops.discord_loop()),
        spawn(loops.pcaudio_watch_loop()),
        spawn(quota.loop()),
        spawn(aisync.loop(lambda: settings["quota"], on_quota)),   # Usage + AI Sessions: one list
        spawn(now_playing.loop(lambda: bool(ui.clients or ui.admins)
                               and settings["phone_ui"].get("now_playing", True))),
        spawn(voice.start()),   # voice.enabled follows Talk / Type (set by init())
        spawn(pc_mic.run(voice.feed, pc_mic_paused)),
        spawn(asyncio.to_thread(tts.warm), "tts.warm"),
        spawn(routes_net.net_keep_loop()),
        spawn(updates.loop(settings, lambda text: ui.event("update", text))),
    ]
    board.start()                               # Krisp restore left over from a crash
    try:
        from pc import tray                             # the cloud in the Windows tray (mood, menu, phone notifications)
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

    @staticmethod
    def host_name(host: str) -> str:
        host = host.strip().lower()
        h = host[1:host.find("]")] if host.startswith("[") else host.rsplit(":", 1)[0] if host.count(":") == 1 else host
        return h.rstrip(".")

    def host_ok(self, host: str) -> bool:
        if not host.strip():
            return True                             # HTTP/1.0 without Host: not a browser
        h = self.host_name(host)
        try:
            ipaddress.ip_address(h)
            return True
        except ValueError:
            return h in self.names or h.endswith(".localhost")

    def why_refused(self, scope, own_ts_name: bool = False) -> str | None:
        hd = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers") or []}
        host = hd.get("host", "")
        if not (own_ts_name or self.host_ok(host)):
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
            if why and why.startswith("host "):
                # this PC's own Tailscale MagicDNS name (tailnet.is_own_name; may ask `tailscale status`: a thread)
                name = self.host_name(dict(scope.get("headers") or []).get(b"host", b"").decode("latin-1"))
                if name.endswith(".ts.net") and await asyncio.to_thread(tailnet.is_own_name, name):
                    why = self.why_refused(scope, own_ts_name=True)
            if why:
                log.warning("refused request from another web page (%s) %s %s", why, scope.get("client"), scope.get("path"))
                if scope["type"] == "websocket":
                    return await send({"type": "websocket.close", "code": 1008})
                await send({"type": "http.response.start", "status": 403,
                            "headers": [(b"content-type", b"text/plain")]})
                return await send({"type": "http.response.body", "body": b"Open Sanad directly, not from another site"})
        await self.app(scope, receive, send)


app.add_middleware(SameOriginOnly)


from routes import routes_phone  # noqa: E402  (after everything they reach as S.<name>)
from routes import routes_admin  # noqa: E402
from routes import routes_net  # noqa: E402
from routes import routes_share  # noqa: E402
from routes import routes_remote  # noqa: E402
from routes import routes_chat  # noqa: E402
from routes import routes_models  # noqa: E402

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
