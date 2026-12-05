"""Builds .venv/Scripts/Sanad.exe so Task Manager shows "Sanad" instead of two "pythonw.exe".

Sanad.exe is a copy of the base pythonw.exe (plus its DLLs) with its version info rewritten
(FileDescription "Sanad"). It sits in .venv/Scripts, so Python finds ../pyvenv.cfg and runs with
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
RT_VERSION = 16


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


def main() -> None:
    base = base_dir()
    for dll in ("python3.dll", f"python{sys.version_info[0]}{sys.version_info[1]}.dll",
                "vcruntime140.dll", "vcruntime140_1.dll"):
        if (base / dll).exists():
            shutil.copy2(base / dll, SCRIPTS / dll)
    exe = SCRIPTS / f"{NAME}.exe"
    tmp = exe.with_suffix(".tmp.exe")
    shutil.copy2(base / "pythonw.exe", tmp)
    set_version(tmp)
    tmp.replace(exe)                               # fails if Sanad.exe is running: stop the hub first
    print(f"Built {exe}")


if __name__ == "__main__":
    main()
