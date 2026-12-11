"""Screensaver uploads with a fake request, converter and UI."""
import importlib
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest


@pytest.fixture
def saver(tmp_path, monkeypatch):
    ui = SimpleNamespace(push_settings=AsyncMock())
    stub = SimpleNamespace(ui=ui)
    monkeypatch.setitem(sys.modules, "server", stub)
    routes = importlib.import_module("routes.routes_admin")
    monkeypatch.setattr(routes, "S", stub)
    monkeypatch.setattr(routes, "GIF_DIR", tmp_path)
    monkeypatch.setattr(routes.routes_phone, "GIF_DIR", tmp_path)
    return routes


class Upload:
    async def stream(self):
        yield b"new video"


def test_upload_target_preserves_unicode_and_extension_when_truncated(saver):
    assert saver._saver_upload_target(r"C:\fakepath\شاشة جديدة.PNG") == ("شاشة_جديدة.PNG", ".png")
    assert saver._saver_upload_target("x" * 100 + ".WebM") == ("x" * 76 + ".mp4", ".webm")
    assert saver._saver_upload_target("archive.zip") is None
    assert saver._saver_upload_target("missing-extension") is None


@pytest.mark.parametrize("fails", [False, True])
async def test_video_replacement_publishes_only_after_conversion(saver, tmp_path, monkeypatch, fails):
    existing = tmp_path / "clip.mp4"
    existing.write_bytes(b"old video")

    def convert(src, staged):
        staged.write_bytes(b"partial video")
        assert src.read_bytes() == b"new video"
        assert existing.read_bytes() == b"old video"
        assert saver.routes_phone.list_gifs() == ["clip.mp4"]
        if fails:
            raise RuntimeError("conversion failed")
        staged.write_bytes(b"complete video")

    monkeypatch.setattr(saver.routes_phone, "to_phone_video", convert)
    result = await saver.admin_upload_gif(Upload(), "clip.mov")
    if fails:
        assert result.status_code == 400
        assert existing.read_bytes() == b"old video"
        saver.S.ui.push_settings.assert_not_awaited()
    else:
        assert result == {"ok": True, "gifs": ["clip.mp4"], "name": "clip.mp4"}
        assert existing.read_bytes() == b"complete video"
        saver.S.ui.push_settings.assert_awaited_once()
    assert list(tmp_path.iterdir()) == [existing]
