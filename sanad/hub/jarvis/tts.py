"""Jarvis's voice: text -> WAV bytes (played on the PC or the phone).

Engines: Kokoro (natural, default; ~0.3x real time on the CPU) and Piper (older, robotic, fallback).
`config` is settings["tts"], set by main (same dict object, so /admin changes apply on the next sentence).
"""
import io
import logging
import threading
import wave

from config import MODELS_DIR

log = logging.getLogger("tts")
logging.getLogger("phonemizer").setLevel(logging.ERROR)   # "words count mismatch" on every sentence: harmless

MODELS = MODELS_DIR
PIPER_PATH = MODELS / "en_US-lessac-medium.onnx"
KOKORO_MODEL = MODELS / "kokoro-v1.0.onnx"
KOKORO_VOICES = MODELS / "voices-v1.0.bin"

# English Kokoro voices worth offering (bm/bf = British, am/af = American). Name -> label for /admin.
VOICES = {
    "bm_george": "George (British man)",
    "bm_lewis": "Lewis (British man, deep)",
    "bm_fable": "Fable (British man, light)",
    "bm_daniel": "Daniel (British man, calm)",
    "am_michael": "Michael (American man)",
    "am_adam": "Adam (American man)",
    "am_fenrir": "Fenrir (American man, strong)",
    "am_onyx": "Onyx (American man, deep)",
    "am_echo": "Echo (American man)",
    "bf_emma": "Emma (British woman)",
    "bf_isabella": "Isabella (British woman)",
    "af_heart": "Heart (American woman)",
    "af_bella": "Bella (American woman)",
    "af_nicole": "Nicole (American woman, soft)",
}
DEFAULT = {"engine": "kokoro", "voice": "bm_george", "speed": 1.0}

config: dict = dict(DEFAULT)
_piper = None
_kokoro = None
_lock = threading.Lock()


def _load_piper():
    global _piper
    if _piper is None:
        from piper import PiperVoice
        _piper = PiperVoice.load(str(PIPER_PATH))
    return _piper


def _load_kokoro():
    global _kokoro
    if _kokoro is None:
        from kokoro_onnx import Kokoro
        _kokoro = Kokoro(str(KOKORO_MODEL), str(KOKORO_VOICES))
    return _kokoro


def warm() -> None:
    with _lock:
        if config.get("engine") == "kokoro":
            try:
                _load_kokoro().create("Ready.", voice=_voice_name(), lang="en-gb")   # first run is slow
                return
            except Exception:
                log.exception("Kokoro failed to load; using Piper")
        _load_piper()


def _voice_name() -> str:
    v = config.get("voice") or DEFAULT["voice"]
    return v if v in VOICES else DEFAULT["voice"]


def _kokoro_wav(text: str, voice: str | None = None) -> bytes:
    import numpy as np
    voice = voice or _voice_name()
    speed = min(1.5, max(0.6, float(config.get("speed") or 1.0)))
    samples, rate = _load_kokoro().create(text, voice=voice, speed=speed,
                                          lang="en-gb" if voice.startswith("b") else "en-us")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes((np.clip(samples, -1, 1) * 32767).astype(np.int16).tobytes())
    return buf.getvalue()


def _piper_wav(text: str) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        _load_piper().synthesize_wav(text, w)
    return buf.getvalue()


def split_for_speech(text: str, first_min: int = 15, rest_min: int = 40) -> list[str]:
    """Pieces to synthesize one after another, so the first one plays while the rest is made: a whole 3-sentence
    answer took 3.6 s before any sound, its first clause well under 1 s (2026-11-26). First piece = the first clause
    (15+ chars, ends at , ; : . ! ?), then whole sentences of 40+ chars. Short text stays one piece."""
    import re
    text = " ".join((text or "").split())
    if len(text) < 60:
        return [text] if text else []
    out, buf, first = [], "", True
    for piece in re.split(r"(?<=[.!?؟,;:،])\s+", text):
        buf = f"{buf} {piece}".strip()
        enough = len(buf) >= (first_min if first else rest_min)
        ends = re.search(r"[.!?؟]$", buf) or (first and re.search(r"[,;:،]$", buf))
        if enough and ends:
            out.append(buf)
            buf, first = "", False
    if buf:
        if out and len(buf) < 25:                   # a short tail: say it with the piece before
            out[-1] = f"{out[-1]} {buf}"
        else:
            out.append(buf)
    return out


def speak(text: str, volume: float = 2.0, voice: str | None = None) -> bytes:
    """volume: 1.0 = normalized to full scale; above 1 pushes loudness further with a soft limiter.
    voice: a Kokoro voice to use just this once (the /admin preview)."""
    with _lock:
        wav = None
        if voice or config.get("engine") == "kokoro":
            try:
                wav = _kokoro_wav(text, voice)
            except Exception:
                log.exception("Kokoro failed; using Piper")
        if wav is None:
            wav = _piper_wav(text)
    return _louder(wav, volume)


def _louder(wav: bytes, volume: float) -> bytes:
    """Peak-normalize, apply the gain, and squash only the peaks above KNEE (the old tanh over the whole
    signal made 400 % sound harsh and metallic)."""
    import numpy as np
    knee = 0.7
    with wave.open(io.BytesIO(wav)) as r:
        params = r.getparams()
        x = np.frombuffer(r.readframes(r.getnframes()), np.int16).astype(np.float32) / 32768
    peak = float(np.abs(x).max()) or 1.0
    x = x / peak * max(0.1, volume)
    a = np.abs(x)
    over = a > knee
    if over.any():   # smooth curve from the knee up to 1.0: linear below it, never clips above it
        a[over] = knee + (1 - knee) * np.tanh((a[over] - knee) / (1 - knee))
        x = np.sign(x) * a
    x = np.clip(x * 0.97, -1, 1)
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setparams(params)
        w.writeframes((x * 32767).astype(np.int16).tobytes())
    return out.getvalue()
