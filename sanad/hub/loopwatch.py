"""Event-loop stall watchdog (2026-12-09).

The PC sound on the phone stuttered because something froze the hub's event loop for ~200 ms every 10 s, and every
freeze held back the 20 ms audio packets. A daemon thread pings the loop every 50 ms; when a ping isn't answered
within STALL_MS it logs where the loop thread is stuck (its innermost frames in Sanad's own code), so the next
blocking call shows up in hub.log by name instead of as a mystery stutter. At most one line per spot per minute.
"""
import asyncio
import logging
import sys
import threading
import time
import traceback

log = logging.getLogger("loopwatch")

STALL_MS = 150
_seen: dict[str, float] = {}


def _where(frame) -> str:
    """The innermost few frames, Sanad's own files first (site-packages only when nothing of ours is on top)."""
    stack = traceback.extract_stack(frame)
    ours = [f for f in stack if "site-packages" not in f.filename and "\\Lib\\" not in f.filename]
    pick = (ours or stack)[-3:]
    tail = stack[-1]
    spot = " > ".join(f"{f.filename.rsplit(chr(92), 1)[-1]}:{f.lineno} {f.name}" for f in pick)
    if pick and tail is not pick[-1]:
        spot += f" > {tail.filename.rsplit(chr(92), 1)[-1]}:{tail.lineno} {tail.name}"
    return spot


def start(loop: asyncio.AbstractEventLoop) -> None:
    loop_tid = threading.get_ident()
    beat = [time.perf_counter()]

    def ack() -> None:
        beat[0] = time.perf_counter()

    def watch() -> None:
        reported = False
        while not loop.is_closed():
            time.sleep(0.05)
            try:
                loop.call_soon_threadsafe(ack)
            except RuntimeError:
                return
            late = (time.perf_counter() - beat[0]) * 1000
            if late < STALL_MS:
                reported = False
                continue
            if reported:
                continue
            frame = sys._current_frames().get(loop_tid)
            if frame is None:
                continue
            spot = _where(frame)
            reported = True
            now = time.monotonic()
            if now - _seen.get(spot, -1e9) > 60:
                _seen[spot] = now
                log.warning("event loop blocked %.0f ms+ at %s", late, spot)

    threading.Thread(target=watch, name="loopwatch", daemon=True).start()
