"""What the PC is playing (Windows media sessions, like the volume flyout) + prev / play-pause / next.
Idea taken from PhoneBox's "Now playing" widget."""
import asyncio
import logging

log = logging.getLogger("media")

try:
    from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as _Manager
except Exception as e:      # package missing: the feature just stays off
    _Manager = None
    log.warning("now playing unavailable: %s", e)

# PlaybackStatus: 0 closed, 1 opened, 2 changing, 3 stopped, 4 playing, 5 paused
PLAYING = 4

APP_NAMES = {"spotify": "Spotify", "chrome": "Chrome", "msedge": "Edge", "firefox": "Firefox",
             "zunemusic": "Media Player", "microsoft.media.player": "Media Player", "vlc": "VLC",
             "stremio": "Stremio", "discord": "Discord", "brave": "Brave", "opera": "Opera"}


def app_name(aumid: str) -> str:
    a = (aumid or "").lower()
    for key, name in APP_NAMES.items():
        if key in a:
            return name
    tail = (aumid or "").split("!")[0].split("\\")[-1]
    return tail.removesuffix(".exe").split("_")[0].split(".")[-1][:20] or "Media"


class NowPlaying:
    def __init__(self, notify):
        self.notify = notify          # async callback(dict | None)
        self.state: dict | None = None
        self._mgr = None

    async def _session(self):
        if _Manager is None:
            return None
        if self._mgr is None:
            self._mgr = await _Manager.request_async()
        return self._mgr.get_current_session()

    async def read(self) -> dict | None:
        s = await self._session()
        if s is None:
            return None
        p = await s.try_get_media_properties_async()
        info = s.get_playback_info()
        status = int(info.playback_status)
        title = (p.title or "").strip()
        if not title or status in (0, 3):
            return None
        c = info.controls
        return {"title": title, "artist": (p.artist or p.album_artist or "").strip(),
                "app": app_name(s.source_app_user_model_id), "playing": status == PLAYING,
                "prev": bool(c.is_previous_enabled), "next": bool(c.is_next_enabled)}

    async def loop(self, enabled) -> None:
        while True:
            try:
                st = await self.read() if enabled() else None
            except Exception as e:
                log.debug("read failed: %s", e)
                self._mgr = None
                st = None
            if st != self.state:
                self.state = st
                await self.notify(st)
            await asyncio.sleep(1.5)

    async def control(self, cmd: str) -> bool:
        s = await self._session()
        if s is None:
            return False
        if cmd == "toggle":
            ok = await s.try_toggle_play_pause_async()
        elif cmd == "next":
            ok = await s.try_skip_next_async()
        elif cmd == "prev":
            ok = await s.try_skip_previous_async()
        else:
            return False
        return bool(ok)
