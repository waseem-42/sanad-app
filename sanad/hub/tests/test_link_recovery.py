"""The phone link heals itself (2026-12-06): USB unplug -> replug re-creates `adb reverse`, a hub restart finds the
rule again and reopens the panel, the Wi-Fi fallback takes over and backs off, timeouts never end the loop, the status
says why in words, and phone-facing endpoints answer bad input with a 4xx. adb is a fake here: nothing talks to a real
phone, a real adb server or the network."""
import asyncio
import json
import os
import subprocess
import sys
import time
import types

import pytest

from phone import adb_link
from phone import device
from phone import kiosk

DESK = "J6SERIAL"
IP = "192.168.1.8"
TARGET = f"{IP}:{adb_link.WIFI_PORT}"
RULE = adb_link.RULE


class FakeAdb:
    """A small adb: devices with states, reverse rules per transport, `adb connect` over a Wi-Fi that can be up or
    down, and calls that can be made to time out."""

    def __init__(self):
        self.devices: dict[str, str] = {}
        self.rules: dict[str, set] = {}
        self.calls: list[tuple] = []
        self.wifi_up = True             # the phone answers on IP:5555
        self.wifi_on_phone = True       # `ip addr show wlan0` has an address
        self.tcp_port = "5555"          # getprop service/persist.adb.tcp.port
        self.slow: set[str] = set()     # first args that time out ("devices", "connect", "wait-for-device", ...)
        self.cable = "USB"              # /sys/class/sec/switch/attached_dev ("UNKNOWN" = misread cable)
        self.wifi_serial = DESK         # getprop ro.serialno of whatever answers on IP:5555

    # what happens to the phone / PC
    def plug(self, state="device"):
        self.devices[DESK] = state

    def unplug(self):
        self.devices.pop(DESK, None)
        self.rules.pop(DESK, None)      # reverse rules die with the transport

    def adb_server_restart(self):
        self.rules.clear()
        for s in [s for s in self.devices if ":" in s]:
            del self.devices[s]         # the new server forgets network transports

    def made_reverse(self) -> int:
        rest = [c[2:] if c[:1] == ("-s",) else c for c in self.calls]
        return sum(1 for c in rest if c[:1] == ("reverse",) and c[1:2] != ("--list",))

    def __call__(self, *args, timeout=10):
        self.calls.append(args)
        serial, rest = os.environ.get("ANDROID_SERIAL", ""), list(args)
        if rest[:1] == ["-s"]:
            serial, rest = rest[1], rest[2:]
        if rest and rest[0] in self.slow:
            raise subprocess.TimeoutExpired(["adb.exe", *args], timeout)
        out, err, code = "", "", 0
        cmd = rest[0] if rest else ""
        if cmd == "devices":
            out = "List of devices attached\n" + "".join(f"{s}\t{st}\n" for s, st in self.devices.items())
        elif cmd == "get-state":
            out = (self.devices.get(serial) or "unknown") + "\n"
        elif cmd == "connect":
            if self.wifi_up:
                self.devices[rest[1]] = "device"
                out = f"connected to {rest[1]}\n"
            else:
                out = f"cannot connect to {rest[1]}: timed out\n"
        elif cmd == "disconnect":
            self.devices.pop(rest[1], None)
            self.rules.pop(rest[1], None)
        elif cmd == "tcpip":
            self.rules.pop(serial, None)   # adbd restarts
            out = f"restarting in TCP mode port: {rest[1]}\n"
        elif cmd == "reverse":
            if self.devices.get(serial) != "device":
                return subprocess.CompletedProcess(args, 1, "", "adb: error: device not found\n")
            if rest[1:] == ["--list"]:
                out = "".join(f"UsbFfs {r} {r}\n" for r in sorted(self.rules.get(serial, ())))
            else:
                self.rules.setdefault(serial, set()).add(rest[1])
        elif cmd == "shell":
            line = rest[1]
            if "ip -f inet addr show wlan0" in line:
                out = f"    inet {IP}/24 brd 192.168.1.255 scope global wlan0\n" if self.wifi_on_phone else ""
            elif "getprop service.adb.tcp.port" in line:
                out = f"{self.tcp_port}\n{self.tcp_port}\n"
            elif "getprop ro.serialno" in line:
                out = f"{self.wifi_serial if ':' in serial else serial}\n"
                if "attached_dev" in line:
                    out += f"{self.cable}\n"
        return subprocess.CompletedProcess(args, code, out, err)


@pytest.fixture
def link(tmp_path, monkeypatch):
    prof = tmp_path / "phone_profile.json"
    prof.write_text(json.dumps({"desk": DESK}), encoding="utf-8")
    monkeypatch.setattr(adb_link, "PHONE_PROFILE_FILE", prof)
    monkeypatch.setattr(device, "PROFILE_FILE", prof)
    monkeypatch.setattr(adb_link, "WIFI_FILE", tmp_path / "phone_wifi.json")
    for name, value in {"_desk_cache": (None, 0.0), "_others": {}, "_armed": set(), "_wifi_checked_at": {},
                        "_wifi_ip": None, "_wifi_serial": None, "_last_connect": None,
                        "_connect_gap": adb_link.CONNECT_GAP[0], "_panel_problem": "",
                        "_revived": None, "_using": None, "_last_fail": ("", 0.0), "on_status": None,
                        "_status": dict(adb_link._status, code="starting", detail="")}.items():
        monkeypatch.setattr(adb_link, name, value)
    monkeypatch.setattr(adb_link, "_wake", lambda ip: None)           # no raw socket to the phone
    monkeypatch.setenv("ANDROID_SERIAL", "x")
    fake = FakeAdb()
    monkeypatch.setattr(adb_link, "adb", fake)
    monkeypatch.setattr(kiosk, "adb", fake)
    monkeypatch.setattr(device, "adb", fake)
    return fake


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


# ---------------------------------------------------------------- USB unplug / replug
def test_unplug_then_replug_recreates_the_reverse(link):
    link.wifi_on_phone = False                                       # no Wi-Fi fallback in this one
    link.plug()
    assert adb_link.ensure_reverse() is True
    assert RULE in link.rules[DESK] and adb_link.status()["code"] == "usb"
    link.unplug()
    assert adb_link.ensure_reverse() is False
    st = adb_link.status()
    assert st["code"] == "no_phone" and not st["ok"] and "USB cable" in st["text"]
    assert os.environ["ANDROID_SERIAL"] == DESK                     # never unset: a stray adb can't hit another phone
    before = link.made_reverse()
    link.plug()
    assert adb_link.ensure_reverse() is True
    assert link.made_reverse() == before + 1 and RULE in link.rules[DESK]


def test_rule_is_matched_exactly(link):
    link.plug()
    link.rules[DESK] = {RULE + "0"}                                  # tcp:87650 is not our rule
    assert adb_link.ensure_reverse() is True
    assert RULE in link.rules[DESK]


def test_unauthorized_and_offline_say_why(link):
    link.plug("unauthorized")
    assert adb_link.ensure_reverse() is False
    assert adb_link.status()["code"] == "unauthorized" and "tap Allow" in adb_link.status()["text"]
    link.plug("offline")
    assert adb_link.ensure_reverse() is False
    assert adb_link.status()["code"] == "offline"


def test_adb_server_restart_loses_rules_and_they_come_back(link):
    link.plug()
    assert adb_link.ensure_reverse()
    link.adb_server_restart()
    assert adb_link.ensure_reverse() is True and RULE in link.rules[DESK]


def test_tcpip_on_first_link_then_reverse(link):
    link.plug()
    link.tcp_port = ""                                               # unrooted phone: adbd isn't on Wi-Fi yet
    assert adb_link.ensure_reverse() is True
    assert ("-s", DESK, "tcpip", "5555") in link.calls
    assert json.loads(adb_link.WIFI_FILE.read_text(encoding="utf-8")) == {"ip": IP, "serial": DESK}
    assert RULE in link.rules[DESK]                                  # made after adbd restarted


def test_wait_for_device_timeout_is_not_a_link_failure(link):
    link.plug()
    link.tcp_port = ""
    link.slow.add("wait-for-device")
    assert adb_link.ensure_reverse() is True


# ---------------------------------------------------------------- Wi-Fi fallback
def test_wifi_takes_over_and_usb_takes_back(link):
    link.plug()
    assert adb_link.ensure_reverse()                                 # arms Wi-Fi: IP saved
    link.unplug()
    assert adb_link.ensure_reverse() is True
    assert os.environ["ANDROID_SERIAL"] == TARGET and RULE in link.rules[TARGET]
    assert adb_link.status()["code"] == "wifi"
    def revives():
        return [c for c in link.calls if c[:3] == ("-s", TARGET, "shell") and "svc usb" in c[3]]
    assert len(revives()) == 1                                       # asked the phone to restart its USB, once
    assert adb_link.ensure_reverse() and len(revives()) == 1
    link.plug()
    assert adb_link.ensure_reverse() is True
    assert os.environ["ANDROID_SERIAL"] == DESK and TARGET not in link.devices
    assert adb_link.status()["code"] == "usb"


def test_wifi_connect_backs_off_while_unreachable(link, monkeypatch):
    clock = Clock()
    monkeypatch.setattr(adb_link, "time", types.SimpleNamespace(monotonic=clock, time=time.time))
    adb_link._save_wifi(IP, DESK)
    link.wifi_up = False
    tries = []
    for _ in range(40):                                              # 40 checks, 10 s apart = 400 s
        n = sum(1 for c in link.calls if c[:1] == ("connect",))
        assert adb_link.ensure_reverse() is False
        if sum(1 for c in link.calls if c[:1] == ("connect",)) > n:
            tries.append(clock.t)
        clock.t += 10
    gaps = [b - a for a, b in zip(tries, tries[1:])]
    assert gaps == sorted(gaps) and gaps[-1] <= adb_link.CONNECT_GAP[1] + 10
    assert len(tries) < 10                                           # was a connect every 20-30 s forever
    assert adb_link.status()["code"] == "wifi_failed"
    link.wifi_up = True
    while adb_link.ensure_reverse() is False:                        # Wi-Fi back: found within the longest gap
        clock.t += 10
        assert clock.t < 1000 + 400 + adb_link.CONNECT_GAP[1] + 20
    assert adb_link.status()["code"] == "wifi" and adb_link._connect_gap == adb_link.CONNECT_GAP[0]


def test_wifi_connect_timeout_is_handled(link):
    adb_link._save_wifi(IP, DESK)
    link.slow.add("connect")
    assert adb_link.ensure_reverse() is False                        # no exception, no "adb check failed" crash
    assert adb_link.status()["code"] == "wifi_failed"


def test_another_phone_on_wireless_debugging_is_left_connected(link):
    link.plug()
    adb_link._save_wifi(IP, DESK)
    link.devices["192.168.1.20:41235"] = "device"                    # the user's S22, wireless debugging
    link.devices["adb-R5CT-abc._adb-tls-connect._tcp"] = "device"
    link.devices[TARGET] = "device"                                  # our own Wi-Fi transport, left from before
    assert adb_link.ensure_reverse() is True
    disconnected = [c[1] for c in link.calls if c[:1] == ("disconnect",)]
    assert disconnected == [TARGET]
    assert adb_link.others() == []                                   # mDNS names aren't USB phones


def test_a_second_usb_phone_is_ignored(link):
    link.devices["S22"] = "device"
    assert adb_link.ensure_reverse() is False
    assert adb_link.status()["code"] == "other_phone"
    assert not any("S22" in a for c in link.calls for a in c) and "S22" not in link.rules


# ---------------------------------------------------------------- timeouts and adb itself
def test_adb_timeout_is_a_status_not_a_crash(link):
    link.slow.add("devices")
    assert adb_link.ensure_reverse() is False
    st = adb_link.status()
    assert st["code"] == "error" and "timed out" in st["text"] and "adb.exe" not in st["text"]


def test_adb_missing(link, monkeypatch, tmp_path):
    monkeypatch.setattr(adb_link, "ADB", tmp_path / "nope" / "adb.exe")
    monkeypatch.setattr(adb_link, "_server_up", lambda: False)
    monkeypatch.setattr(adb_link, "adb", _real_adb)
    assert adb_link.ensure_reverse() is False
    assert adb_link.status()["code"] == "no_adb" and "Setup" in adb_link.status()["text"]


def _real_adb(*args, timeout=10):
    """adb_link.adb as written (the fixture swapped it for the fake): only its ensure_server step runs here."""
    adb_link.ensure_server()
    raise AssertionError("adb.exe must not run in tests")


def test_server_start_failure_cools_down(monkeypatch, tmp_path):
    exe = tmp_path / "adb.exe"
    exe.write_bytes(b"")
    runs = []
    monkeypatch.setattr(adb_link, "ADB", exe)
    monkeypatch.setattr(adb_link, "_server_up", lambda: False)
    monkeypatch.setattr(adb_link, "_server_failed", (0.0, 0))
    fake_run = lambda cmd, **k: runs.append(cmd[1:]) or subprocess.CompletedProcess(cmd, 1, None, None)  # noqa: E731
    monkeypatch.setattr(adb_link, "subprocess", types.SimpleNamespace(
        run=fake_run, DEVNULL=subprocess.DEVNULL, TimeoutExpired=subprocess.TimeoutExpired,
        CREATE_NEW_PROCESS_GROUP=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)))
    with pytest.raises(adb_link.AdbDown):
        adb_link.ensure_server()
    assert runs == [["start-server"], ["kill-server"], ["start-server"]]
    with pytest.raises(adb_link.AdbDown):                            # within 30 s: at once, no new tries
        adb_link.ensure_server()
    assert len(runs) == 3


# ---------------------------------------------------------------- the keep-alive loop (hub start / restart)
def run_loop(link, monkeypatch, steps, on_change=None):
    """keep_alive for len(steps) checks; steps[i](fake) runs before check i. Returns (link changes, told)."""
    changes, told, i = [], [], [0]

    async def change(ok):
        changes.append(ok)
        if on_change:
            await on_change(ok)

    async def tell(st):
        told.append(st)

    async def no_wait(_s):
        i[0] += 1
        if i[0] >= len(steps):
            raise asyncio.CancelledError
        steps[i[0]](link)

    monkeypatch.setattr(adb_link.asyncio, "sleep", no_wait)
    steps[0](link)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(adb_link.keep_alive(change, tell))
    return changes, told


def test_hub_restart_finds_the_rule_and_reopens_the_panel(link, monkeypatch):
    link.plug()
    link.rules[DESK] = {RULE}                                       # the adb server kept it while the hub restarted
    changes, told = run_loop(link, monkeypatch, [lambda f: None])
    assert changes == [True]                                         # on_change(True) = the hub reopens the panel
    assert link.made_reverse() == 0 and told == []                   # a normal start isn't news


def test_loop_unplug_replug_and_wifi(link, monkeypatch):
    def unplug(f):
        f.unplug()
    steps = [lambda f: f.plug(), unplug, lambda f: None, lambda f: f.plug(),
             lambda f: None]
    link.wifi_on_phone = False                                       # no Wi-Fi fallback in this one
    changes, told = run_loop(link, monkeypatch, steps)
    assert changes == [True, False, True]
    texts = [t["text"] for t in told]
    assert texts == [adb_link.TEXTS["no_phone"], adb_link.TEXTS["usb"]]   # down told once it held 2 checks
    assert RULE in link.rules[DESK]


def test_loop_tells_the_panel_about_wifi(link, monkeypatch):
    steps = [lambda f: f.plug(), lambda f: f.unplug(), lambda f: None, lambda f: f.plug()]
    changes, told = run_loop(link, monkeypatch, steps)
    # the link stayed up all along; each transport switch makes a new reverse rule, so the hub reopens the panel
    # (a page that reloaded while the link moved shows Chrome's error page, which never retries by itself)
    assert changes == [True, True, True]
    assert [(t["code"], bool(t.get("toast"))) for t in told] == [("wifi", True), ("usb", True)]
    assert told[-1]["text"] == adb_link.TEXTS["back_usb"]


def test_loop_survives_a_failing_handler_and_timeouts(link, monkeypatch):
    async def boom(ok):
        raise RuntimeError("handler broke")

    def slow(f):
        f.slow.add("devices")

    def fast(f):
        f.slow.discard("devices")
    steps = [lambda f: f.plug(), slow, slow, fast, lambda f: None]
    changes, told = run_loop(link, monkeypatch, steps, on_change=boom)
    # still checking after the handler raised, and a failed change is handed over again until it goes through
    assert changes == [True, False, False, True, True]


# ---------------------------------------------------------------- kiosk: opening the panel
def test_kiosk_skips_a_missing_phone_fast(link, monkeypatch):
    monkeypatch.setattr(kiosk, "paused", False)
    monkeypatch.setattr(kiosk, "time", types.SimpleNamespace(
        time=time.time, sleep=lambda s: (_ for _ in ()).throw(AssertionError("slept"))))
    assert kiosk.setup_and_open() is False
    assert [c for c in link.calls if c[:1] == ("shell",)] == []      # no 15 s of taps on nothing


def test_kiosk_one_opening_at_a_time(link, monkeypatch):
    monkeypatch.setattr(kiosk, "paused", False)
    link.plug()
    assert kiosk._open_lock.acquire(blocking=False)
    try:
        assert kiosk.setup_and_open() is False
    finally:
        kiosk._open_lock.release()
    assert link.calls == []


def test_kiosk_unplugged_half_way(link, monkeypatch):
    monkeypatch.setattr(kiosk, "paused", False)
    monkeypatch.setattr(kiosk, "time", types.SimpleNamespace(time=time.time, sleep=lambda s: None))
    link.plug()
    os.environ["ANDROID_SERIAL"] = DESK
    link.slow.add("shell")
    assert kiosk.setup_and_open() is False                           # no exception out of the thread
    assert kiosk._open_lock.acquire(blocking=False)                  # and the lock was released
    kiosk._open_lock.release()


def test_kiosk_sleep_and_wake_never_raise(link, monkeypatch):
    monkeypatch.setattr(kiosk, "asleep", False)
    monkeypatch.setattr(kiosk, "time", types.SimpleNamespace(time=time.time, sleep=lambda s: None))
    link.slow.add("shell")
    kiosk.sleep_phone()
    assert kiosk.asleep is True
    kiosk.wake_phone()
    assert kiosk.asleep is False


# ---------------------------------------------------------------- device: probe / prepare with a phone that drops
def test_probe_survives_the_phone_dropping(link):
    link.slow.add("shell")
    assert device.probe() is None


def test_prepare_failure_is_retried_on_the_next_link(link):
    os.environ["ANDROID_SERIAL"] = DESK
    link.slow.add("shell")
    p = {"serial": DESK, "name": "Galaxy J6"}
    assert device.remember(dict(p)) is True                          # first phone
    done = device.prepare(p)
    assert p["prepared"] is False and "tries again" in done[-1]
    device.remember(p)
    assert device.remember({"serial": DESK, "name": "Galaxy J6"}) is True   # next link: prepare runs again
    link.slow.discard("shell")
    p2 = {"serial": DESK, "name": "Galaxy J6"}
    device.prepare(p2)
    device.remember(p2)
    assert device.remember({"serial": DESK, "name": "Galaxy J6"}) is False


# ---------------------------------------------------------------- phone-facing endpoints: bad input = 4xx
class Req:
    def __init__(self, body: bytes):
        self._body = body

    async def body(self):
        return self._body

    async def is_disconnected(self):
        return False


class StubUI:
    def __init__(self):
        self.events, self.toasts, self.allowed_files = [], [], {"C:/a.txt"}

    async def event(self, kind, text):
        self.events.append((kind, text))

    async def toast(self, text):
        self.toasts.append(text)

    async def heard(self, text, quiet=False):
        pass


@pytest.fixture
def rp(monkeypatch, tmp_path):
    stub = sys.modules.get("server")
    if stub is None or not getattr(stub, "IS_TEST_STUB", False):
        stub = types.ModuleType("server")
        stub.IS_TEST_STUB = True
        monkeypatch.setitem(sys.modules, "server", stub)
    from routes import routes_phone
    monkeypatch.setattr(routes_phone, "S", stub)
    monkeypatch.setattr(stub, "ui", StubUI(), raising=False)
    monkeypatch.setattr(stub, "settings", {"approvals": {"enabled": True, "rules": False}}, raising=False)
    f = tmp_path / "buttons.json"
    f.write_text("[]", encoding="utf-8")
    monkeypatch.setattr(routes_phone, "BUTTONS_FILE", f)
    return routes_phone


def status_of(r):
    return getattr(r, "status_code", 200)


@pytest.mark.parametrize("body", [b"{not json", b"[1, 2]", b'{"text": 5}', b'{"text": "  "}', b"{}"])
def test_ask_bad_body(rp, body):
    r = asyncio.run(rp.ask_text(Req(body)))
    assert status_of(r) == 400 and json.loads(r.body)["text"]


@pytest.mark.parametrize("body", [b"nope", b'{"path": ["x"]}', b"{}", b'"C:/a.txt"'])
def test_open_file_bad_body(rp, body):
    assert status_of(asyncio.run(rp.open_file(Req(body)))) == 400


def test_open_file_not_allowed_is_403(rp):
    assert status_of(asyncio.run(rp.open_file(Req(b'{"path": "C:/secret.txt"}')))) == 403


@pytest.mark.parametrize("body", [b"nope", b"{}", b'{"answers": "yes"}', b'{"answers": {}}'])
def test_answer_bad_body(rp, body):
    assert status_of(asyncio.run(rp.approval_answer("1", Req(body)))) == 400


@pytest.mark.parametrize("call", [
    lambda rp: rp.approval_decide("1", "maybe"), lambda rp: rp.media_cmd("louder"),
    lambda rp: rp.voice_toggle("perhaps"), lambda rp: rp.dictation_toggle("x"), lambda rp: rp.pcaudio_toggle("x")])
def test_unknown_words_in_the_path(rp, call):
    assert status_of(asyncio.run(call(rp))) == 400


@pytest.mark.parametrize("body", [b"[]", b'"text"', b"{bad", b'{"tool_input": "x", "cwd": 5}'])
def test_permission_hook_odd_bodies_mean_no_decision(rp, monkeypatch, body):
    from aitools import aialerts
    monkeypatch.setattr(aialerts, "phone_listening", lambda: False)
    rp.S.ui.clients = set()
    monkeypatch.setattr(rp.S, "night", types.SimpleNamespace(active=False), raising=False)
    assert status_of(asyncio.run(rp.hook_permission(Req(body), "default"))) == 204


@pytest.mark.parametrize("content", ["{broken", '{"a": 1}'])
def test_broken_buttons_file_is_503_with_words(rp, content):
    rp.BUTTONS_FILE.write_text(content, encoding="utf-8")
    for r in (asyncio.run(rp.get_buttons()), asyncio.run(rp.press_button("x"))):
        assert status_of(r) == 503 and "buttons file" in json.loads(r.body)["text"]


def test_unknown_button_is_404(rp):
    assert status_of(asyncio.run(rp.press_button("nope"))) == 404


def test_link_status_goes_to_the_feed_and_the_panel(rp):
    asyncio.run(rp.link_status({"text": "USB cable not seen", "toast": True}))
    asyncio.run(rp.link_status({"text": "Phone not connected"}))
    assert rp.S.ui.events == [("phone", "USB cable not seen"), ("phone", "Phone not connected")]
    assert rp.S.ui.toasts == ["USB cable not seen"]
