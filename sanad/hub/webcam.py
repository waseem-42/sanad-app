"""Phone camera -> PC webcam.

The Sanad phone page records the rear camera with MediaRecorder (webm/vp8) and streams it to /ws/cam.
ffmpeg decodes it to raw RGB frames, and pyvirtualcam feeds "OBS Virtual Camera" at a steady fps
(repeating the last frame when the phone is slower), so any app (Zoom, Discord, Teams, OBS...)
can pick it like a normal webcam.
"""
import logging
import shutil
import subprocess
import threading
import time

import numpy as np

from config import CREATE_NO_WINDOW, LOG_DIR

log = logging.getLogger("webcam")
FFMPEG = shutil.which("ffmpeg") or "ffmpeg"
WEBM_MAGIC = b"\x1a\x45\xdf\xa3"

RESOLUTIONS = {"480p": (640, 480), "720p": (1280, 720), "1080p": (1920, 1080)}
DEFAULTS = {"resolution": "720p", "fps": 30, "bitrate": 2500, "camera": "back"}


class VideoPipe:
    """webm bytes in -> latest RGB frame (numpy) out."""

    def __init__(self, width: int, height: int):
        self.w, self.h = width, height
        self.latest: np.ndarray | None = None
        self.frames = 0
        self._dumped = 0
        self.proc = subprocess.Popen(
            [FFMPEG, "-hide_banner", "-loglevel", "error", "-flags", "low_delay",
             "-probesize", "32768", "-analyzeduration", "0",
             "-f", "matroska", "-i", "pipe:0",
             "-vf", f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
                    f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2",
             "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=open(LOG_DIR / "ffmpeg-cam.log", "ab"),
            creationflags=CREATE_NO_WINDOW, bufsize=0)
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        size = self.w * self.h * 3
        while True:
            buf = bytearray()
            while len(buf) < size:
                chunk = self.proc.stdout.read(size - len(buf))
                if not chunk:
                    return
                buf += chunk
            self.latest = np.frombuffer(bytes(buf), np.uint8).reshape(self.h, self.w, 3)
            self.frames += 1

    def write(self, data: bytes) -> None:
        if self._dumped < 4_000_000:          # debug: first ~4 MB of the phone stream
            with open(LOG_DIR / "cam_raw.webm", "ab" if self._dumped else "wb") as f:
                f.write(data)
            self._dumped += len(data)
        try:
            self.proc.stdin.write(data)
        except OSError:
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


class Webcam:
    def __init__(self):
        self.on = False
        self.pipe: VideoPipe | None = None
        self.size = RESOLUTIONS["720p"]
        self.fps = 30
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.status = "off"

    # ---------------------------------------------------------- virtual camera output
    def start_output(self, resolution: str, fps: int) -> None:
        self.stop_output()
        self.size = RESOLUTIONS.get(resolution, RESOLUTIONS["720p"])
        self.fps = int(fps) or 30
        self._stop.clear()
        self._thread = threading.Thread(target=self._run_cam, daemon=True)
        self._thread.start()

    def stop_output(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=3)
        self._thread = None

    def _run_cam(self) -> None:
        import pyvirtualcam
        w, h = self.size
        black = np.zeros((h, w, 3), np.uint8)
        cam_ctx = None
        for attempt in range(4):       # "could not be started" = the previous output (or OBS) still holds it for ~1 s
            try:
                cam_ctx = pyvirtualcam.Camera(width=w, height=h, fps=self.fps, backend="obs")
                break
            except Exception as e:
                log.warning("virtual camera busy (try %d of 4): %s", attempt + 1, str(e).splitlines()[-1])
                if self._stop.wait(1.0):
                    break
        if cam_ctx is None:
            self.status = ("off" if self._stop.is_set()
                           else "error: OBS Virtual Camera is busy (is OBS's own virtual camera on?)")
            return
        try:
            with cam_ctx as cam:
                log.info("virtual camera %s %dx%d@%d", cam.device, w, h, self.fps)
                self.status = "waiting for phone"
                while not self._stop.is_set():
                    frame = self.pipe.latest if self.pipe else None
                    if frame is not None and frame.shape[:2] == (h, w):
                        self.status = "live"
                        cam.send(frame)
                    else:
                        self.status = "waiting for phone"      # phone stream ended (was stuck on "live")
                        cam.send(black)
                    cam.sleep_until_next_frame()
        except Exception as e:
            log.exception("virtual camera failed")
            self.status = f"error: {e}"
        finally:
            if self._stop.is_set():
                self.status = "off"

    # ---------------------------------------------------------- phone stream input
    def new_stream(self) -> VideoPipe:
        if self.pipe:
            self.pipe.close()
        self.pipe = VideoPipe(*self.size)
        return self.pipe

    def end_stream(self, pipe: VideoPipe) -> None:
        pipe.close()
        if self.pipe is pipe:
            self.pipe = None


cam = Webcam()
