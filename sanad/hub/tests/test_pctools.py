"""/admin → PC → System as a tool page (pctools.py, 2026-12-07): grouped apps, End task / priority (protected
processes never touched), "why is it slow", cleanup, big files, phone panel alerts. Nothing here kills, re-prioritises
or deletes anything real: conftest.no_real_pc fakes actions.end_processes / set_priority / delete_paths /
empty_recycle_bin, and the cleanup tests point pctools at a temp folder."""
import os
import time

import pytest

from pc import actions
from pc import pcstats
from pc import pctools
from conftest import ask

GB = 2**30


def fake_groups(monkeypatch, groups):
    out = []
    for g in groups:
        out.append({"count": 1, "pids": [1000 + len(out)], "cpu": 0.0, "memory": 0, "low": False, "protected": False,
                    **g, "key": g["name"].lower()})
    monkeypatch.setattr(pctools, "apps", lambda max_age=2.0: out)
    return out


def fake_dash(monkeypatch, **kw):
    d = {"cpu": 10, "ram": 40, "gpu": 5, "gpu_temp": 50, "cpu_temp": None, "vram_used": 1, "vram_total": 8,
         "disks": [{"path": "C:\\", "used": 100 * GB, "free": 400 * GB, "total": 500 * GB, "percent": 20}], **kw}
    monkeypatch.setattr(pcstats, "dashboard", lambda: d)


# ------------------------------------------------------------ apps, End task, priority
def test_real_apps_are_grouped_and_sanad_protected():
    groups = pctools.apps(0)
    keys = [g["key"] for g in groups]
    assert len(keys) == len(set(keys)), "one row per app"
    me = next(g for g in groups if os.getpid() in g["pids"])
    assert me["protected"], "the hub itself is never ended"


def test_find_app_matches_spoken_names(monkeypatch):
    fake_groups(monkeypatch, [{"name": "chrome", "memory": 2 * GB}, {"name": "Discord", "memory": GB},
                              {"name": "obs64", "memory": GB}])
    assert pctools.find_app("Chrome")["key"] == "chrome"
    assert pctools.find_app("the discord app")["key"] == "discord"
    assert pctools.find_app("chrome.exe")["key"] == "chrome"
    assert pctools.find_app("obs")["key"] == "obs64"
    assert pctools.find_app("photoshop") is None


def test_end_and_lower(monkeypatch):
    fake_groups(monkeypatch, [{"name": "chrome", "count": 3, "pids": [1, 2, 3]},
                              {"name": "explorer", "protected": True}])
    killed, niced = [], []
    monkeypatch.setattr(actions, "end_processes", lambda pids: (killed.extend(pids), (len(pids), 0))[1])
    monkeypatch.setattr(actions, "set_priority", lambda pids, low: (niced.append((pids, low)), len(pids))[1])
    out = pctools.end_app("chrome")
    assert out == "Ended chrome (3 processes)." and killed == [1, 2, 3] and pctools.done(out)
    assert "won't" in pctools.end_app("explorer") and killed == [1, 2, 3]
    assert pctools.done(pctools.lower_app("chrome")) and niced == [([1, 2, 3], True)]
    assert pctools.done(pctools.lower_app("chrome", False)) and niced[-1] == ([1, 2, 3], False)
    assert "leave" in pctools.lower_app("explorer") and len(niced) == 2
    assert pctools.end_app("photoshop") == "photoshop isn't running."


def test_windows_and_sanad_are_protected():
    for name in ("explorer", "csrss", "svchost", "dwm", "python", "sanad", "msmpeng"):
        assert pctools._protected(name, []), name
    assert not pctools._protected("chrome", [])


# ------------------------------------------------------------ why is it slow
def test_why_slow_names_the_culprit(monkeypatch):
    fake_groups(monkeypatch, [{"name": "chrome", "cpu": 55.0, "memory": 6 * GB},
                              {"name": "game", "cpu": 20.0, "memory": 3 * GB}])
    fake_dash(monkeypatch, cpu=93, ram=91, gpu_temp=88,
              disks=[{"path": "C:\\", "used": 495 * GB, "free": 5 * GB, "total": 500 * GB, "percent": 99}])
    r = pctools.diagnose()
    fixes = {f.get("fix") for f in r["findings"]}
    assert "chrome uses 55% of it" in r["text"] and {"lower", "end", "clean"} <= fixes
    assert "GPU is hot (88°C)" in r["text"] and "C:\\ has only 5.0 GB free" in r["text"]


def test_why_slow_when_all_is_fine(monkeypatch):
    fake_groups(monkeypatch, [{"name": "chrome", "cpu": 6.0, "memory": GB}])
    fake_dash(monkeypatch)
    r = pctools.diagnose()
    assert not r["findings"] and r["text"].startswith("Nothing looks wrong") and "chrome" in r["text"]


# ------------------------------------------------------------ cleanup + big files
@pytest.fixture
def junk_dirs(tmp_path, monkeypatch):
    temp, logs, jar = tmp_path / "temp", tmp_path / "logs", tmp_path / ".jarvis"
    for d in (temp, logs, jar / "pytest-tmp"):
        d.mkdir(parents=True)
    old = time.time() - 3 * 86400
    (temp / "old.tmp").write_bytes(b"x" * 1000)
    os.utime(temp / "old.tmp", (old, old))
    (temp / "new.tmp").write_bytes(b"x" * 500)            # younger than a day: may be in use, kept
    (logs / "hub.log").write_text("keep")
    (logs / "hub.log.1").write_bytes(b"x" * 300)
    (logs / "mic_dump.wav").write_bytes(b"x" * 200)
    (jar / "pytest-tmp" / "a").write_bytes(b"x" * 100)
    monkeypatch.setattr(pctools, "_temp_dirs", lambda: [temp])
    monkeypatch.setattr(pctools, "LOG_DIR", logs)
    monkeypatch.setattr(pctools, "JARVIS_CWD", jar)
    monkeypatch.setattr(pctools, "recycle_bin", lambda: (5000, 2))
    monkeypatch.setattr(pctools, "_junk_cache", {"ts": 0.0, "value": None})
    return temp, logs


def test_junk_is_measured_once_for_many_callers(junk_dirs, monkeypatch):
    """2026-12-07: sixty overlapping /junk calls (~20 s each on a real PC) filled the hub's threads."""
    import threading
    calls = []
    real = pctools._measure_junk
    monkeypatch.setattr(pctools, "_measure_junk", lambda: (calls.append(1), time.sleep(0.2), real())[2])
    threads = [threading.Thread(target=pctools.junk) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(calls) == 1
    pctools.clean("sanad")                     # a clean measures again next time
    pctools.junk()
    assert len(calls) == 2


def test_junk_sizes_before_delete(junk_dirs):
    j = pctools.junk()
    by = {i["id"]: i for i in j["items"]}
    assert by["temp"]["bytes"] == 1000 and by["recycle"]["bytes"] == 5000 and by["sanad"]["bytes"] == 600
    assert j["total"] == 6600 and "6.4 KB" not in pctools.junk_text()


def test_clean_deletes_only_junk(junk_dirs, monkeypatch):
    temp, logs = junk_dirs
    deleted, emptied = [], []
    monkeypatch.setattr(actions, "delete_paths", lambda paths: (deleted.extend(paths), (123, 0))[1])
    monkeypatch.setattr(actions, "empty_recycle_bin", lambda: (emptied.append(1), True)[1])
    pctools.clean("all")
    names = {os.path.basename(p) for p in deleted}
    assert names == {"old.tmp", "hub.log.1", "mic_dump.wav", "a"} and emptied, names
    assert "hub.log" not in names and "new.tmp" not in names
    assert pctools.clean("nonsense").startswith("Clean what")


def test_real_delete_paths(tmp_path, monkeypatch):
    monkeypatch.undo()                               # the real delete, on a temp folder only
    d = tmp_path / "junk"
    (d / "sub").mkdir(parents=True)
    (d / "sub" / "f").write_bytes(b"x" * 50)
    (tmp_path / "g").write_bytes(b"x" * 25)
    freed, skipped = actions.delete_paths([str(d), str(tmp_path / "g"), str(tmp_path / "missing")])
    assert freed == 75 and skipped == 1 and not d.exists()


def test_big_files(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "big.bin").write_bytes(b"x" * 5000)
    (tmp_path / "b").mkdir()
    (tmp_path / "b" / "small.bin").write_bytes(b"x" * 10)
    (tmp_path / "top.bin").write_bytes(b"x" * 300)
    r = pctools.big_files(str(tmp_path))
    assert r["ok"] and not r["partial"]
    assert [os.path.basename(f["path"]) for f in r["files"]] == ["big.bin", "top.bin", "small.bin"]
    assert os.path.basename(r["folders"][0]["path"]) == "a" and r["folders"][0]["bytes"] == 5000
    assert not pctools.big_files(str(tmp_path / "nope"))["ok"]


# ------------------------------------------------------------ alerts
def test_alerts_fire_once_and_clear():
    a = pctools.Alerts()
    cfg = dict(pctools.ALERT_DEFAULTS)
    disks = [{"path": "C:\\", "used": 495 * GB, "free": 5 * GB, "total": 500 * GB}]
    out = a.check({"gpu_temp": 88, "ram": 50}, disks, cfg, now=1000)
    assert {x["key"] for x in out} == {"temp_gpu", "disk:C:\\"}
    assert a.check({"gpu_temp": 89, "ram": 50}, None, cfg, now=1020) == [], "said once, not every 20 s"
    assert a.check({"gpu_temp": 60, "ram": 50}, None, cfg, now=1040) == []
    assert [x["key"] for x in a.check({"gpu_temp": 87}, None, cfg, now=1060)] == ["temp_gpu"], "back after it cleared"


def test_ram_alert_waits_minutes():
    a = pctools.Alerts()
    cfg = dict(pctools.ALERT_DEFAULTS)
    assert a.check({"ram": 95}, [], cfg, now=0) == []
    assert a.check({"ram": 95}, [], cfg, now=60) == []
    assert [x["key"] for x in a.check({"ram": 95, "ram_used": 30, "ram_total": 32}, [], cfg, now=121)] == ["ram"]
    assert a.check({"ram": 50}, [], cfg, now=140) == [] and a.ram_since is None


def test_alerts_off():
    assert pctools.Alerts().check({"gpu_temp": 99}, [], {"enabled": False}) == []


# ------------------------------------------------------------ Jarvis
@pytest.mark.parametrize("said", ["Why is my PC so slow?", "why's the computer lagging", "What's slowing down my PC?"])
async def test_why_slow_is_instant(jarvis, said):
    _reply, _tools, _ = await ask(jarvis, said)
    assert jarvis.tools and jarvis.tools[0] == ("pc_health", {"do": "why_slow"}), (said, jarvis.tools)


async def test_jarvis_end_task_asks_first(monkeypatch):
    from jarvis import brain
    from conftest import FakeHub
    fake_groups(monkeypatch, [{"name": "chrome", "pids": [7]}, {"name": "explorer", "protected": True}])
    killed = []
    monkeypatch.setattr(actions, "end_processes", lambda pids: (killed.extend(pids), (1, 0))[1])
    hub = FakeHub()
    b = brain.Brain(hub)
    await b.call_tool("pc_health", {"do": "end", "name": "Chrome"})
    assert hub.calls[-1][0] == "request_pc_fix" and hub.calls[-1][1][:2] == ("end_app", "chrome") and not killed
    out = await b.call_tool("pc_health", {"do": "end", "name": "explorer"})
    assert "won't" in out and [c[0] for c in hub.calls].count("request_pc_fix") == 1
