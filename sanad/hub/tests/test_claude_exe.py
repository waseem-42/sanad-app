"""Starting Claude Code (2026-12-10): ~/.local/bin/claude became a claude.cmd wrapper and every Claude start ("ask
Claude", the Claude brain, the kept-open Claude) failed with FileNotFoundError. Nothing here starts a real Claude."""
import shutil
import subprocess

import pytest

from aitools import agent_runner
import config


@pytest.fixture
def windows(monkeypatch, tmp_path):
    monkeypatch.setattr(config.os, "name", "nt")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setattr(config, "HOME", tmp_path / "home")
    return tmp_path


def _which(found: dict):
    return lambda name, *a, **k: found.get(name)


def test_a_real_exe_on_path_wins(windows, monkeypatch):
    monkeypatch.setattr(shutil, "which", _which({"claude.exe": "C:/x/claude.exe", "claude.cmd": "C:/y/claude.cmd"}))
    assert config.claude_exe() == "C:/x/claude.exe"


def test_the_exe_a_cmd_wrapper_points_to_never_the_cmd_itself(windows, monkeypatch):
    exe = windows / "local" / "Microsoft" / "WinGet" / "Packages" / "Anthropic.ClaudeCode_1" / "claude.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"MZ")
    cmd = windows / "claude.cmd"
    cmd.write_text('@echo off\n"%LOCALAPPDATA%\\Microsoft\\WinGet\\Packages\\Anthropic.ClaudeCode_1\\claude.exe" %*\n')
    monkeypatch.setattr(shutil, "which", _which({"claude.cmd": str(cmd)}))
    assert config.claude_exe() == str(exe)


def test_winget_install_without_anything_on_path(windows, monkeypatch):
    exe = windows / "local" / "Microsoft" / "WinGet" / "Packages" / "Anthropic.ClaudeCode_2" / "claude.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"MZ")
    monkeypatch.setattr(shutil, "which", _which({}))
    assert config.claude_exe() == str(exe)


def test_nothing_found_keeps_the_plain_name(windows, monkeypatch):
    monkeypatch.setattr(shutil, "which", _which({}))
    assert config.claude_exe() == "claude"


def test_a_missing_claude_is_an_answer_not_a_dead_task(monkeypatch, tmp_path):
    monkeypatch.setattr(agent_runner, "LOG_DIR", tmp_path)
    monkeypatch.setattr(agent_runner, "claude_exe", lambda: "no-such-claude")

    def run(cmd, **kw):
        assert cmd[0] == "no-such-claude"
        raise FileNotFoundError(2, "The system cannot find the file specified")
    monkeypatch.setattr(subprocess, "run", run)
    out = agent_runner.run("claude", "fix the audio", project=None)
    assert out.startswith("I couldn't start Claude Code") and "installed" in out
