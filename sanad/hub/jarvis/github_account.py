"""Your GitHub account in the Brain (2026-12-09, user: "add a feature to the brain that lets me connect my GitHub
account"). Not github_sync.py: that one pushes / pulls Sanad's own repo with git's credentials; this one tells the
Brain (and Jarvis) who you are on GitHub and which repos you have.

How it signs in: a personal access token (PAT) pasted in /admin → Brain → GitHub (or the SANAD_GITHUB_TOKEN
environment variable). Not OAuth: the hub has no single public address for a callback (localhost, the LAN IP and
Tailscale all reach it) and the web flow would need a client secret kept on this PC; a read-only, expiring
fine-grained token is the narrowest permission and needs no app registration.

The token is checked against api.github.com/user before it's saved, then kept encrypted with Windows DPAPI (this
Windows user only, like router.py's saved login) in config.GITHUB_LOGIN_FILE. It's never logged, never sent to a
page and never put in an error message. The only network calls go to api.github.com.

/admin: GET/POST/DELETE /api/admin/github/account (routes_admin). Jarvis: the github tool's do=account / disconnect.
The Brain: me.where_lines() shows the account, sanad/data/me/github.md lists the repos (refresh() on connect and on
"Scan again"). Tests replace _get (conftest.no_real_pc, eval_jarvis.sandbox) and LOGIN_FILE.
"""
import json
import logging
import os
import re
import threading
import time

import config

log = logging.getLogger("github")

LOGIN_FILE = config.GITHUB_LOGIN_FILE
ENV = "SANAD_GITHUB_TOKEN"
API = "https://api.github.com"
TIMEOUT = 12
CHECK_EVERY = 10 * 60          # a status older than this is checked again when /admin asks
MAX_REPOS = 300
# classic ghp_, OAuth gho_ / ghu_, fine-grained github_pat_ (shapes only; GitHub decides if it's real)
TOKEN_RE = re.compile(r"gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}")
NEW_TOKEN = ("Make a new one at github.com → Settings → Developer settings → Personal access tokens → Fine-grained "
             "tokens (read-only access is enough).")

_lock = threading.Lock()
_state: dict = {"ok": False, "login": "", "name": "", "url": "", "error": "", "checked": 0.0, "expires": "",
                "repos": None}


class GitHubError(Exception):
    """A failure to show the user as is (never contains the token)."""


# ------------------------------------------------------------------ the token
def _load_saved() -> str:
    try:
        blob = LOGIN_FILE.read_bytes()
    except OSError:
        return ""
    try:
        import win32crypt
        _, data = win32crypt.CryptUnprotectData(blob, None, None, None, 0)
        return json.loads(data.decode("utf-8")).get("token", "")
    except Exception as e:                              # another Windows user's file, or damaged
        log.warning("saved GitHub login unreadable: %s", type(e).__name__)
        return ""


def _save(token: str) -> None:
    import win32crypt
    data = json.dumps({"token": token}).encode("utf-8")
    tmp = LOGIN_FILE.with_suffix(".tmp")
    tmp.write_bytes(win32crypt.CryptProtectData(data, "Sanad GitHub login", None, None, None, 0))
    os.replace(tmp, LOGIN_FILE)


def source() -> str:
    """Where the token comes from: "env" (wins), "saved", or "" (not connected)."""
    if os.environ.get(ENV, "").strip():
        return "env"
    return "saved" if LOGIN_FILE.exists() else ""


def token() -> str:
    return os.environ.get(ENV, "").strip() or _load_saved()


def connected() -> bool:
    return bool(token())


# ------------------------------------------------------------------ GitHub's API
def _get(path: str, tok: str) -> tuple[int, dict, object]:
    """GET api.github.com<path> with the token: (status, headers, json or None). Raises GitHubError on a network
    failure. Replaced in tests (never the network)."""
    import httpx
    import httpssl
    try:
        with httpx.Client(verify=httpssl.SSL, timeout=TIMEOUT, follow_redirects=False) as c:
            r = c.get(API + path, headers={"Authorization": f"Bearer {tok}", "Accept": "application/vnd.github+json",
                                           "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "Sanad"})
    except httpx.TimeoutException:
        raise GitHubError("GitHub didn't answer in time. Check the internet connection and try again.") from None
    except httpx.RequestError:
        raise GitHubError("Can't reach GitHub (no internet, or GitHub is blocked). Try again in a minute.") from None
    try:
        body = r.json()
    except ValueError:
        body = None
    return r.status_code, {k.lower(): v for k, v in r.headers.items()}, body


def _explain(code: int, headers: dict) -> str:
    """A clear sentence for a GitHub error answer."""
    if code == 401:
        return "GitHub refused the token: it has expired, was deleted, or was mistyped. " + NEW_TOKEN
    if code in (403, 429) and (headers.get("x-ratelimit-remaining") == "0" or code == 429):
        reset = headers.get("x-ratelimit-reset", "")
        when = time.strftime("%H:%M", time.localtime(int(reset))) if reset.isdigit() else "a few minutes"
        return f"GitHub's rate limit is used up for now. Try again after {when}."
    if code in (403, 404):
        return ("GitHub says this token isn't allowed to do that. Give it read access to your account "
                "(and your repositories, for the repo list), or make a new one.")
    if code >= 500:
        return f"GitHub is having trouble right now (error {code}). Try again in a minute."
    return f"GitHub answered with an unexpected error ({code})."


def _whoami(tok: str) -> dict:
    code, headers, body = _get("/user", tok)
    if code != 200 or not isinstance(body, dict) or not body.get("login"):
        raise GitHubError(_explain(code, headers) if code != 200 else "GitHub's answer didn't include a username.")
    # fine-grained tokens say when they expire, e.g. "2027-03-01 00:00:00 UTC"
    expires = (headers.get("github-authentication-token-expiration") or "")[:10]
    return {"login": body["login"], "name": body.get("name") or "", "url": body.get("html_url") or
            f"https://github.com/{body['login']}", "expires": expires}


def _repos(tok: str) -> list[dict]:
    out: list[dict] = []
    page = 1
    while len(out) < MAX_REPOS:
        code, headers, body = _get(f"/user/repos?per_page=100&page={page}&sort=updated", tok)
        if code != 200 or not isinstance(body, list):
            raise GitHubError(_explain(code, headers))
        for r in body:
            out.append({"name": r.get("full_name") or r.get("name") or "", "private": bool(r.get("private")),
                        "fork": bool(r.get("fork")), "language": r.get("language") or "",
                        "stars": int(r.get("stargazers_count") or 0), "updated": (r.get("pushed_at") or "")[:10],
                        "description": (r.get("description") or "").strip()[:200], "url": r.get("html_url") or ""})
        if len(body) < 100:
            break
        page += 1
    return out[:MAX_REPOS]


# ------------------------------------------------------------------ connect / status / disconnect
def connect(text: str) -> dict:
    """Check a pasted token with GitHub, then save it (encrypted). Returns status() with a "text" line.
    Raises ValueError (wrong shape) or GitHubError (GitHub refused it / unreachable): nothing is saved then."""
    tok = (text or "").strip()
    if not TOKEN_RE.fullmatch(tok):
        raise ValueError("That doesn't look like a GitHub token (it starts with github_pat_ or ghp_). " + NEW_TOKEN)
    who = _whoami(tok)
    _save(tok)
    with _lock:
        _state.update(who, ok=True, error="", checked=time.time(), repos=None)
    log.info("GitHub connected as %s", who["login"])          # never the token
    refresh()
    s = status(live=False)
    return {**s, "text": f"Connected to GitHub as {who['login']}."}


def check() -> dict:
    """Ask GitHub again if the token still works (it may have expired or been deleted)."""
    tok = token()
    with _lock:
        if not tok:
            _state.update(ok=False, login="", name="", url="", error="", checked=time.time(), expires="", repos=None)
            return dict(_state)
    try:
        who = _whoami(tok)
        with _lock:
            _state.update(who, ok=True, error="", checked=time.time())
    except GitHubError as e:
        with _lock:
            _state.update(ok=False, error=str(e), checked=time.time())
        log.info("GitHub check failed: %s", e)
    return dict(_state)


def status(live: bool = True) -> dict:
    """{connected, ok, login, name, url, source, error, checked, expires, repos (count or None)}. live=True asks
    GitHub (live) when the last answer is older than CHECK_EVERY; never returns the token."""
    if live and connected() and time.time() - _state["checked"] > CHECK_EVERY:
        check()
    with _lock:
        s = dict(_state)
    repos = s.pop("repos")
    return {**s, "connected": connected(), "source": source(), "repos": None if repos is None else len(repos),
            "env": ENV}


def refresh() -> dict:
    """Fetch the repo list into sanad/data/me/github.md (on connect and on Brain → Scan again). Errors only land in the
    status, they never break the scan."""
    tok = token()
    if not tok:
        _write_md(None)
        return status(live=False)
    try:
        if not _state["ok"]:
            check()
        if _state["ok"]:
            repos = _repos(tok)
            with _lock:
                _state["repos"] = repos
            _write_md(repos)
    except GitHubError as e:
        with _lock:
            _state.update(error=str(e))
        log.info("GitHub repo list failed: %s", e)
    return status(live=False)


def disconnect() -> dict:
    """Forget the saved token and the repo list. A token from the environment variable can't be removed here."""
    try:
        LOGIN_FILE.unlink()
        log.info("GitHub login deleted")
    except FileNotFoundError:
        pass
    except OSError as e:
        raise GitHubError(f"Couldn't delete the saved GitHub login ({type(e).__name__}).") from None
    with _lock:
        _state.update(ok=False, login="", name="", url="", error="", checked=0.0, expires="", repos=None)
    if source() == "env":
        check()
        return {**status(live=False), "text": f"The token comes from the {ENV} environment variable: remove it "
                                               "there and restart Sanad to disconnect."}
    _write_md(None)
    return {**status(live=False), "text": "Disconnected from GitHub. The token still exists on github.com until you "
                                           "delete it there (Settings → Developer settings)."}


# ------------------------------------------------------------------ the Brain
def repos_cached() -> list[dict]:
    """The last repo list (no network); empty when not connected."""
    with _lock:
        return list(_state.get("repos") or []) if _state["ok"] else []


def where_line() -> str:
    """One line for the Brain's "Where everything is" (no network)."""
    s = status(live=False)
    if not s["connected"]:
        return ""
    if not s["ok"]:
        return "- **GitHub**: connected, but the last check failed (/admin → Brain → GitHub)"
    n = s["repos"]
    return f"- **GitHub**: {s['login']} ({s['url']})" + (f", {n} repos: `github.md`" if n is not None else "")


def _write_md(repos: list[dict] | None) -> None:
    from jarvis import me
    f = me.DIR / "github.md"
    try:
        if repos is None:
            f.unlink(missing_ok=True)
            return
        s = dict(_state)
        lines = ["# GitHub", "", f"Account: **{s['login']}**" + (f" ({s['name']})" if s["name"] else "") +
                 f", {s['url']}. {len(repos)} repos, newest push first. Read "
                 f"{time.strftime('%Y-%m-%d %H:%M')}.", ""]
        for r in repos:
            tags = ", ".join(t for t in ("private" if r["private"] else "public", "fork" if r["fork"] else "",
                                         r["language"], f"★{r['stars']}" if r["stars"] else "",
                                         f"pushed {r['updated']}" if r["updated"] else "") if t)
            lines.append(f"- **{r['name']}** ({tags})" + (f": {r['description']}" if r["description"] else "") +
                         f" {r['url']}")
        me.ensure()
        me._atomic(f, "\n".join(lines) + "\n")
    except OSError:
        log.exception("couldn't write github.md")


def describe() -> str:
    """For Jarvis (github tool, do=account)."""
    s = status()
    if not s["connected"]:
        return "Your GitHub account isn't connected. Connect it in admin, Brain, GitHub, with a personal access token."
    if not s["ok"]:
        return "GitHub is connected but not working: " + (s["error"] or "the last check failed.")
    out = f"You're connected to GitHub as {s['login']}."
    if s["repos"] is not None:
        out += f" You have {s['repos']} repos."
        recent = [r["name"].split("/")[-1] for r in (_state.get("repos") or [])[:3]]
        if recent:
            out += " Most recently pushed: " + ", ".join(recent) + "."
    if s["expires"]:
        out += f" The token expires on {s['expires']}."
    return out
