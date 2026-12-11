"""PC sound out of the phone speaker ("Hey Jarvis, play the sound on the phone").

Everything the PC plays on its default output (YouTube, Spotify, games…) is captured with WASAPI loopback
(PyAudioWPatch), mixed to mono 16-bit PCM and streamed over /ws/pcaudio to the phone page, which plays it with
Web Audio. The PC output is muted meanwhile: loopback still captures a muted endpoint (tested 2026-11-18), so the
sound comes only from the phone. Turning it off (or the phone page going away, night mode, PC sleep) restores the
previous mute state. A flag file makes a crashed hub unmute the PC on its next start.

Sanad Remote (2026-12-04, user: "i cant hear my pc from my phone, give the choice"): a signed-in /remote viewer that
turns Sound on gets the same capture at half the rate (24 kHz mono, ~384 kbit/s) over its /ws/remote; the PC's own
speakers are left alone (only the panel mode above mutes them). Capture runs only while the panel mode is on or a
remote viewer listens.
"""
import asyncio
import concurrent.futures
import logging
import threading

import numpy as np

from background import spawn
from config import LOG_DIR

log = logging.getLogger("pcaudio")

FLAG = LOG_DIR / "pcaudio_muted.flag"     # exists while the hub holds the PC muted
CHUNK = 960                               # frames per packet (20 ms at 48 kHz)

def half_rate(data: bytes) -> bytes:
    """Mono int16 at half the sample rate (each pair of samples averaged: a cheap low-pass before dropping half)."""
    pcm = np.frombuffer(data, np.int16)
    if len(pcm) % 2:
        pcm = pcm[:-1]
    return pcm.reshape(-1, 2).mean(axis=1).astype(np.int16).tobytes()


# All COM work (pycaw / comtypes) on one thread: comtypes initializes COM on the thread that imports it,
# and the main thread already belongs to winrt (now playing).
_com = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="pcaudio-com")


def _endpoint():
    from pycaw.pycaw import AudioUtilities
    return AudioUtilities.GetSpeakers().EndpointVolume


def _mute(on: bool):
    v = _endpoint()
    was = bool(v.GetMute())
    v.SetMute(1 if on else 0, None)
    return was


def restore_after_crash() -> None:
    """The hub died while the PC was muted for the phone: give the PC its sound back."""
    if FLAG.exists():
        try:
            _com.submit(_mute, False).result(5)
            log.info("PC unmuted (left muted by a previous run)")
        except Exception:
            log.exception("could not unmute the PC")
        FLAG.unlink(missing_ok=True)


class PCAudio:
    def __init__(self):
        self.on = False
        self.rate = 48000
        self.device = ""
        self.clients: set = set()
        self._pa = None
        self._stream = None
        self._was_muted = False
        self._lock = threading.Lock()
        self._alock = asyncio.Lock()
        self._loop: asyncio.AbstractEventLoop | None = None
        self.remote: dict = {}            # Sanad Remote viewers with Sound on: key -> async send(bytes)

    # ---------------------------------------------------------------- capture (PortAudio callback thread)
    def _open(self) -> None:
        import pyaudiowpatch as pyaudio
        pa = pyaudio.PyAudio()
        try:
            wasapi = pa.get_host_api_info_by_type(pyaudio.paWASAPI)
            out = pa.get_device_info_by_index(wasapi["defaultOutputDevice"])
            loop_dev = next((d for d in pa.get_loopback_device_info_generator() if out["name"] in d["name"]), None)
            if loop_dev is None:
                raise RuntimeError(f"no loopback device for {out['name']}")
            ch = int(loop_dev["maxInputChannels"]) or 2
            self.rate = int(loop_dev["defaultSampleRate"])
            self.device = out["name"]

            def callback(data, frames, info, status):
                pcm = np.frombuffer(data, np.int16)
                if ch > 1:
                    pcm = pcm.reshape(-1, ch).mean(axis=1).astype(np.int16)
                if self._loop is not None and (self.clients or self.remote):
                    self._loop.call_soon_threadsafe(self._fan_out, pcm.tobytes())
                return None, pyaudio.paContinue

            self._stream = pa.open(format=pyaudio.paInt16, channels=ch, rate=self.rate, input=True,
                                   input_device_index=loop_dev["index"], frames_per_buffer=CHUNK,
                                   stream_callback=callback)
            self._stream.start_stream()
            self._pa = pa
        except Exception:
            pa.terminate()
            raise

    def _close(self) -> None:
        try:
            if self._stream is not None:
                self._stream.stop_stream()
                self._stream.close()
        finally:
            self._stream = None
            if self._pa is not None:
                self._pa.terminate()
            self._pa = None

    def _fan_out(self, data: bytes) -> None:
        if self.on:
            for ws in list(self.clients):
                spawn(self._send(ws, data), "pc sound to phone")
        if self.remote:
            half = b"A" + half_rate(data)          # "A" = audio (a JPEG frame starts with 0xFF 0xD8)
            for key, send in list(self.remote.items()):
                spawn(self._send_remote(key, send, half), "pc sound to remote")

    async def _send_remote(self, key, send, data: bytes) -> None:
        try:
            await send(data)
        except Exception:
            self.remote.pop(key, None)

    async def _send(self, ws, data: bytes) -> None:
        try:
            await ws.send_bytes(data)
        except Exception:
            self.clients.discard(ws)

    # ---------------------------------------------------------------- on / off
    async def _ensure_open(self) -> None:
        self._loop = asyncio.get_running_loop()
        if self._stream is None:
            await asyncio.to_thread(self._open)

    async def _close_if_idle(self) -> None:
        if not self.on and not self.remote and self._stream is not None:
            await asyncio.to_thread(self._close)

    @property
    def remote_rate(self) -> int:
        return self.rate // 2

    async def listen(self, key, send) -> str:
        """A Sanad Remote viewer turned Sound on: "" or why it can't."""
        async with self._alock:
            try:
                await self._ensure_open()
            except Exception as e:
                log.exception("loopback capture failed")
                return f"Couldn't capture the PC sound: {e}"
            self.remote[key] = send
        log.info("PC sound -> remote viewer (%s, %d Hz)", self.device, self.remote_rate)
        return ""

    async def unlisten(self, key) -> None:
        async with self._alock:
            if self.remote.pop(key, None) is not None:
                await self._close_if_idle()
                log.info("PC sound -> remote viewer stopped")

    async def start(self) -> str:
        if self.on:
            return "PC sound is already on the phone."
        try:
            async with self._alock:
                await self._ensure_open()
        except Exception as e:
            log.exception("loopback capture failed")
            return f"I couldn't capture the PC sound: {e}"
        self._was_muted = await asyncio.wrap_future(_com.submit(_mute, True))
        FLAG.write_text("1")
        self.on = True
        log.info("PC sound -> phone (%s, %d Hz); PC muted (was muted: %s)", self.device, self.rate, self._was_muted)
        return "PC sound is on the phone now."

    async def stop(self) -> str:
        if not self.on:
            return "PC sound is already on the PC."
        self.on = False
        async with self._alock:
            await self._close_if_idle()            # a remote viewer may still be listening
        try:
            if not self._was_muted:
                await asyncio.wrap_future(_com.submit(_mute, False))
        finally:
            FLAG.unlink(missing_ok=True)
        log.info("PC sound back on the PC")
        return "PC sound is back on the PC."
