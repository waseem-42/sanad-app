"""Soundboard from the phone: plays Safi's sounds into Discord (VB-Cable) and the user's headphones, with
Discord's noise suppression (Krisp) off while a sound plays.

Sounds come from Safi (the user's own mic app, %APPDATA%/app.safi.desktop): `soundboard.json` (name, trim
startMs/endMs, volume) + `sounds/<file>`, and the master / "hear it myself" volumes from its settings.json.
We only read Safi's files; Safi itself is not touched. Safi sends the cleaned mic to "CABLE Input", and Discord
records "CABLE Output", so we play the sound into "CABLE Input" too (Windows mixes both) and, like Safi's
"play locally", into the default speakers / headphones.

Krisp would cut music and effects out of the mic, so before the first sound starts we switch it off
(krisp.py, ~0.6 s) and switch it back on TAIL_S after the last sound ends, only if it was on before.
`logs/krisp_restore.flag` remembers a pending restore across a hub crash; a restore that can't happen
(the user left the call) is retried every few seconds until it works (Krisp is a global Discord setting)."""
import asyncio
import difflib
import json
import logging
import os
import re
import subprocess
import threading
import time
from pathlib import Path

import numpy as np

from pc import discordmute
from pc import krisp
from config import CREATE_NO_WINDOW, LOG_DIR

log = logging.getLogger("soundboard")

SAFI_DIR = Path(os.environ["APPDATA"]) / "app.safi.desktop"
RATE = 48000
CABLE = "CABLE Input"          # VB-Cable playback side (Discord's mic is "CABLE Output")
TAIL_S = 0.8                   # keep Krisp off this long after the last sound (cable + Discord buffers)
RETRY_S = 5.0                  # pending Krisp restore while not in a call
FLAG = LOG_DIR / "krisp_restore.flag"
CACHE_MB = 300


# ---------------------------------------------------------------- Safi's library
def _read_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def library() -> list[dict]:
    """Safi's sounds in its order: [{id, name, ms, file, start, end, volume, stop_others}]."""
    out = []
    for c in _read_json(SAFI_DIR / "soundboard.json", []):
        try:
            out.append({"id": str(c["id"]), "name": str(c.get("name") or c["id"]), "ms": int(c.get("durationMs") or 0),
                        "file": str(c["file"]), "start": int(c.get("startMs") or 0), "end": int(c.get("endMs") or 0),
                        "volume": float(c.get("volume", 1.0)), "stop_others": bool(c.get("stopOthers"))})
        except (KeyError, TypeError, ValueError):
            continue
    return out


def _norm(s: str) -> str:
    """lower case, words only, a word said twice in a row once ("has, has, has" -> "has")."""
    words = re.findall(r"\w+", s.lower())
    return " ".join(w for i, w in enumerate(words) if i == 0 or w != words[i - 1])


NUM_WORDS = {"one": 1, "won": 1, "two": 2, "to": 2, "too": 2, "three": 3, "tree": 3, "four": 4, "for": 4, "five": 5,
             "six": 6, "seven": 7, "eight": 8, "ate": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
             "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18,
             "nineteen": 19, "twenty": 20}


def sound_number(said: str) -> int | None:
    """ "3", "number three", "no 3", "sound 4", "#5" -> the number; anything else -> None.
    "to"/"for"/"won"/"ate" only count after "number"/"sound" (they are real words on their own)."""
    q = _norm(said)
    m = re.fullmatch(r"(?:(number|no|num|sound|sounds|track) )?(?:number |no )?(\d{1,3}|[a-z]+)", q)
    if not m:
        return None
    w = m.group(2)
    if w.isdigit():
        return int(w) or None
    if w in ("to", "too", "for", "won", "ate", "tree") and not m.group(1):
        return None
    return NUM_WORDS.get(w)


# Arabic letters -> Latin, so "Play Safi Yasafi" finds "صافي يا صافي" (2026-11-23: "no sound called safi yasafi")
_AR_LATIN = str.maketrans({"ا": "a", "أ": "a", "إ": "i", "آ": "a", "ى": "i", "ة": "a", "ب": "b", "ت": "t", "ث": "th",
                           "ج": "j", "ح": "h", "خ": "kh", "د": "d", "ذ": "th", "ر": "r", "ز": "z", "س": "s", "ش": "sh",
                           "ص": "s", "ض": "d", "ط": "t", "ظ": "z", "ع": "a", "غ": "gh", "ف": "f", "ق": "q", "ك": "k",
                           "ل": "l", "م": "m", "ن": "n", "ه": "h", "و": "w", "ي": "i", "ء": "", "ئ": "i", "ؤ": "u"})


def _latin(name: str) -> str:
    return name.translate(_AR_LATIN)


def find_by_name(said: str, sounds: list[dict], min_score: float = 0.75) -> dict | None:
    """The sound the user named by voice, or None: its number on the phone ("play sound 3", 1 = the first) or its
    name. Whisper repeats and mishears words ("Play, has, has, has, Soundboard." for "has has", 2026-11-23), so:
    exact after _norm, then the closest name if it's close enough."""
    q = _norm(said)
    if not q:
        return None
    n = sound_number(q)
    if n is not None and not any(_norm(s["name"]) == q for s in sounds):     # a sound really named "3" wins
        return sounds[n - 1] if n <= len(sounds) else None
    best, score = None, 0.0
    for s in sounds:
        n = _norm(s["name"])
        if n == q:
            return s
        full = " ".join(re.findall(r"\w+", s["name"].lower()))      # "has has" (_norm made it "has")
        for cand in {n, full, _latin(n), _latin(full)}:
            r = max(difflib.SequenceMatcher(None, q, cand).ratio(),
                    difflib.SequenceMatcher(None, q.replace(" ", ""), cand.replace(" ", "")).ratio())
            if r > score:
                best, score = s, r
    return best if score >= min_score else None


def safi_levels() -> dict:
    sb = _read_json(SAFI_DIR / "settings.json", {}).get("soundboard") or {}
    return {"master": float(sb.get("masterVolume", 1.0)), "local": bool(sb.get("localEnabled", True)),
            "local_volume": float(sb.get("localVolume", 1.0))}


_cache: dict[tuple, np.ndarray] = {}


def decode(clip: dict) -> np.ndarray:
    """The trimmed clip as float32 stereo at RATE, (n, 2). Cached in memory (oldest dropped past CACHE_MB)."""
    path = SAFI_DIR / "sounds" / clip["file"]
    key = (clip["id"], path.stat().st_mtime, clip["start"], clip["end"])
    if key in _cache:
        return _cache[key]
    cmd = ["ffmpeg", "-v", "error"]
    if clip["start"] > 0:
        cmd += ["-ss", f"{clip['start'] / 1000:.3f}"]
    if clip["end"] > clip["start"]:
        cmd += ["-t", f"{(clip['end'] - clip['start']) / 1000:.3f}"]
    cmd += ["-i", str(path), "-vn", "-ac", "2", "-ar", str(RATE), "-f", "f32le", "-"]
    r = subprocess.run(cmd, capture_output=True, creationflags=CREATE_NO_WINDOW)
    audio = np.frombuffer(r.stdout, np.float32).reshape(-1, 2)
    if not len(audio):
        raise RuntimeError(f"could not decode {clip['file']}: {r.stderr.decode(errors='replace')[-200:]}")
    fade = min(len(audio), int(RATE * 0.004))          # no click at the trim points
    if fade:
        ramp = np.linspace(0, 1, fade, dtype=np.float32)[:, None]
        audio = audio.copy()
        audio[:fade] *= ramp
        audio[-fade:] *= ramp[::-1]
    _cache[key] = audio
    while sum(a.nbytes for a in _cache.values()) > CACHE_MB * 1e6 and len(_cache) > 1:
        _cache.pop(next(iter(_cache)))
    return audio


# ---------------------------------------------------------------- playback
class _Out:
    """One WASAPI output stream that mixes the playing sounds. Opened on the first sound, closed when idle."""

    def __init__(self, label: str, find):
        self.label, self.find = label, find
        self.voices: dict[str, list] = {}        # id -> [audio, pos, gain]
        self.stream = None
        self.lock = threading.Lock()

    def _cb(self, out, frames, _t, _status):
        out.fill(0)
        with self.lock:
            for vid in list(self.voices):
                audio, pos, gain = self.voices[vid]
                n = min(frames, len(audio) - pos)
                if n > 0:
                    out[:n] += audio[pos:pos + n] * gain
                if pos + n >= len(audio):
                    del self.voices[vid]
                else:
                    self.voices[vid][1] = pos + n
        np.clip(out, -1, 1, out=out)

    def play(self, vid: str, audio: np.ndarray, gain: float) -> None:
        import sounddevice as sd
        with self.lock:
            self.voices[vid] = [audio, 0, gain]
        if self.stream is None or not self.stream.active:
            err: Exception = RuntimeError(f"{self.label} not found")
            for dev, wasapi in self.find():
                try:
                    extra = sd.WasapiSettings(auto_convert=True) if wasapi else None
                    stream = sd.OutputStream(device=dev, samplerate=RATE, channels=2, dtype="float32",
                                             latency="low", callback=self._cb, extra_settings=extra)
                    stream.start()
                except Exception as e:
                    log.warning("%s: device %s failed (%s), trying the next one", self.label, dev, e)
                    err = e
                    continue
                self.stream = stream
                break
            else:
                with self.lock:
                    self.voices.pop(vid, None)
                raise err

    def busy(self) -> bool:
        with self.lock:
            return bool(self.voices)

    def stop(self, vid: str | None = None) -> None:
        with self.lock:
            if vid is None:
                self.voices.clear()
            else:
                self.voices.pop(vid, None)

    def close_if_idle(self) -> None:
        if self.stream is not None and not self.busy():
            try:
                self.stream.close()
            except Exception:
                pass
            self.stream = None


def _wasapi():
    import sounddevice as sd
    return next(i for i, h in enumerate(sd.query_hostapis()) if "WASAPI" in h["name"])


def _find_cable():
    """[(index, is_wasapi)] to try in order."""
    import sounddevice as sd
    api = _wasapi()
    dev = next((i for i, d in enumerate(sd.query_devices())
                if d["hostapi"] == api and d["max_output_channels"] > 0 and CABLE.lower() in d["name"].lower()), None)
    return [] if dev is None else [(dev, True)]


def _find_local():
    """The Windows default output: WASAPI first (low latency). PortAudio's device list is frozen at hub start,
    so after headphones are plugged in / the default changes, that index is stale and opening it fails
    ("Insufficient memory" -9992, 2026-11-23). The MME default (Sound Mapper) follows the current default
    every time, like Jarvis's voice, so it's the fallback."""
    import sounddevice as sd
    out = []
    dev = sd.query_hostapis(_wasapi())["default_output_device"]
    if dev >= 0:
        out.append((dev, True))
    mme = sd.query_hostapis(sd.default.hostapi)["default_output_device"]
    if mme >= 0 and mme != dev:
        out.append((mme, False))
    return out


class Soundboard:
    def __init__(self, notify=None):
        self.notify = notify                      # async fn(state dict) -> phone + admin
        self.cable = _Out("VB-Cable (CABLE Input)", _find_cable)
        self.local = _Out("speakers", _find_local)
        self.playing: dict[str, dict] = {}       # id -> {name, started, ms}
        self.krisp_enabled = False                # settings["soundboard"]["krisp"] (off: it opens Discord, 2026-11-23)
        self.restore = FLAG.exists()              # we turned Krisp off and still owe turning it back on
        self.krisp_note = ""                      # last problem, shown on the phone/admin
        self._klock = asyncio.Lock()
        self._task: asyncio.Task | None = None
        if self.restore:
            log.info("Krisp restore pending from the last run")

    # ---- state
    def state(self) -> dict:
        return {"playing": [{"id": k, "name": v["name"], "started": v["started"], "ms": v["ms"]}
                            for k, v in self.playing.items()],
                "krisp_off": self.restore, "note": self.krisp_note}

    async def _send(self) -> None:
        if self.notify:
            await self.notify(self.state())

    def sounds(self) -> list[dict]:
        return [{"id": c["id"], "name": c["name"], "ms": c["ms"]} for c in library()]

    # ---- Krisp
    async def _krisp(self, on: bool):
        loop = asyncio.get_running_loop()
        return await asyncio.wait_for(loop.run_in_executor(discordmute.EXEC, krisp.set_on, on), 8)

    def _set_restore(self, v: bool) -> None:
        self.restore = v
        try:
            FLAG.write_text("1") if v else FLAG.unlink(missing_ok=True)
        except OSError:
            pass

    async def _krisp_off(self) -> None:
        if not self.krisp_enabled or self.restore:
            return
        async with self._klock:
            if self.restore:
                return
            try:
                before = await self._krisp(False)
                self.krisp_note = ""
            except Exception:
                log.exception("Krisp off failed")
                self.krisp_note = "Couldn't turn off Discord noise suppression"
                return
            if before:
                self._set_restore(True)

    async def _krisp_back(self) -> bool:
        """True when nothing is owed anymore."""
        async with self._klock:
            if not self.restore or self.playing:
                return True
            try:
                before = await self._krisp(True)
            except Exception:
                log.exception("Krisp on failed")
                self.krisp_note = "Couldn't turn Discord noise suppression back on"
                return False
            if before is None:
                return False                      # not in a call (or Discord closed): try again later
            self._set_restore(False)
            self.krisp_note = ""
            return True

    # ---- play / stop
    async def play(self, sid: str) -> str:
        """Tapping a sound that is still playing stops it (toggle, user request 2026-11-23)."""
        if sid in self.playing:
            name = self.playing.pop(sid)["name"]
            self.cable.stop(sid)
            self.local.stop(sid)
            log.info("sound %s stopped by a second tap", name)
            await self._send()
            return f"Stopped {name}"
        clip = next((c for c in library() if c["id"] == sid), None)
        if clip is None:
            return "Sound not found"
        try:
            audio = await asyncio.to_thread(decode, clip)
        except Exception as e:
            log.exception("decode failed")
            return f"Couldn't read {clip['name']}: {e}"
        if clip["stop_others"]:
            self._stop_all_voices()
        await self._krisp_off()
        lv = safi_levels()
        gain = clip["volume"] * lv["master"]
        try:
            await asyncio.to_thread(self.cable.play, sid, audio, gain)
        except Exception as e:
            log.exception("cable playback failed")
            return f"Couldn't play into Discord: {e}"
        if lv["local"]:
            try:
                await asyncio.to_thread(self.local.play, sid, audio, gain * lv["local_volume"])
            except Exception:
                log.exception("local playback failed")
        self.playing[sid] = {"name": clip["name"], "started": int(time.time() * 1000), "ms": int(len(audio) * 1000 / RATE)}
        log.info("sound %s (%s, %.1f s, gain %.2f)", clip["name"], sid, len(audio) / RATE, gain)
        self._watch()
        await self._send()
        return f"Playing {clip['name']}"

    def _stop_all_voices(self) -> None:
        self.cable.stop()
        self.local.stop()

    async def stop(self, sid: str | None = None) -> str:
        self.cable.stop(sid)
        self.local.stop(sid)
        return "Stopped"

    # ---- watcher: drop finished sounds, restore Krisp after the tail, retry while not in a call
    def _watch(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._loop())

    async def _loop(self) -> None:
        quiet_since = None
        next_try = 0.0
        while True:
            await asyncio.sleep(0.1)
            if self.playing:
                done = [k for k in self.playing if not (k in self.cable.voices or k in self.local.voices)]
                for k in done:
                    self.playing.pop(k, None)
                if done:
                    await self._send()
            if self.playing:
                quiet_since = None
                continue
            await asyncio.to_thread(self.cable.close_if_idle)
            await asyncio.to_thread(self.local.close_if_idle)
            if quiet_since is None:
                quiet_since = time.monotonic()
            if not self.restore:
                return
            if time.monotonic() - quiet_since < TAIL_S or time.monotonic() < next_try:
                continue
            ok = await self._krisp_back()
            await self._send()
            if ok:
                return
            next_try = time.monotonic() + RETRY_S

    def start(self) -> None:
        """At hub start: finish a restore left over from the last run."""
        if self.restore:
            self._watch()
