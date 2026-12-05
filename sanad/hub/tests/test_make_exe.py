"""The hub's Sanad.exe wears Sanad's icon, not Python's (2026-12-05, user: "make sure he has the icon")."""
import shutil
import struct
import sys

import pytest

import make_exe


def test_ico_parts_and_group():
    entries, images = make_exe.ico_parts(make_exe.ICO.read_bytes())
    assert len(entries) == len(images) >= 4
    assert {e[0] for e in entries} >= {16, 32, 48}            # small sizes for Task Manager and the taskbar
    assert all(len(img) == e[5] for e, img in zip(entries, images))
    grp = make_exe.group_icon(entries)
    assert struct.unpack_from("<HHH", grp) == (0, 1, len(entries))
    assert len(grp) == 6 + 14 * len(entries)
    ids = [struct.unpack_from("<H", grp, 6 + 14 * n + 12)[0] for n in range(len(entries))]
    assert ids == list(range(1, len(entries) + 1))


@pytest.mark.skipif(sys.platform != "win32", reason="Windows resources")
def test_set_icon_on_a_copy(tmp_path):
    import ctypes
    base = make_exe.base_dir() / "pythonw.exe"
    if not base.exists():
        pytest.skip("no base pythonw.exe")
    exe = tmp_path / "Sanad.exe"
    shutil.copy2(base, exe)
    make_exe.set_icon(exe, make_exe.ICO)
    k = ctypes.WinDLL("kernel32")
    icons = make_exe._resources(k, exe, make_exe.RT_ICON)
    groups = make_exe._resources(k, exe, make_exe.RT_GROUP_ICON)
    assert len(icons) == len(make_exe.ico_parts(make_exe.ICO.read_bytes())[0])   # Python's own icons are gone
    assert [n for n, _ in groups] == [1]
