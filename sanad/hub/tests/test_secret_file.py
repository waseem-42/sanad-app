"""Key files encrypted for this Windows user (secret_file.py, review step 2.7): groq.key / gemini.key hold a DPAPI blob,
a plain-text file (pasted by hand, or saved before) still works and is encrypted on first read."""
import logging

from jarvis import gemini_live
import github_sync
from jarvis import groq
import secret_file
import setup_guide

GROQ = "gsk_" + "A1b2" * 10
GEMINI = "AIza" + "x" * 35


def test_write_then_read_is_encrypted(tmp_path):
    f = tmp_path / "groq.key"
    secret_file.write(f, GROQ + "\n", "test")
    assert secret_file.is_encrypted(f) and GROQ.encode() not in f.read_bytes()
    assert secret_file.read(f) == GROQ
    assert not (tmp_path / "groq.key.tmp").exists()


def test_a_plain_key_still_works_and_gets_encrypted(tmp_path, caplog):
    f = tmp_path / "groq.key"
    f.write_text("﻿" + GROQ + "\r\n", encoding="utf-8")        # Notepad's BOM + CRLF
    with caplog.at_level(logging.INFO):
        assert secret_file.read_protecting(f, "test") == GROQ
    assert secret_file.is_encrypted(f) and secret_file.read(f) == GROQ
    assert GROQ not in caplog.text                                   # never logged


def test_missing_or_damaged(tmp_path, caplog):
    assert secret_file.read(tmp_path / "none.key") == ""
    bad = tmp_path / "bad.key"
    bad.write_bytes(secret_file.DPAPI_MAGIC + b"garbage")
    with caplog.at_level(logging.WARNING):
        assert secret_file.read(bad) == ""
    assert "bad.key can't be opened" in caplog.text


def test_groq_reads_and_protects_its_key(tmp_path, monkeypatch):
    f = tmp_path / "groq.key"
    f.write_text(GROQ + "\n", encoding="utf-8")
    monkeypatch.setattr(groq, "KEY_FILE", f)
    assert groq.ready() and groq.key() == GROQ and secret_file.is_encrypted(f)
    assert groq.headers() == {"Authorization": "Bearer " + GROQ}


def test_saving_keys_from_setup_encrypts_them(tmp_path, monkeypatch):
    g, m = tmp_path / "groq.key", tmp_path / "gemini.key"
    monkeypatch.setattr(setup_guide, "GROQ_KEY_FILE", g)
    monkeypatch.setattr(gemini_live, "KEY_FILE", m)
    setup_guide.save_groq_key(GROQ)
    gemini_live.save_key(GEMINI)
    assert secret_file.is_encrypted(g) and secret_file.is_encrypted(m)
    assert gemini_live.key() == GEMINI and gemini_live.ready()


def test_the_github_guard_still_knows_an_encrypted_key(tmp_path, monkeypatch):
    secret_file.write(tmp_path / "groq.key", GROQ, "test")
    monkeypatch.setattr(github_sync, "APP_DIR", tmp_path)
    assert GROQ in github_sync._local_secrets()
    assert github_sync.guard(["sanad/hub/x.py"], "+KEY = '" + GROQ + "'")
