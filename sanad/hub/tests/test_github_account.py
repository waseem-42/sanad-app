"""Your GitHub account in the Brain (github_account.py): connect, status, errors, disconnect, the Brain's github.md.
GitHub's API is a fake (_get); the token file is a temp file (conftest.no_real_pc); DPAPI is real (Windows)."""
import pytest

from jarvis import github_account as ga
from jarvis import me

GOOD = "github_pat_" + "A1b2C3d4E5" * 5
CLASSIC = "ghp_" + "x" * 36


class FakeGitHub:
    """Answers /user and /user/repos like api.github.com. Records the tokens it saw."""

    def __init__(self, user_code=200, repos_code=200, n_repos=2, headers=None, fail=None):
        self.user_code, self.repos_code, self.n_repos = user_code, repos_code, n_repos
        self.headers, self.fail, self.seen = headers or {}, fail, []

    def __call__(self, path, tok):
        self.seen.append((path, tok))
        if self.fail:
            raise ga.GitHubError(self.fail)
        if path == "/user":
            body = {"login": "octo", "name": "Octo Cat", "html_url": "https://github.com/octo"}
            return self.user_code, dict(self.headers), body if self.user_code == 200 else {"message": "Bad credentials"}
        if path.startswith("/user/repos"):
            repos = [{"full_name": f"octo/repo{i}", "private": i % 2 == 0, "fork": False, "language": "Python",
                      "stargazers_count": i, "pushed_at": "2026-12-0%dT10:00:00Z" % (i + 1),
                      "description": f"Repo number {i}", "html_url": f"https://github.com/octo/repo{i}"}
                     for i in range(self.n_repos)]
            return self.repos_code, dict(self.headers), repos if self.repos_code == 200 else {"message": "no"}
        return 404, {}, None


@pytest.fixture
def me_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(me, "DIR", tmp_path / "me")
    return tmp_path / "me"


def test_not_connected():
    s = ga.status()
    assert s["connected"] is False and s["ok"] is False and s["source"] == ""
    assert "isn't connected" in ga.describe()
    assert ga.where_line() == ""


def test_connect_saves_encrypted_and_writes_repos(monkeypatch, me_dir, caplog):
    fake = FakeGitHub(headers={"github-authentication-token-expiration": "2027-03-01 00:00:00 UTC"})
    monkeypatch.setattr(ga, "_get", fake)
    caplog.set_level("DEBUG")
    r = ga.connect("  " + GOOD + "\n")
    assert r["text"] == "Connected to GitHub as octo."
    assert r["ok"] and r["login"] == "octo" and r["repos"] == 2 and r["expires"] == "2027-03-01"
    assert "token" not in r and GOOD not in str(r)                 # never sent back to the page
    raw = ga.LOGIN_FILE.read_bytes()
    assert GOOD.encode() not in raw                                # encrypted on disk (DPAPI)
    assert ga.token() == GOOD                                      # ...and readable again
    assert GOOD not in caplog.text                                 # never logged
    md = (me_dir / "github.md").read_text(encoding="utf-8")
    assert "**octo/repo1**" in md and "Repo number 0" in md and "private" in md
    assert "octo" in ga.where_line() and "github.md" in ga.where_line()
    assert "connected to GitHub as octo" in ga.describe() and "2 repos" in ga.describe()
    assert any(d["type"] == "github" and d["title"] == "octo/repo0" for d in me._docs())


@pytest.mark.parametrize("bad", ["", "hello", "ghp_short", "sk-" + "a" * 40])
def test_wrong_shape_is_refused_without_a_network_call(monkeypatch, bad):
    fake = FakeGitHub()
    monkeypatch.setattr(ga, "_get", fake)
    with pytest.raises(ValueError, match="doesn't look like a GitHub token"):
        ga.connect(bad)
    assert fake.seen == [] and not ga.LOGIN_FILE.exists()


@pytest.mark.parametrize("code,headers,words", [
    (401, {}, "expired"),
    (403, {"x-ratelimit-remaining": "0", "x-ratelimit-reset": "1893456000"}, "rate limit"),
    (403, {}, "isn't allowed"),
    (502, {}, "having trouble"),
])
def test_github_refusals_are_explained_and_nothing_is_saved(monkeypatch, code, headers, words):
    monkeypatch.setattr(ga, "_get", FakeGitHub(user_code=code, headers=headers))
    with pytest.raises(ga.GitHubError, match=words) as e:
        ga.connect(CLASSIC)
    assert CLASSIC not in str(e.value)
    assert not ga.LOGIN_FILE.exists() and not ga.connected()


def test_network_failure_saves_nothing(monkeypatch):
    monkeypatch.setattr(ga, "_get", FakeGitHub(fail="Can't reach GitHub (no internet, or GitHub is blocked)."))
    with pytest.raises(ga.GitHubError, match="Can't reach GitHub"):
        ga.connect(GOOD)
    assert not ga.LOGIN_FILE.exists()


def test_expired_token_later_shows_not_working(monkeypatch, me_dir):
    fake = FakeGitHub()
    monkeypatch.setattr(ga, "_get", fake)
    ga.connect(GOOD)
    fake.user_code = 401                                           # deleted on github.com / expired
    s = ga.check()
    assert s["ok"] is False and "expired" in s["error"]
    st = ga.status(live=False)
    assert st["connected"] and not st["ok"]
    assert "not working" in ga.describe() and "last check failed" in ga.where_line()
    assert ga.repos_cached() == []


def test_repo_list_failure_keeps_the_account(monkeypatch, me_dir):
    monkeypatch.setattr(ga, "_get", FakeGitHub(repos_code=403))
    r = ga.connect(GOOD)
    assert r["ok"] and r["login"] == "octo" and r["repos"] is None and "isn't allowed" in r["error"]
    assert not (me_dir / "github.md").exists()


def test_disconnect_forgets_token_and_repos(monkeypatch, me_dir):
    monkeypatch.setattr(ga, "_get", FakeGitHub())
    ga.connect(GOOD)
    r = ga.disconnect()
    assert "Disconnected" in r["text"] and r["connected"] is False and r["login"] == ""
    assert not ga.LOGIN_FILE.exists() and not (me_dir / "github.md").exists()
    assert ga.repos_cached() == [] and ga.where_line() == ""
    assert "Disconnected" in ga.disconnect()["text"]               # twice is fine


def test_env_variable_wins_and_cant_be_disconnected_here(monkeypatch, me_dir):
    monkeypatch.setattr(ga, "_get", FakeGitHub())
    monkeypatch.setenv(ga.ENV, CLASSIC)
    s = ga.status()
    assert s["source"] == "env" and s["ok"] and s["login"] == "octo"
    r = ga.disconnect()
    assert ga.ENV in r["text"] and r["connected"] is True


async def request(path, method="GET", **kw):
    import httpx
    import server
    transport = httpx.ASGITransport(app=server.app, client=("127.0.0.1", 12345))
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost:8765") as c:
        return await c.request(method, path, **kw)


async def test_admin_routes(monkeypatch, me_dir):
    monkeypatch.setattr(ga, "_get", FakeGitHub())
    assert (await request("/api/admin/github-account")).json()["connected"] is False
    bad = await request("/api/admin/github-account", "POST", json={"token": "nope"})
    assert bad.status_code == 400 and "doesn't look like" in bad.json()["text"]
    ok = await request("/api/admin/github-account", "POST", json={"token": GOOD})
    assert ok.status_code == 200 and ok.json()["login"] == "octo"
    assert GOOD not in ok.text and GOOD not in (await request("/api/admin/github-account")).text
    checked = await request("/api/admin/github-account", "POST", json={"check": True})
    assert checked.json()["ok"] and checked.json()["repos"] == 2
    off = await request("/api/admin/github-account", "DELETE")
    assert off.status_code == 200 and off.json()["connected"] is False


async def test_jarvis_github_account_tool(monkeypatch, me_dir):
    from jarvis import brain
    import server
    monkeypatch.setattr(ga, "_get", FakeGitHub())
    b = brain.Brain(server.ui)
    assert "isn't connected" in await b.call_tool("github", {"do": "account"})
    ga.connect(GOOD)
    assert "as octo" in await b.call_tool("github", {"do": "account"})
    assert "Disconnected" in await b.call_tool("github", {"do": "disconnect"})
    assert not ga.connected()
