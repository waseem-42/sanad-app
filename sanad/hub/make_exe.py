"""Builds .venv/Scripts/Sanad.exe so Task Manager shows "Sanad" instead of two "pythonw.exe".

Sanad.exe is a copy of the base pythonw.exe (plus its DLLs) with its version info rewritten
(FileDescription "Sanad") and Python's icon swapped for Sanad's (web/brand/sanad.ico, 2026-12-05). It sits in .venv/Scripts, so Python finds ../pyvenv.cfg and runs with
the venv's packages, in ONE process (the venv's pythonw.exe is a launcher that starts a second one).
Re-run after recreating the venv or upgrading Python: install_autostart.ps1 does it for you.
"""
import ctypes
import shutil
import struct
import sys
from ctypes import wintypes
from pathlib import Path

NAME = "Sanad"
HUB = Path(__file__).resolve().parent
SCRIPTS = HUB / ".venv" / "Scripts"
RT_ICON, RT_GROUP_ICON, RT_VERSION = 3, 14, 16
ICO = HUB.parent / "web" / "brand" / "sanad.ico"   # the Sanad cloud (brand.py draws it)


def base_dir() -> Path:
    for line in (HUB / ".venv" / "pyvenv.cfg").read_text(encoding="utf-8").splitlines():
        k, _, v = line.partition("=")
        if k.strip() == "home":
            return Path(v.strip())
    return Path(sys.base_prefix)


def _pad(b: bytes) -> bytes:
    return b + b"\0" * (-len(b) % 4)


def _block(key: str, value: bytes = b"", wtype: int = 1, value_len: int = 0, children=()) -> bytes:
    """One VS_VERSIONINFO node: header, key, value, children, each part 4-byte aligned.
    wLength counts up to the end of the last part (no trailing padding)."""
    body = struct.pack("<HHH", 0, 0, 0) + (key + "\0").encode("utf-16-le")
    for part in ([value] if value else []) + list(children):
        body = _pad(body) + part
    return struct.pack("<HHH", len(body), value_len, wtype) + body[6:]


def _string(key: str, val: str) -> bytes:
    data = (val + "\0").encode("utf-16-le")
    return _block(key, data, 1, len(val) + 1)


def version_info(version=(1, 0, 0, 0)) -> bytes:
    ms = (version[0] << 16) | version[1]
    ls = (version[2] << 16) | version[3]
    fixed = struct.pack("<13I", 0xFEEF04BD, 0x00010000, ms, ls, ms, ls, 0x3F, 0, 0x40004, 1, 0, 0, 0)
    v = ".".join(map(str, version))
    strings = [
        _string("CompanyName", NAME),
        _string("FileDescription", NAME),
        _string("FileVersion", v),
        _string("InternalName", NAME),
        _string("OriginalFilename", NAME + ".exe"),
        _string("ProductName", NAME),
        _string("ProductVersion", v),
    ]
    sfi = _block("StringFileInfo", children=[_block("040904B0", children=strings)])
    vfi = _block("VarFileInfo", children=[_block("Translation", struct.pack("<HH", 0x0409, 1200), 0, 4)])
    return _block("VS_VERSION_INFO", fixed, 0, len(fixed), [sfi, vfi])


def set_version(exe: Path) -> None:
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.BeginUpdateResourceW.restype = wintypes.HANDLE
    k.BeginUpdateResourceW.argtypes = [wintypes.LPCWSTR, wintypes.BOOL]
    k.UpdateResourceW.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p, wintypes.WORD,
                                  ctypes.c_void_p, wintypes.DWORD]
    k.EndUpdateResourceW.argtypes = [wintypes.HANDLE, wintypes.BOOL]
    # languages of Python's own version info (deleting one that isn't there breaks the update)
    k.LoadLibraryExW.restype = wintypes.HMODULE
    k.LoadLibraryExW.argtypes = [wintypes.LPCWSTR, wintypes.HANDLE, wintypes.DWORD]
    k.FreeLibrary.argtypes = [wintypes.HMODULE]
    proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMODULE, ctypes.c_void_p, ctypes.c_void_p,
                              wintypes.WORD, ctypes.c_void_p)
    k.EnumResourceLanguagesW.argtypes = [wintypes.HMODULE, ctypes.c_void_p, ctypes.c_void_p, proc, ctypes.c_void_p]
    langs = []
    mod = k.LoadLibraryExW(str(exe), None, 0x2)    # LOAD_LIBRARY_AS_DATAFILE
    cb = proc(lambda m, t, n, lang, p: langs.append(lang) or True)
    k.EnumResourceLanguagesW(mod, RT_VERSION, 1, cb, None)
    k.FreeLibrary(mod)

    h = k.BeginUpdateResourceW(str(exe), False)
    if not h:
        raise OSError(ctypes.get_last_error(), "BeginUpdateResource failed")
    for lang in langs:
        k.UpdateResourceW(h, RT_VERSION, 1, lang, None, 0)
    data = version_info()
    buf = ctypes.create_string_buffer(data, len(data))
    if not k.UpdateResourceW(h, RT_VERSION, 1, 0x0409, buf, len(data)):
        err = ctypes.get_last_error()
        k.EndUpdateResourceW(h, True)
        raise OSError(err, "UpdateResource failed")
    if not k.EndUpdateResourceW(h, False):
        raise OSError(ctypes.get_last_error(), "EndUpdateResource failed")


def ico_parts(ico: bytes) -> tuple[list[tuple[int, int, int, int, int, int]], list[bytes]]:
    """An .ico file -> (entries, images). Entry = (width, height, colors, planes, bitcount, size); images are the raw
    BMP/PNG data, each becoming one RT_ICON."""
    _, kind, count = struct.unpack_from("<HHH", ico, 0)
    if kind != 1 or not count:
        raise ValueError("not an icon file")
    entries, images = [], []
    for i in range(count):
        w, h, colors, _, planes, bits, size, offset = struct.unpack_from("<BBBBHHII", ico, 6 + 16 * i)
        entries.append((w, h, colors, planes or 1, bits or 32, size))
        images.append(ico[offset:offset + size])
    return entries, images


def group_icon(entries: list, first_id: int = 1) -> bytes:
    """RT_GROUP_ICON data: the .ico header with each 16-byte entry's file offset swapped for its RT_ICON id."""
    data = struct.pack("<HHH", 0, 1, len(entries))
    for n, (w, h, colors, planes, bits, size) in enumerate(entries):
        data += struct.pack("<BBBBHHIH", w, h, colors, 0, planes, bits, size, first_id + n)
    return data


def _resources(k, exe: Path, rtype: int) -> list[tuple[object, int]]:
    """Every (name, language) of one resource type in exe (names are ints or strings)."""
    name_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMODULE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)
    lang_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMODULE, ctypes.c_void_p, ctypes.c_void_p,
                                   wintypes.WORD, ctypes.c_void_p)
    k.EnumResourceNamesW.argtypes = [wintypes.HMODULE, ctypes.c_void_p, name_proc, ctypes.c_void_p]
    k.EnumResourceLanguagesW.argtypes = [wintypes.HMODULE, ctypes.c_void_p, ctypes.c_void_p, lang_proc, ctypes.c_void_p]
    k.LoadLibraryExW.restype = wintypes.HMODULE
    k.LoadLibraryExW.argtypes = [wintypes.LPCWSTR, wintypes.HANDLE, wintypes.DWORD]
    k.FreeLibrary.argtypes = [wintypes.HMODULE]
    names, found = [], []
    mod = k.LoadLibraryExW(str(exe), None, 0x2)    # LOAD_LIBRARY_AS_DATAFILE
    if not mod:
        return []
    try:
        def on_name(m, t, name, p):
            names.append(name if name >> 16 == 0 else ctypes.wstring_at(name))   # IS_INTRESOURCE: an id, else a string
            return True
        k.EnumResourceNamesW(mod, rtype, name_proc(on_name), None)
        for name in names:
            ref = name if isinstance(name, int) else ctypes.c_wchar_p(name)
            k.EnumResourceLanguagesW(mod, rtype, ref, lang_proc(lambda m, t, n, lang, p: found.append((name, lang)) or True), None)  # noqa: B023 (the callback runs right here)
    finally:
        k.FreeLibrary(mod)
    return found


def set_icon(exe: Path, ico: Path) -> None:
    """Swaps Python's snake icons in exe for ico (Task Manager, the taskbar and Explorer show this one)."""
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.LoadLibraryExW.restype = wintypes.HMODULE
    k.LoadLibraryExW.argtypes = [wintypes.LPCWSTR, wintypes.HANDLE, wintypes.DWORD]
    k.FreeLibrary.argtypes = [wintypes.HMODULE]
    k.BeginUpdateResourceW.restype = wintypes.HANDLE
    k.BeginUpdateResourceW.argtypes = [wintypes.LPCWSTR, wintypes.BOOL]
    k.UpdateResourceW.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p, wintypes.WORD,
                                  ctypes.c_void_p, wintypes.DWORD]
    k.EndUpdateResourceW.argtypes = [wintypes.HANDLE, wintypes.BOOL]
    old = [(RT_ICON, n, lang) for n, lang in _resources(k, exe, RT_ICON)]
    old += [(RT_GROUP_ICON, n, lang) for n, lang in _resources(k, exe, RT_GROUP_ICON)]
    entries, images = ico_parts(ico.read_bytes())

    h = k.BeginUpdateResourceW(str(exe), False)
    if not h:
        raise OSError(ctypes.get_last_error(), "BeginUpdateResource failed")
    keep = []                                      # buffers must live until EndUpdateResource
    ok = True
    for rtype, name, lang in old:
        ref = name if isinstance(name, int) else ctypes.c_wchar_p(name)
        keep.append(ref)
        k.UpdateResourceW(h, rtype, ref, lang, None, 0)
    for n, img in enumerate(images):
        buf = ctypes.create_string_buffer(img, len(img))
        keep.append(buf)
        ok = ok and bool(k.UpdateResourceW(h, RT_ICON, 1 + n, 0x0409, buf, len(img)))
    grp = group_icon(entries)
    buf = ctypes.create_string_buffer(grp, len(grp))
    ok = ok and bool(k.UpdateResourceW(h, RT_GROUP_ICON, 1, 0x0409, buf, len(grp)))
    if not ok:
        err = ctypes.get_last_error()
        k.EndUpdateResourceW(h, True)
        raise OSError(err, "UpdateResource (icon) failed")
    if not k.EndUpdateResourceW(h, False):
        raise OSError(ctypes.get_last_error(), "EndUpdateResource failed")


def main() -> None:
    base = base_dir()
    for dll in ("python3.dll", f"python{sys.version_info[0]}{sys.version_info[1]}.dll",
                "vcruntime140.dll", "vcruntime140_1.dll"):
        if (base / dll).exists():
            try:
                shutil.copy2(base / dll, SCRIPTS / dll)
            except PermissionError:                # in use by the running hub: the copy there already works
                if not (SCRIPTS / dll).exists():
                    raise
    exe = SCRIPTS / f"{NAME}.exe"
    tmp = exe.with_suffix(".tmp.exe")
    shutil.copy2(base / "pythonw.exe", tmp)
    set_version(tmp)
    if not ICO.exists():
        try:
            import brand                           # draws web/brand/sanad.ico
            brand.write_all()
        except Exception as e:                     # an exe with Python's icon still runs Sanad
            print(f"no Sanad icon ({e})")
    if ICO.exists():
        set_icon(tmp, ICO)
    # a running Sanad.exe can't be overwritten, but it can be renamed: the new one is used from the next start
    for old in SCRIPTS.glob(f"{NAME}.old*.exe"):
        try:
            old.unlink()
        except PermissionError:                    # still running: removed by a later build
            pass
    if exe.exists():
        try:
            exe.unlink()
        except PermissionError:
            n = 1
            while (SCRIPTS / f"{NAME}.old{n}.exe").exists():
                n += 1
            exe.rename(SCRIPTS / f"{NAME}.old{n}.exe")
    tmp.replace(exe)
    print(f"Built {exe}")


if __name__ == "__main__":
    main()
