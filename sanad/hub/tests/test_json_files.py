"""Crash-safe JSON files (config.atomic_write_json / read_json, 2026-12-10). A power-off mid-write used to leave a
cut-off settings.json / approval_rules.json; the loader quietly used defaults and the next save erased the real file.
Now writes replace the file in one step, and a damaged file is kept as <name>.bad with a logged error."""
import json
import logging
import os

import pytest

from aitools import approvals
import config
from pc import deck
from jarvis import learn


def test_write_then_read(tmp_path):
    f = tmp_path / "x.json"
    config.atomic_write_json(f, {"a": 1, "ü": "é"}, indent=2, ensure_ascii=False)
    assert config.read_json(f, {}, dict) == {"a": 1, "ü": "é"}
    assert [p.name for p in tmp_path.iterdir()] == ["x.json"]        # no temp file left behind


def test_missing_file_is_quiet(tmp_path, caplog):
    with caplog.at_level(logging.ERROR):
        assert config.read_json(tmp_path / "none.json", [], list) == []
    assert not caplog.records and not list(tmp_path.iterdir())


@pytest.mark.parametrize("raw", [b'{"router": {"addr', b"", b"\x00\x00\x00", b"[1, 2]"])
def test_damaged_file_kept_as_bad(tmp_path, caplog, raw):
    f = tmp_path / "settings.json"
    f.write_bytes(raw)
    with caplog.at_level(logging.ERROR, logger="config"):
        assert config.read_json(f, {"d": 1}, dict) == {"d": 1}
    assert (tmp_path / "settings.json.bad").read_bytes() == raw
    assert f.read_bytes() == raw                                       # the original is left alone too
    assert any("damaged" in r.getMessage() for r in caplog.records)


def test_bom_is_fine(tmp_path):
    f = tmp_path / "x.json"
    f.write_bytes(b"\xef\xbb\xbf" + json.dumps({"a": 1}).encode())   # Notepad's UTF-8 with BOM
    assert config.read_json(f, {}, dict) == {"a": 1}


def test_failed_write_leaves_old_file(tmp_path, monkeypatch):
    f = tmp_path / "x.json"
    config.atomic_write_json(f, {"old": True})

    def crash(*_a):
        raise OSError("power cut")
    monkeypatch.setattr(config.os, "replace", crash)
    with pytest.raises(OSError):
        config.atomic_write_json(f, {"new": True})
    assert config.read_json(f, {}, dict) == {"old": True}
    assert [p.name for p in tmp_path.iterdir()] == ["x.json"]


def test_locked_target_is_retried(tmp_path, monkeypatch):
    f = tmp_path / "x.json"
    real, calls = os.replace, []

    def flaky(a, b):
        calls.append(1)
        if len(calls) < 3:
            raise PermissionError("in use")
        real(a, b)
    monkeypatch.setattr(config.os, "replace", flaky)
    monkeypatch.setattr(config.time, "sleep", lambda _s: None)
    config.atomic_write_json(f, [1])
    assert config.read_json(f, None, list) == [1] and len(calls) == 3


def test_approval_rules_damaged(tmp_path, monkeypatch):
    f = tmp_path / "approval_rules.json"
    monkeypatch.setattr(approvals, "RULES_FILE", f)
    approvals.save_rules([{"kind": "read", "value": "D:/x"}])
    assert [r["value"] for r in approvals.load_rules()] == ["D:/x"]
    f.write_text('[{"kind": "read", "val', encoding="utf-8")
    assert approvals.load_rules() == []
    assert (tmp_path / "approval_rules.json.bad").exists()


def test_toggles_and_learn_damaged(tmp_path, monkeypatch):
    t = tmp_path / "button_states.json"
    t.write_text('{"b1": tr', encoding="utf-8")
    tg = deck.Toggles(t)
    assert tg.get("b1") is False and (tmp_path / "button_states.json.bad").exists()
    tg.set("b2", True)
    assert json.loads(t.read_text(encoding="utf-8")) == {"b2": True}

    lf = tmp_path / "memory_learn.json"
    monkeypatch.setattr(learn, "FILE", lf)
    lf.write_text('{"pending": 5}', encoding="utf-8")                  # valid JSON, wrong shape
    assert learn.pending() == []
