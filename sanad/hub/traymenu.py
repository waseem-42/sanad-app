"""The tray menu in Sanad's own dark look (2026-12-06, user: "make it dark the same color with app").

pystray builds a plain Windows menu (light, system font). This makes every item owner-drawn in the /admin colours
(web/theme.css: card #0e0f12, hairline #1f2126, text #e9ebf1, Sanad Blue #4c9aff) with Segoe Fluent icons, a
blue-tinted hover pill, coloured status dots and radio dots, and asks Windows for its dark menu frame (uxtheme's
SetPreferredAppMode, so the border and the shadow are dark too). The menu stays a real Windows menu: keyboard,
submenus and click-away still work.

Windows only; tray.py falls back to the plain menu if anything here fails. Nothing here acts on the PC.
"""
from __future__ import annotations

import ctypes
import logging
import os
from ctypes import wintypes

log = logging.getLogger("tray")


def _hex(c: str) -> int:
    """'#4c9aff' -> COLORREF (0x00BBGGRR)."""
    r, g, b = int(c[1:3], 16), int(c[3:5], 16), int(c[5:7], 16)
    return r | g << 8 | b << 16


def _mix(a: str, b: str, t: float) -> str:
    """t of colour a over colour b."""
    ca = [int(a[i:i + 2], 16) for i in (1, 3, 5)]
    cb = [int(b[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(x * t + y * (1 - t)):02x}" for x, y in zip(ca, cb))


# web/theme.css (--s-*): keep these the app's colours
PALETTE = {"bg": "#0e0f12", "line": "#1f2126", "text": "#e9ebf1", "muted": "#a4a9b6", "dim": "#858b9b",
           "accent": "#4c9aff", "accent_hi": "#6eadff", "ok": "#4cd388", "warn": "#f2c94c", "bad": "#f2545b",
           "orange": "#f0883e", "listen": "#ff8c1a"}
PALETTE["frame"] = "#2e3138"                                          # --s-line-strong: the menu's 1px border
PALETTE["hover"] = _mix(PALETTE["accent"], PALETTE["bg"], 0.16)      # the app's blue-tinted hover

ODT_MENU, WM_MEASUREITEM, WM_DRAWITEM, WM_RBUTTONUP, WM_NULL = 1, 0x002C, 0x002B, 0x0205, 0x0000
WM_ENTERIDLE, MSGF_MENU, DWMWA_BORDER_COLOR = 0x0121, 2, 34
ODS_SELECTED, ODS_GRAYED, ODS_DISABLED = 0x0001, 0x0002, 0x0004
MIIM_FTYPE, MIIM_DATA, MFT_OWNERDRAW, MFT_SEPARATOR = 0x100, 0x20, 0x100, 0x800
MIM_BACKGROUND, MIM_APPLYTOSUBMENUS = 0x2, 0x80000000
DT_LEFT, DT_CENTER, DT_VCENTER, DT_SINGLELINE, DT_NOPREFIX, DT_END_ELLIPSIS, DT_RIGHT = 0, 1, 4, 0x20, 0x800, 0x8000, 2
TRANSPARENT, NULL_PEN, CLEARTYPE = 1, 8, 5

user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
H = ctypes.c_void_p
WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, H, wintypes.LPARAM)


class MEASUREITEMSTRUCT(ctypes.Structure):
    _fields_ = [("CtlType", wintypes.UINT), ("CtlID", wintypes.UINT), ("itemID", wintypes.UINT),
                ("itemWidth", wintypes.UINT), ("itemHeight", wintypes.UINT), ("itemData", ctypes.c_size_t)]


class DRAWITEMSTRUCT(ctypes.Structure):
    _fields_ = [("CtlType", wintypes.UINT), ("CtlID", wintypes.UINT), ("itemID", wintypes.UINT),
                ("itemAction", wintypes.UINT), ("itemState", wintypes.UINT), ("hwndItem", H), ("hDC", H),
                ("rcItem", wintypes.RECT), ("itemData", ctypes.c_size_t)]


class MENUINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("fMask", wintypes.DWORD), ("dwStyle", wintypes.DWORD),
                ("cyMax", wintypes.UINT), ("hbrBack", H), ("dwContextHelpID", wintypes.DWORD),
                ("dwMenuData", ctypes.c_size_t)]


for fn, args, res in (
        (gdi32.CreateFontW, [ctypes.c_int] * 5 + [wintypes.DWORD] * 8 + [wintypes.LPCWSTR], H),
        (gdi32.CreateSolidBrush, [wintypes.DWORD], H),
        (gdi32.SelectObject, [H, H], H),
        (gdi32.GetStockObject, [ctypes.c_int], H),
        (gdi32.SetTextColor, [H, wintypes.DWORD], wintypes.DWORD),
        (gdi32.SetBkMode, [H, ctypes.c_int], ctypes.c_int),
        (gdi32.RoundRect, [H] + [ctypes.c_int] * 6, wintypes.BOOL),
        (gdi32.ExcludeClipRect, [H] + [ctypes.c_int] * 4, ctypes.c_int),
        (gdi32.GetTextExtentPoint32W, [H, wintypes.LPCWSTR, ctypes.c_int, ctypes.POINTER(wintypes.SIZE)], wintypes.BOOL),
        (user32.FillRect, [H, ctypes.POINTER(wintypes.RECT), H], ctypes.c_int),
        (user32.DrawTextW, [H, wintypes.LPCWSTR, ctypes.c_int, ctypes.POINTER(wintypes.RECT), wintypes.UINT], ctypes.c_int),
        (user32.GetDC, [H], H),
        (user32.ReleaseDC, [H, H], ctypes.c_int),
        (user32.SetMenuInfo, [H, ctypes.POINTER(MENUINFO)], wintypes.BOOL),
        (user32.PostMessageW, [H, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM], wintypes.BOOL),
        (user32.EnumThreadWindows, [wintypes.DWORD, WNDENUMPROC, wintypes.LPARAM], wintypes.BOOL),
        (user32.GetClassNameW, [H, wintypes.LPWSTR, ctypes.c_int], ctypes.c_int)):
    fn.argtypes, fn.restype = args, res


def icon_font_face() -> str | None:
    """Segoe Fluent Icons (Windows 11) or Segoe MDL2 Assets (Windows 10); None = draw no icons."""
    fonts = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
    for file, face in (("SegoeIcons.ttf", "Segoe Fluent Icons"), ("segmdl2.ttf", "Segoe MDL2 Assets")):
        if os.path.isfile(os.path.join(fonts, file)):
            return face
    return None


def dark_frame() -> None:
    """Windows' dark menu frame for this process (undocumented uxtheme ordinals 135/136, Windows 10 1903+)."""
    try:
        ux = ctypes.WinDLL("uxtheme")
        set_mode = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_int)((135, ux))
        flush = ctypes.WINFUNCTYPE(None)((136, ux))
        set_mode(2)                                    # ForceDark
        flush()
    except Exception as e:
        log.info("tray: no dark menu frame (%r)", e)


def per_monitor_dpi() -> None:
    """Make the tray thread per-monitor DPI aware before pystray makes its windows: crisp text, no bitmap stretch."""
    try:
        user32.SetThreadDpiAwarenessContext.restype = H
        user32.SetThreadDpiAwarenessContext(H(-4))
    except Exception:
        pass


def icon_class(base, look, before_open=lambda: None):
    """A pystray Icon class (Windows backend) whose menu is drawn in Sanad's colours.

    look(text) -> (glyph or "", dot colour name or "", kind) where kind is "" or "status" (smaller, quieter line).
    before_open() runs right before the menu is rebuilt and shown (refresh the live lines there)."""
    from pystray._util import win32 as pw

    class DarkIcon(base):
        def __init__(self, *a, **kw):
            super().__init__(*a, **kw)
            self._od: list[dict] = []
            self._gdi: dict = {}
            self._icons_face = icon_font_face()
            self._message_handlers[WM_MEASUREITEM] = self._on_measure
            self._message_handlers[WM_DRAWITEM] = self._on_draw
            self._message_handlers[WM_ENTERIDLE] = self._on_idle
            self._framed: set = set()

        # ---------------------------------------------------------------- building
        def _update_menu(self):
            self._od = []
            return super()._update_menu()

        def _create_menu(self, descriptors, callbacks):
            hmenu = super()._create_menu(descriptors, callbacks)
            if hmenu:
                info = MENUINFO(cbSize=ctypes.sizeof(MENUINFO), fMask=MIM_BACKGROUND, hbrBack=self._brush("bg"))
                user32.SetMenuInfo(hmenu, ctypes.byref(info))
            return hmenu

        def _create_menu_item(self, descriptor, callbacks):
            mii = super()._create_menu_item(descriptor, callbacks)
            sep = bool(mii.fType & MFT_SEPARATOR)
            text = "" if sep else str(descriptor.text)
            glyph, dot, kind = ("", "", "") if sep else look(text)
            self._od.append({"sep": sep, "text": text, "glyph": glyph, "dot": dot, "kind": kind,
                             "default": False if sep else bool(descriptor.default),
                             "radio": False if sep else bool(descriptor.radio),
                             "checked": False if sep else bool(descriptor.checked),
                             "sub": False if sep else bool(descriptor.submenu)})
            mii.fMask |= MIIM_FTYPE | MIIM_DATA
            mii.fType |= MFT_OWNERDRAW
            mii.dwItemData = len(self._od)              # 1-based: 0 means "not ours"
            return mii

        # ---------------------------------------------------------------- showing
        def _on_notify(self, wparam, lparam):
            if lparam != WM_RBUTTONUP:
                return super()._on_notify(wparam, lparam)
            try:
                before_open()
                self._update_menu()
            except Exception as e:
                log.warning("tray menu: %r", e)
            if not self._menu_handle:
                return
            self._framed.clear()
            pw.SetForegroundWindow(self._hwnd)
            point = wintypes.POINT()
            pw.GetCursorPos(ctypes.byref(point))
            hmenu, callbacks = self._menu_handle
            # owner = the icon's own window: it's the one pystray routes messages for (WM_MEASUREITEM / WM_DRAWITEM)
            index = pw.TrackPopupMenuEx(hmenu, pw.TPM_RIGHTALIGN | pw.TPM_BOTTOMALIGN | pw.TPM_RETURNCMD,
                                        point.x, point.y, self._hwnd, None)
            user32.PostMessageW(self._hwnd, WM_NULL, 0, 0)      # Microsoft's fix for a menu that won't close
            if index > 0:
                try:                                    # a failing menu action must not break the tray's window
                    callbacks[index - 1](self)
                except Exception as e:
                    log.warning("tray menu action: %r", e)

        def _on_idle(self, wparam, lparam):
            """The menu is up: give its window(s) (class #32768, this thread's) the app's border colour."""
            if wparam != MSGF_MENU:
                return 0

            def each(hwnd, _):
                if hwnd not in self._framed:
                    name = ctypes.create_unicode_buffer(16)
                    user32.GetClassNameW(hwnd, name, 16)
                    if name.value == "#32768":
                        colour = wintypes.DWORD(_hex(PALETTE["frame"]))
                        try:
                            ctypes.windll.dwmapi.DwmSetWindowAttribute(H(hwnd), DWMWA_BORDER_COLOR,
                                                                       ctypes.byref(colour), 4)
                        except Exception:
                            pass
                    self._framed.add(hwnd)
                return True
            try:
                user32.EnumThreadWindows(ctypes.windll.kernel32.GetCurrentThreadId(), WNDENUMPROC(each), 0)
            except Exception as e:
                log.debug("tray frame: %r", e)
            return 0

        # ---------------------------------------------------------------- drawing
        def _scale(self) -> float:
            try:
                return max(1.0, user32.GetDpiForWindow(H(self._hwnd)) / 96)
            except Exception:
                return 1.0

        def _brush(self, name: str):
            key = "brush:" + name
            if key not in self._gdi:
                self._gdi[key] = gdi32.CreateSolidBrush(_hex(PALETTE[name]))
            return self._gdi[key]

        def _font(self, px: float, weight: int = 400, face: str = "Segoe UI"):
            key = f"font:{face}:{round(px)}:{weight}"
            if key not in self._gdi:
                self._gdi[key] = gdi32.CreateFontW(-round(px), 0, 0, 0, weight, 0, 0, 0, 1, 0, 0, CLEARTYPE, 0, face)
            return self._gdi[key]

        def _item_font(self, item: dict, s: float):
            if item["kind"] == "status":
                return self._font(12.5 * s, 400)
            return self._font(13.5 * s, 600 if item["default"] else 400)

        def _on_measure(self, wparam, lparam):
            m = MEASUREITEMSTRUCT.from_address(lparam)
            if m.CtlType != ODT_MENU or not 0 < m.itemData <= len(self._od):
                return 0
            item, s = self._od[m.itemData - 1], self._scale()
            if item["sep"]:
                m.itemWidth, m.itemHeight = 0, round(9 * s)
                return 1
            hdc = user32.GetDC(H(self._hwnd))
            old = gdi32.SelectObject(hdc, self._item_font(item, s))
            size = wintypes.SIZE()
            gdi32.GetTextExtentPoint32W(hdc, item["text"], len(item["text"]), ctypes.byref(size))
            gdi32.SelectObject(hdc, old)
            user32.ReleaseDC(H(self._hwnd), hdc)
            m.itemWidth = max(round(190 * s), size.cx + round(40 * s + 34 * s))
            m.itemHeight = round((26 if item["kind"] == "status" else 32) * s)
            return 1

        def _on_draw(self, wparam, lparam):
            d = DRAWITEMSTRUCT.from_address(lparam)
            if d.CtlType != ODT_MENU or not 0 < d.itemData <= len(self._od):
                return 0
            item, s, hdc, rc = self._od[d.itemData - 1], self._scale(), H(d.hDC), d.rcItem
            user32.FillRect(hdc, ctypes.byref(rc), self._brush("bg"))
            if item["sep"]:
                y = (rc.top + rc.bottom) // 2
                line = wintypes.RECT(rc.left + round(12 * s), y, rc.right - round(12 * s), y + max(1, round(s)))
                user32.FillRect(hdc, ctypes.byref(line), self._brush("line"))
                gdi32.ExcludeClipRect(hdc, rc.left, rc.top, rc.right, rc.bottom)
                return 1
            disabled = bool(d.itemState & (ODS_GRAYED | ODS_DISABLED))
            hot = bool(d.itemState & ODS_SELECTED) and not disabled
            if hot:                                      # the hover pill
                old_b = gdi32.SelectObject(hdc, self._brush("hover"))
                old_p = gdi32.SelectObject(hdc, gdi32.GetStockObject(NULL_PEN))
                r = round(8 * s)
                gdi32.RoundRect(hdc, rc.left + round(5 * s), rc.top + round(1 * s), rc.right - round(5 * s) + 1,
                                rc.bottom - round(1 * s) + 1, r, r)
                gdi32.SelectObject(hdc, old_b)
                gdi32.SelectObject(hdc, old_p)
            gdi32.SetBkMode(hdc, TRANSPARENT)
            gutter = wintypes.RECT(rc.left + round(8 * s), rc.top, rc.left + round(38 * s), rc.bottom)
            centre = DT_CENTER | DT_VCENTER | DT_SINGLELINE | DT_NOPREFIX

            def mark(text: str, colour: str, font) -> None:
                old = gdi32.SelectObject(hdc, font)
                gdi32.SetTextColor(hdc, _hex(PALETTE[colour]))
                user32.DrawTextW(hdc, text, -1, ctypes.byref(gutter), centre)
                gdi32.SelectObject(hdc, old)

            if item["radio"]:                            # Talk / Type: a filled blue dot, or an empty ring
                mark("\u25CF" if item["checked"] else "\u25CB", "accent" if item["checked"] else "dim",
                     self._font(11 * s))
            elif item["dot"]:                            # a status line's coloured dot
                mark("\u25CF", item["dot"], self._font(9 * s))
            elif item["glyph"] and self._icons_face:
                mark(item["glyph"], "accent_hi" if hot else "dim", self._font(15 * s, 400, self._icons_face))
            colour = "muted" if disabled else "text"   # greyed status lines; "waiting for you" is clickable
            old = gdi32.SelectObject(hdc, self._item_font(item, s))
            gdi32.SetTextColor(hdc, _hex(PALETTE[colour]))
            text_rc = wintypes.RECT(rc.left + round(42 * s), rc.top, rc.right - round(28 * s), rc.bottom)
            user32.DrawTextW(hdc, item["text"], -1, ctypes.byref(text_rc),
                             DT_LEFT | DT_VCENTER | DT_SINGLELINE | DT_NOPREFIX | DT_END_ELLIPSIS)
            gdi32.SelectObject(hdc, old)
            if item["sub"]:                              # our own arrow (the system one is clipped away below)
                arrow = wintypes.RECT(rc.right - round(30 * s), rc.top, rc.right - round(10 * s), rc.bottom)
                old = gdi32.SelectObject(hdc, self._font(10 * s, 400, self._icons_face) if self._icons_face
                                         else self._font(16 * s))
                gdi32.SetTextColor(hdc, _hex(PALETTE["accent_hi" if hot else "dim"]))
                user32.DrawTextW(hdc, "\uE76C" if self._icons_face else "\u203A", -1, ctypes.byref(arrow), centre)
                gdi32.SelectObject(hdc, old)
            gdi32.ExcludeClipRect(hdc, rc.left, rc.top, rc.right, rc.bottom)
            return 1

    return DarkIcon
