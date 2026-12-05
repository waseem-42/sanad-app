"""Decode the phone's MediaRecorder stream (webm/opus) to 16 kHz mono int16 PCM with ffmpeg.

MediaRecorder encodes off the page's main thread, so audio survives UI jank on the old phone
(ScriptProcessor capture dropped chunks and garbled speech).
"""
import asyncio
import shutil
import subprocess
import threading

from config import CREATE_NO_WINDOW, LOG_DIR

FFMPEG = shutil.which("ffmpeg") or "ffmpeg"


class WebmDecoder:
    def __init__(self, loop: asyncio.AbstractEventLoop, on_pcm):
        """on_pcm(bytes) is an async callback, scheduled on `loop`."""
        self.proc = subprocess.Popen(
            [FFMPEG, "-hide_banner", "-loglevel", "error",
             "-fflags", "nobuffer", "-probesize", "4096", "-analyzeduration", "0",
             "-f", "matroska", "-i", "pipe:0",
             "-f", "s16le", "-ac", "1", "-ar", "16000", "pipe:1"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=open(LOG_DIR / "ffmpeg.log", "ab"),
            creationflags=CREATE_NO_WINDOW, bufsize=0)
        self.loop, self.on_pcm = loop, on_pcm
        self._raw = open(LOG_DIR / "mic_raw.webm", "wb")
        self._raw_left = 200_000
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        while True:
            data = self.proc.stdout.read(2560)      # 80 ms
            if not data:
                break
            asyncio.run_coroutine_threadsafe(self.on_pcm(data), self.loop)

    def write(self, chunk: bytes) -> None:
        if self._raw_left > 0:                       # keep the first ~200 KB for debugging
            self._raw.write(chunk)
            self._raw_left -= len(chunk)
            if self._raw_left <= 0:
                self._raw.close()
        try:
            self.proc.stdin.write(chunk)
        except (BrokenPipeError, OSError):
            pass

    def close(self) -> None:
        try:
            self.proc.stdin.close()
        except OSError:
            pass
        try:
            self.proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            self.proc.kill()
