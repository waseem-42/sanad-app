"""Jarvis listens through a PC microphone instead of the phone (/admin → Jarvis → Talk & settings → Voice & typing → Microphone).

A PortAudio input stream (MME, so Windows resamples to 16 kHz mono int16 for us) is opened on the picked device
("" = the Windows default recording device). The audio callback hands each 80 ms block to the event loop, where
the hub feeds it to `Voice.feed` exactly like the phone's mic. A small supervisor thread (re)opens the stream when
the setting changes, when opening failed, or when no audio arrived for a few seconds (device unplugged / Windows
switched it), so a mic plugged in later just starts working.
PortAudio open/start/close go through the hub's `_sd_lock` (shared with Jarvis's voice playback).
"""
import asyncio
import logging
import threading
import time

import numpy as np

log = logging.getLogger("pcmic")

RATE = 16000
BLOCK = 1280          # 80 ms = voice.WAKE_CHUNK
STALL_S = 5.0         # no callback for this long while open -> reopen
RETRY_S = 10.0        # wait between failed opens


def _inputs(api_name: str) -> list[tuple[int, str]]:
    import sounddevice as sd
    apis = [i for i, a in enumerate(sd.query_hostapis()) if a["name"] == api_name]
    return [(i, d["name"]) for i, d in enumerate(sd.query_devices())
            if d["max_input_channels"] > 0 and d["hostapi"] in apis]


def input_devices() -> list[str]:
    """The PC's recording devices with their full names (WASAPI = Windows' working endpoints; MME cuts names at
    31 characters, "CABLE Output (VB-Audio Virtual "). Falls back to MME. Newly plugged mics need a hub restart
    (PortAudio reads the list once)."""
    names = [n for _, n in _inputs("Windows WASAPI")] or [n for _, n in _inputs("MME")]
    seen, out = set(), []
    for n in names:
        if n not in seen and not n.startswith("Microsoft Sound Mapper") and not n.startswith("Primary Sound"):
            seen.add(n)
            out.append(n)
    return out


def default_input() -> str:
    """Name of the Windows default recording device ("" if unknown)."""
    import sounddevice as sd
    for api in sd.query_hostapis():
        if api["name"] == "Windows WASAPI" and api["default_input_device"] >= 0:
            return sd.query_devices(api["default_input_device"])["name"]
    return ""


def _device_index(name: str):
    """MME index for a device name (exact, else the MME name it starts with: MME cuts long names); -1 = not found."""
    if not name:
        return None
    mme = [(i, n) for i, n in _inputs("MME") if not n.startswith("Microsoft Sound Mapper")]
    exact = [i for i, n in mme if n == name]
    if exact:
        return exact[0]
    cut = sorted(((len(n.rstrip()), i) for i, n in mme if len(n.rstrip()) >= 8 and name.startswith(n.rstrip())),
                 reverse=True)
    return cut[0][1] if cut else -1


class PCMic:
    def __init__(self, sd_lock: threading.Lock):
        self._sd_lock = sd_lock
        self.want_on = False
        self.want_device = ""
        self.on = False                  # stream open and running
        self.device = ""                 # name it opened ("" = Windows default)
        self.error = ""
        self.level = 0                   # RMS of the last block (int16 units), for /admin
        self.last_block = 0.0
        self._stream = None
        self._opened_for = None
        self._next_try = 0.0
        self._loop: asyncio.AbstractEventLoop | None = None
        self._queue: asyncio.Queue | None = None
        self._wake = threading.Event()

    # ------------------------------------------------------------ control (any thread)
    def configure(self, on: bool, device: str) -> None:
        self.want_on, self.want_device = bool(on), device or ""
        self._next_try = 0.0
        self._wake.set()

    def status(self) -> dict:
        return {"on": self.on, "device": self.device, "error": self.error, "level": self.level,
                "quiet_s": round(time.time() - self.last_block, 1) if self.last_block else None}

    # ------------------------------------------------------------ hub side
    async def run(self, feed, paused) -> None:
        """Feed PC mic audio to `feed(pcm_bytes)` while `paused()` is False. Runs for the hub's lifetime."""
        self._loop = asyncio.get_running_loop()
        self._queue = asyncio.Queue(maxsize=200)      # ~16 s; dropped beyond that (feed stuck)
        threading.Thread(target=self._supervise, name="pcmic", daemon=True).start()
        while True:
            pcm = await self._queue.get()
            if not self.want_on or paused():
                continue
            try:
                await feed(pcm)
            except Exception:
                log.exception("feeding PC mic audio failed")

    def _put(self, pcm: bytes) -> None:
        try:
            self._queue.put_nowait(pcm)
        except asyncio.QueueFull:
            pass

    # ------------------------------------------------------------ audio thread
    def _cb(self, indata, _frames, _t, _status) -> None:
        self.last_block = time.time()
        a = indata[:, 0]
        self.level = int(np.sqrt(np.mean(a.astype(np.float32) ** 2)))
        if self._loop is not None:
            self._loop.call_soon_threadsafe(self._put, a.tobytes())

    # ------------------------------------------------------------ supervisor thread
    def _supervise(self) -> None:
        while True:
            self._wake.wait(1.0)
            self._wake.clear()
            try:
                self._tick()
            except Exception:
                log.exception("PC mic supervisor")

    def _tick(self) -> None:
        want = (self.want_on, self.want_device)
        if self._stream is not None:
            stalled = time.time() - self.last_block > STALL_S
            if want == self._opened_for and not stalled:
                return
            if stalled and want == self._opened_for:
                log.warning("PC mic: no audio for %.0f s; reopening", time.time() - self.last_block)
                self.error = "no audio from the device; reopening"
            self._close()
        if not self.want_on:
            self.error = ""
            return
        if time.time() < self._next_try:
            return
        self._open()

    def _open(self) -> None:
        import sounddevice as sd
        name = self.want_device
        idx = _device_index(name)
        if idx == -1:
            self.error = f"'{name}' not found (unplugged?)"
            self._next_try = time.time() + RETRY_S
            return
        with self._sd_lock:
            try:
                s = sd.InputStream(samplerate=RATE, channels=1, dtype="int16", device=idx,
                                   blocksize=BLOCK, callback=self._cb)
                s.start()
            except Exception as e:
                self.error = f"can't open the mic: {e}"
                self._next_try = time.time() + RETRY_S
                log.warning("PC mic open failed (%s): %s", name or "Windows default", e)
                return
        self._stream, self._opened_for = s, (self.want_on, name)
        self.on, self.device, self.error = True, name, ""
        self.last_block = time.time()            # grace period before the stall check
        log.info("PC mic on (%s)", name or "Windows default")

    def _close(self) -> None:
        s, self._stream, self._opened_for = self._stream, None, None
        self.on, self.level = False, 0
        with self._sd_lock:
            try:
                s.stop()
                s.close()
            except Exception:
                log.exception("closing the PC mic failed")
        log.info("PC mic off")
