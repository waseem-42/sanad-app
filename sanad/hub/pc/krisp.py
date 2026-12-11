"""Turn Discord's noise suppression (Krisp) off and on, for the soundboard.

Discord has no keybind or local API for it, so we use its own UI through UI Automation (the same way a screen
reader would): during a call the "Voice Connected" panel has a Krisp button right before "Disconnect" (no
accessible name of its own, the name comes from its tooltip). Invoking it opens a popout with a "Noise
Suppression" switch (UIA Toggle pattern, readable state). We flip the switch, then close the popout with an
Escape posted to Discord's window. Nothing is clicked with the mouse and Discord does not need to be in front.
The button exists only in a call, so outside a call there is nothing to change (state() -> None).

Must run on discordmute.EXEC (COM initialised on that thread, UIA object shared with the mute reader).
Discord's accessibility tree is built the first time something asks for it (~1 s), then stays live."""
import logging
import time

from pc import discordmute

log = logging.getLogger("krisp")

_win = None          # Discord's main window handle (cached)
_U = None


def _uia():
    global _U
    discordmute._setup()
    if _U is None:
        from comtypes.gen import UIAutomationClient as U
        _U = U
    return discordmute._uia, _U


def _discord_window():
    """Discord's main Chromium window (visible or hidden in the tray)."""
    global _win
    import win32gui
    import win32process
    import psutil
    if _win and win32gui.IsWindow(_win):
        return _win
    found = []

    def cb(h, _):
        if win32gui.GetClassName(h) != "Chrome_WidgetWin_1" or not win32gui.GetWindowText(h):
            return True
        try:
            _, pid = win32process.GetWindowThreadProcessId(h)
            if psutil.Process(pid).name().lower() == "discord.exe":
                found.append(h)
        except Exception:
            pass
        return True
    win32gui.EnumWindows(cb, None)
    _win = found[0] if found else None
    return _win


def _root():
    h = _discord_window()
    if not h:
        return None
    uia, _ = _uia()
    return uia.ElementFromHandle(h)


def _find(root, name: str, toggle: bool = False):
    uia, U = _uia()
    cond = uia.CreatePropertyCondition(U.UIA_NamePropertyId, name)
    if toggle:
        cond = uia.CreateAndCondition(cond, uia.CreatePropertyCondition(U.UIA_IsTogglePatternAvailablePropertyId, True))
    return root.FindFirst(U.TreeScope_Descendants, cond)


def _button(root):
    """The Krisp button: the sibling right before "Disconnect" in the voice panel (None = not in a call)."""
    uia, U = _uia()
    for _ in range(10):                           # the first use builds Discord's tree (~1 s)
        disc = _find(root, "Disconnect")
        if disc:
            prev = uia.ControlViewWalker.GetPreviousSiblingElement(disc)
            if prev and prev.CurrentControlType == U.UIA_ButtonControlTypeId:
                return prev
            return None
        if _find(root, "User Settings"):
            return None                           # the tree is there, no voice panel = not in a call
        time.sleep(0.15)
    return None


def _switch(root, wait: float = 1.5):
    """The popout's "Noise Suppression" switch, if the popout is open (and on screen)."""
    end = time.monotonic() + wait
    while True:
        sw = _find(root, "Noise Suppression", toggle=True)
        if sw and not sw.CurrentIsOffscreen:     # comtypes: "not found" is a NULL pointer (falsy), not None
            return sw
        if time.monotonic() >= end:
            return None
        time.sleep(0.05)


def _toggle_state(sw) -> bool:
    _, U = _uia()
    return sw.GetCurrentPattern(U.UIA_TogglePatternId).QueryInterface(U.IUIAutomationTogglePattern).CurrentToggleState == 1


def _close_popout(root) -> None:
    import win32api
    import win32con
    h = _discord_window()
    for _ in range(3):
        win32api.PostMessage(h, win32con.WM_KEYDOWN, win32con.VK_ESCAPE, 0x00010001)
        win32api.PostMessage(h, win32con.WM_KEYUP, win32con.VK_ESCAPE, 0xC0010001)
        time.sleep(0.15)
        if not _switch(root, wait=0.15):
            return
    log.warning("Krisp popout did not close after Escape")


def _with_popout(fn):
    root = _root()
    if not root:
        return None
    btn = _button(root)
    if not btn:
        return None                               # not in a call
    _, U = _uia()
    sw = _switch(root, wait=0)
    opened = False
    if not sw:
        btn.GetCurrentPattern(U.UIA_InvokePatternId).QueryInterface(U.IUIAutomationInvokePattern).Invoke()
        opened = True
        sw = _switch(root)
    if not sw:
        log.warning("Krisp popout did not open")
        return None
    try:
        return fn(sw)
    finally:
        if opened:
            _close_popout(root)


def state() -> bool | None:
    """True = Krisp on, False = off, None = not in a call / Discord not found. Opens the popout briefly."""
    return _with_popout(_toggle_state)


def set_on(on: bool) -> bool | None:
    """Set Krisp on/off. Returns the state it had BEFORE (None = not in a call, nothing changed)."""
    def act(sw):
        _, U = _uia()
        before = _toggle_state(sw)
        if before != on:
            sw.GetCurrentPattern(U.UIA_TogglePatternId).QueryInterface(U.IUIAutomationTogglePattern).Toggle()
            end = time.monotonic() + 1.0
            while _toggle_state(sw) != on and time.monotonic() < end:
                time.sleep(0.05)
            if _toggle_state(sw) != on:
                log.warning("Krisp switch did not change (wanted %s)", on)
        return before
    t0 = time.monotonic()
    before = _with_popout(act)
    if before is not None:                        # (None = not in a call: retried quietly every few seconds)
        log.info("Krisp %s (was %s, %.0f ms)", "on" if on else "off", "on" if before else "off",
                 (time.monotonic() - t0) * 1000)
    return before
