"""Sanad on GitHub (github_sync.py): the guard, upload and Get updates, against a fake git (never the real repo)."""
import pytest

import github_sync


class FakeGit:
    """Answers the git commands github_sync uses, from a small state. Records every call."""

    def __init__(self, ahead=0, behind=0, changes=(), outgoing=(), patch="", changed=(), push_fails=False):
        self.ahead, self.behind, self.changes = ahead, behind, list(changes)
        self.outgoing, self.patch, self.changed, self.push_fails = list(outgoing), patch, list(changed), push_fails
        self.calls = []

    def __call__(self, *args, timeout=60):
        self.calls.append(args)
        a = args
        if a[0] == "fetch":
            return 0, ""
        if a[:2] == ("remote", "get-url"):
            return 0, "https://github.com/waseem-42/sanad-app.git"
        if a[:2] == ("rev-parse", "--abbrev-ref"):
            return 0, "main"
        if a[:2] == ("rev-parse", "HEAD"):
            return 0, "oldhead"
        if a[0] == "rev-list":
            return 0, f"{self.ahead}\t{self.behind}"
        if a[0] == "status":
            return 0, "\n".join(" M " + c for c in self.changes)
        if a[:2] == ("log", "-1"):
            return 0, "abc1234\x1fA change\x1f1764800000"
        if a[:2] == ("log", "--name-only"):
            return 0, "\n".join(self.outgoing)
        if a[:2] == ("log", "-p"):
            return 0, self.patch
        if a[:2] == ("add", "-A"):
            self.staged = list(self.changes)
            return 0, ""
        if a[:3] == ("diff", "--cached", "--name-only"):
            return 0, "\n".join(self.changes)
        if a[:3] == ("diff", "--cached", "--text"):
            return 0, self.patch
        if a[0] == "commit":
            self.ahead += 1
            self.outgoing += self.changes
            self.changes = []
            return 0, ""
        if a[0] == "pull":
            self.behind = 0
            return 0, ""
        if a[:2] == ("diff", "--name-only"):
            return 0, "\n".join(self.changed)
        if a[0] == "push":
            if self.push_fails:
                return 1, "remote: Permission denied"
            self.ahead = 0
            return 0, ""
        return 0, ""

    def did(self, verb):
        return [c for c in self.calls if c[0] == verb]


@pytest.fixture
def git(monkeypatch):
    def use(**state):
        fake = FakeGit(**state)
        monkeypatch.setattr(github_sync, "_git", fake)
        return fake
    monkeypatch.setattr(github_sync, "_local_secrets", lambda: ["my-remote-password-123"])
    return use


def test_the_guard_stops_keys_tokens_and_this_pcs_own_secrets():
    g = github_sync.guard
    assert g(["sanad/hub/server.py", "sanad/web/pocket.js", "sanad/hub/memory.py"], "+print('hi')") == []
    for bad in ("sanad/groq.key", "sanad/router_login.dat", "sanad/android/signing/pocket.p12",
                "root-tools/j6/backup-efs-2026-11-22/efs.img", "sanad/memory.json", "sanad/.env",
                "sanad/brain_backups/20261205-010000-daily.json", "sanad/memory_vectors.json",
                "sanad/memory_learn.json", "sanad-brain-20261205.json"):
        assert g([bad], ""), bad
    assert g([], "+key = 'gsk_" + "a" * 40 + "'")                                   # a Groq key shape
    assert g([], "+-----BEGIN " + "PRIVATE KEY-----")                            # split: the guard reads this file too
    assert not g([], "-key = 'gsk_" + "a" * 40 + "'")                               # removing a line is fine


def test_the_guard_never_repeats_the_secret(monkeypatch):
    monkeypatch.setattr(github_sync, "_local_secrets", lambda: ["my-remote-password-123"])
    problems = github_sync.guard(["sanad/hub/x.py"], "+PASSWORD = 'my-remote-password-123'")
    assert problems and not any("my-remote-password-123" in p for p in problems)


def test_status_says_what_is_waiting(git):
    git(ahead=3, behind=1, changes=["sanad/settings.json"])
    s = github_sync.status()
    assert (s["repo"], s["ahead"], s["behind"], s["changes"]) == ("https://github.com/waseem-42/sanad-app", 3, 1,
                                                                  ["sanad/settings.json"])
    text = github_sync.describe(s)
    assert "3 changes saved on this PC" in text and "1 update on GitHub" in text and "1 edited file" in text
    git()
    assert github_sync.describe(github_sync.status()) == "Sanad and GitHub are in sync."


def test_upload_saves_edits_checks_them_and_pushes(git):
    fake = git(ahead=2, changes=["sanad/web/pocket.js"], patch="+var x = 1;")
    r = github_sync.upload()
    assert r["ok"] and "Uploaded 3 changes" in r["text"] and "1 edited file" in r["text"]
    assert fake.did("commit") and fake.did("push") == [("push", "origin", "main:main")]


def test_upload_refuses_a_secret_and_unstages_it(git):
    fake = git(changes=["sanad/hub/new.py"], patch="+TOKEN = 'ghp_" + "b" * 36 + "'")
    r = github_sync.upload()
    assert not r["ok"] and "Nothing was uploaded" in r["text"] and "ghp_" not in r["text"]
    assert not fake.did("commit") and not fake.did("push") and fake.did("reset")


def test_upload_refuses_a_key_file_already_committed(git):
    fake = git(ahead=1, outgoing=["sanad/remote.key"], patch="+x")
    r = github_sync.upload(save_changes=False)
    assert not r["ok"] and "sanad/remote.key" in r["text"] and not fake.did("push")


def test_upload_takes_githubs_changes_first_and_reports_a_refusal(git):
    fake = git(ahead=1, behind=2, outgoing=["sanad/hub/a.py"], patch="+a", push_fails=True)
    r = github_sync.upload(save_changes=False)
    assert fake.did("pull") and not r["ok"] and "Permission denied" in r["text"]


def test_nothing_to_upload(git):
    fake = git()
    assert github_sync.upload()["text"].startswith("Nothing new to upload") and not fake.did("push")


def test_get_updates_rebuilds_the_phone_app_and_restarts_the_hub(git, monkeypatch):
    built = []
    monkeypatch.setattr(github_sync, "_run", lambda cmd, **k: (built.append(cmd[-1]),
                        (0, "Sanad Pocket 1.3.261205.0900 (versionCode 92400000)"))[1])
    fake = git(behind=2, changed=["sanad/android/Updater.java", "sanad/hub/server.py", "sanad/web/pocket.js"])
    r = github_sync.update()
    assert r["ok"] and r["restart"] and fake.did("pull")
    assert built and built[0].endswith("build.ps1")
    assert "Phone app 1.3.261205.0900 built" in r["text"] and "restarts" in r["text"]


def test_get_updates_with_only_web_changes_needs_nothing_else(git, monkeypatch):
    monkeypatch.setattr(github_sync, "_run", lambda cmd, **k: pytest.fail("no build for a web change"))
    git(behind=1, changed=["sanad/web/pocket.css"])
    r = github_sync.update()
    assert r["ok"] and not r["restart"] and r["text"] == "Got 1 update from GitHub."


def test_already_up_to_date(git):
    fake = git()
    assert github_sync.update()["text"] == "Already up to date with GitHub." and not fake.did("pull")


def test_a_conflict_changes_nothing(git, monkeypatch):
    fake = git(behind=1)
    real = fake.__call__

    def conflicting(*a, **k):
        if a[0] == "pull":
            fake.calls.append(a)
            return 1, "CONFLICT (content): Merge conflict in sanad/hub/server.py"
        return real(*a, **k)
    monkeypatch.setattr(github_sync, "_git", conflicting)
    r = github_sync.update()
    assert not r["ok"] and "sanad/hub/server.py" in r["text"] and ("rebase", "--abort") in fake.calls


# ------------------------------------------------------------------ the tests run before an upload (review step 2.4)
def _tests(monkeypatch, passed, summary="1 failed, 2074 passed (first: tests/test_x.py::test_y)"):
    ran = []
    monkeypatch.setattr(github_sync, "_run_tests", lambda **k: (ran.append(1), (passed, summary))[1])
    return ran


def test_failing_tests_stop_the_upload(git, monkeypatch):
    ran = _tests(monkeypatch, False)
    fake = git(ahead=1, outgoing=["sanad/hub/a.py"], patch="+a")
    r = github_sync.upload(save_changes=False)
    assert ran and not r["ok"] and not fake.did("push")
    assert "the tests fail (1 failed, 2074 passed (first: tests/test_x.py::test_y))" in r["text"]


def test_passing_tests_let_it_go(git, monkeypatch):
    ran = _tests(monkeypatch, True, "2075 passed in 58s")
    fake = git(ahead=1, outgoing=["sanad/web/admin/20-github.js"], patch="+a")
    assert github_sync.upload(save_changes=False)["ok"] and ran and fake.did("push")


def test_docs_alone_skip_the_tests(git, monkeypatch):
    ran = _tests(monkeypatch, False)
    fake = git(ahead=1, outgoing=["docs/TODO.md", "CHANGELOG.txt"], patch="+a")
    assert github_sync.upload(save_changes=False)["ok"] and not ran and fake.did("push")


def test_needs_tests():
    assert github_sync.needs_tests(["sanad/hub/server.py"]) and github_sync.needs_tests(["sanad/hub/uv.lock"])
    assert github_sync.needs_tests(["sanad/phone/setup_j6.sh"])
    assert not github_sync.needs_tests(["docs/FEATURES.md", "sanad/HANDOFF.md", "CHANGELOG.txt"])


def test_summarize_pytest_output():
    out = ("....F\n=================================== FAILURES ===================================\n"
           "FAILED tests/test_deck.py::test_walk - AssertionError\n"
           "========================= 1 failed, 2074 passed in 58.21s =========================\n")
    assert github_sync.summarize_tests(out) == "1 failed, 2074 passed in 58.21s (first: tests/test_deck.py::test_walk)"
    assert github_sync.summarize_tests("2075 passed in 52.45s\n") == "2075 passed in 52.45s"
    assert github_sync.summarize_tests("ERROR tests/test_a.py\n1 error in 0.5s\n").startswith("1 error")
    assert github_sync.summarize_tests("") == "no output"


def test_the_tests_run_with_a_console_python(monkeypatch, tmp_path):
    (tmp_path / "python.exe").write_text("")
    monkeypatch.setattr(github_sync.sys, "executable", str(tmp_path / "Sanad.exe"))
    assert github_sync._python() == str(tmp_path / "python.exe")
