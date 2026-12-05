"""Connections: Jarvis's Brain learns from the user's accounts and folders by itself (2026-12-04, user: "connect him
to my github and other stuff so he knows what is my stuff too").

GitHub, through the GitHub CLI `gh` that is already signed in on this PC (Sanad stores no token): the profile goes to
About me, every repo the user owns (not forks) to Projects (description, the first README paragraph, languages, link;
a project Jarvis already knows, e.g. from Find my projects, keeps its text and gets an "On GitHub:" line), and the
languages across the repos to My skills. It's read directly, with no AI, so it's fast, free and the same every time. A sync
that changed something becomes a Box item named "GitHub" with What he did + Undo. Re-synced once a day while connected.

Folders: files of the Box's types in a folder the user picks (and its subfolders, 3 deep), new or changed since the
last look, go into the Box and Jarvis files them (the Box's "Who sorts it": Claude, or the local model). At most
FOLDER_BATCH files a sync, so a big folder doesn't use up Claude's limit in one go.

State: sanad/brain_box/connections.json (gitignored with the Box).
"""
import asyncio
import html
import json
import logging
import re
import shutil
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import brainbox
import memory
from config import BRAIN_CONNECTIONS_FILE

log = logging.getLogger("connections")

FILE = BRAIN_CONNECTIONS_FILE
DAY = 24 * 3600
MAX_REPOS = 60
MAX_FOLDERS = 6
FOLDER_BATCH = 12          # files sent to the Box per folder sync
FOLDER_SCAN = 2000         # files looked at per folder
FOLDER_DEPTH = 3
SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build", ".cache", "$recycle.bin"}
CREATE_NO_WINDOW = 0x08000000
GH_LINE = "On GitHub:"

_lock = threading.Lock()
_sync_lock = asyncio.Lock()
_tasks: set = set()


# ------------------------------------------------------------ state
def _blank() -> dict:
    return {"github": {"on": False, "private": True, "login": "", "last": 0, "note": ""}, "folders": []}


def state() -> dict:
    with _lock:
        try:
            data = json.loads(FILE.read_text(encoding="utf-8"))
        except Exception:
            data = {}
    out = _blank()
    if isinstance(data.get("github"), dict):
        out["github"].update(data["github"])
    out["folders"] = [f for f in data.get("folders") or [] if isinstance(f, dict) and f.get("path")]
    return out


def _save(s: dict) -> None:
    with _lock:
        FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(s, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(FILE)


def _set_github(**changes) -> dict:
    s = state()
    s["github"].update(changes)
    _save(s)
    return s


def public() -> dict:
    """For /admin: what is connected (never a token: Sanad has none)."""
    s = state()
    g = s["github"]
    known = sum(1 for f in memory.load() if f.get("source") == "github")
    return {"github": {**g, "gh": bool(_gh_path()), "known": known},
            "folders": [{"path": f["path"], "last": f.get("last", 0), "note": f.get("note", ""),
                         "files": len(f.get("seen") or {})} for f in s["folders"]],
            "busy": _sync_lock.locked()}


# ------------------------------------------------------------ GitHub
def _gh_path() -> str:
    found = shutil.which("gh")
    if found:
        return found
    for p in (Path(r"C:\Program Files\GitHub CLI\gh.exe"), Path(r"C:\Program Files (x86)\GitHub CLI\gh.exe")):
        if p.exists():
            return str(p)
    return ""


def _gh(*args: str, timeout: float = 30) -> str:
    """Run `gh api …` and return stdout. Raises RuntimeError with a plain reason."""
    exe = _gh_path()
    if not exe:
        raise RuntimeError("the GitHub CLI (gh) isn't installed on this PC")
    try:
        p = subprocess.run([exe, *args], capture_output=True, timeout=timeout, creationflags=CREATE_NO_WINDOW,
                           encoding="utf-8", errors="replace")
    except (OSError, subprocess.TimeoutExpired) as e:
        raise RuntimeError(f"gh didn't answer ({type(e).__name__})") from e
    if p.returncode != 0:
        err = (p.stderr or p.stdout or "").strip()
        if "auth login" in err or "not logged" in err.lower() or "401" in err:
            raise RuntimeError("GitHub isn't signed in on this PC: run gh auth login once")
        raise RuntimeError(err.splitlines()[-1][:160] if err else f"gh failed ({p.returncode})")
    return p.stdout


def _json_stream(text: str) -> list:
    """`gh api --paginate` prints one JSON array per page back to back: join them."""
    out, dec, i = [], json.JSONDecoder(), 0
    text = text.strip()
    while i < len(text):
        obj, i = dec.raw_decode(text, i)
        out.extend(obj if isinstance(obj, list) else [obj])
        while i < len(text) and text[i].isspace():
            i += 1
    return out


def readme_summary(text: str, limit: int = 320) -> str:
    """The first real paragraph of a README (no headings, badges, images, HTML or code)."""
    text = re.sub(r"```.*?```", "", text or "", flags=re.S)
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    for para in re.split(r"\n\s*\n", text):
        lines = [ln.strip() for ln in para.splitlines()]
        lines = [ln for ln in lines if ln and not ln.startswith(("#", "|", "![", "[![", "<", ">", "---", "==="))]
        s = " ".join(lines)
        s = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", s)
        s = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", s)
        s = re.sub(r"[*_`]{1,3}", "", s)
        s = " ".join(html.unescape(s).replace(" ", " ").split()).lstrip("·•-–—:| ")
        if len(s) >= 40 and len(s.split()) >= 7 and not s.lower().startswith(("table of contents", "license")):
            return s if len(s) <= limit else s[:limit].rsplit(" ", 1)[0] + "…"
    return ""


def fetch_github(private: bool = True) -> dict:
    """Profile + the user's own repos (newest pushed first) with languages and README summaries."""
    profile = json.loads(_gh("api", "user"))
    raw = _json_stream(_gh("api", "user/repos?per_page=100&affiliation=owner&sort=pushed", "--paginate",
                           timeout=60))
    repos = [r for r in raw if isinstance(r, dict) and not r.get("fork") and (private or not r.get("private"))]
    repos = repos[:MAX_REPOS]

    def extra(r):
        full = r.get("full_name") or ""
        try:
            sizes = json.loads(_gh("api", f"repos/{full}/languages"))     # {language: bytes}
            total = sum(sizes.values()) or 1
            ranked = sorted(sizes, key=lambda k: -sizes[k])
            langs = [k for i, k in enumerate(ranked) if i < 2 or sizes[k] / total >= 0.08][:5]
        except Exception:
            langs = [r["language"]] if r.get("language") else []
        try:
            readme = readme_summary(_gh("api", f"repos/{full}/readme", "-H", "Accept: application/vnd.github.raw"))
        except Exception:
            readme = ""
        return langs, readme

    with ThreadPoolExecutor(6) as pool:
        extras = list(pool.map(extra, repos))
    out = []
    for r, (langs, readme) in zip(repos, extras):
        out.append({"name": r.get("name") or "", "description": (r.get("description") or "").strip(),
                    "languages": langs, "topics": r.get("topics") or [], "private": bool(r.get("private")),
                    "archived": bool(r.get("archived")), "url": r.get("html_url") or "",
                    "pushed": (r.get("pushed_at") or "")[:7], "stars": r.get("stargazers_count") or 0,
                    "readme": readme})
    return {"profile": {k: profile.get(k) for k in ("login", "name", "bio", "location", "company", "blog",
                                                   "html_url")},
            "repos": out}


def _month(ym: str) -> str:
    try:
        return time.strftime("%B %Y", time.strptime(ym, "%Y-%m"))
    except ValueError:
        return ""


def plan_github(data: dict) -> list[dict]:
    """Brain entries from what GitHub said: about-me lines, one project per repo, one skill per language."""
    p = data.get("profile") or {}
    login = p.get("login") or ""
    entries = []
    if login:
        line = f"The user's GitHub account is {login} ({p.get('html_url') or 'github.com/' + login})."
        entries.append({"kind": "me", "title": "", "text": line, "key": "gh:account"})
        bits = [f"bio: {p['bio'].strip()}" if p.get("bio") else "",
                f"location: {p['location']}" if p.get("location") else "",
                f"company: {p['company']}" if p.get("company") else "",
                f"website: {p['blog']}" if p.get("blog") else ""]
        bits = [b for b in bits if b]
        if bits:
            entries.append({"kind": "me", "title": "", "text": "On GitHub the user lists " + "; ".join(bits) + ".",
                            "key": "gh:profile"})
    langs: dict[str, list[str]] = {}
    for r in data.get("repos") or []:
        if not r.get("name"):
            continue
        for lang in r.get("languages") or []:
            langs.setdefault(lang, []).append(r["name"])
        info = [r["description"].rstrip(".") + "." if r.get("description") else "",
                r["readme"] if r.get("readme") and r["readme"][:60] not in (r.get("description") or "") else ""]
        facts = ", ".join(x for x in [
            "/".join(r.get("languages") or [])[:80],
            "private" if r.get("private") else "public",
            "archived" if r.get("archived") else "",
            f"last pushed {_month(r.get('pushed', ''))}" if _month(r.get("pushed", "")) else "",
            f"{r['stars']} star{'s' if r['stars'] != 1 else ''}" if r.get("stars") else "",
            "topics " + ", ".join(r["topics"][:6]) if r.get("topics") else ""] if x)
        gh_line = f"{GH_LINE} {r.get('url', '')} ({facts})."
        entries.append({"kind": "project", "title": r["name"], "text": "\n".join(x for x in info + [gh_line] if x),
                        "gh_line": gh_line, "key": "gh:repo:" + r["name"].lower()})
    for lang, names in sorted(langs.items(), key=lambda kv: -len(kv[1]))[:15]:
        n = len(names)
        line = f"{GH_LINE} used in {n} of the user's repos ({', '.join(names[:5])}{', …' if n > 5 else ''})."
        entries.append({"kind": "ability", "title": lang, "text": line, "gh_line": line, "key": "gh:lang:" + lang.lower()})
    return [e for e in entries if not brainbox._secret(e["title"] + " " + e["text"])]


def _without_gh_line(text: str) -> str:
    return "\n".join(ln for ln in (text or "").splitlines() if not ln.strip().startswith(GH_LINE)).strip()


def apply_github(entries: list[dict]) -> dict:
    """Write the entries. Ones from GitHub are replaced; a project or skill the user already had keeps its text
    and gets (or refreshes) its "On GitHub:" line. Returns {created, before, categories, counts} like the Box."""
    cats = {c["id"]: c for c in memory.categories()}
    facts = memory.load()
    created, before, counts = [], [], {}
    for e in entries:
        entry = {"kind": e["kind"], "title": e["title"], "text": e["text"], "source": "github"}
        if e["kind"] == "me":     # untitled: find the earlier line of the same sort by its start
            head = e["text"].split(" is ")[0] if e["key"] == "gh:account" else "On GitHub the user lists"
            old = next((f for f in facts if f["kind"] == "me" and f.get("source") == "github"
                        and f["text"].startswith(head)), None)
        else:
            old = memory.find_same(entry)
        if old and old.get("source") != "github" and e.get("gh_line"):
            mine = _without_gh_line(old["text"])
            entry = {**old, "text": (mine + "\n" + e["gh_line"]).strip() if mine else e["text"]}
        elif old:
            entry = {**old, "text": e["text"], "title": e["title"] or old["title"], "source": "github"}
        size = memory.LONG_CHARS if cats.get(e["kind"], {}).get("titled") else memory.FACT_CHARS
        if old and memory._clean(entry["text"], size) == old["text"] and entry["title"] == old["title"]:
            continue
        if old:
            before.append(old)
        _, new = memory.upsert(entry)
        if not new:
            continue
        if not old:
            created.append(new["id"])
        label = cats.get(e["kind"], {}).get("label", e["kind"])
        counts[label] = counts.get(label, 0) + 1
    return {"created": created, "before": before, "categories": [], "counts": counts}


def _listing(data: dict) -> str:
    """The text a GitHub Box item shows under "What you gave him"."""
    p = data.get("profile") or {}
    rows = [f"GitHub: {p.get('login', '')}" + (f" ({p['name']})" if p.get("name") else "")]
    for r in data.get("repos") or []:
        rows.append(f"- {r['name']}{' (private)' if r['private'] else ''}: {r['description'] or r['readme'] or '-'}"
                    f" [{', '.join(r['languages']) or 'no code yet'}]")
    return "\n".join(rows)


async def sync_github(connect: bool = False) -> dict:
    """Read GitHub and update the Brain. connect=True turns the connection on first."""
    s = state()["github"]
    if not s["on"] and not connect:
        return {"ok": False, "text": "GitHub isn't connected. Say 'connect my GitHub' or use the Brain page."}
    async with _sync_lock:
        try:
            data = await asyncio.to_thread(fetch_github, s.get("private", True))
        except Exception as e:
            note = f"Couldn't read GitHub: {e}"
            _set_github(note=note, **({"on": True} if connect and "signed in" not in str(e) else {}))
            log.info("connections: %s", note)
            return {"ok": False, "text": note + "."}
        login = (data["profile"] or {}).get("login") or ""
        res = await asyncio.to_thread(apply_github, plan_github(data))
        n_new, n_changed = len(res["created"]), len(res["before"])
        if n_new or n_changed:
            item = brainbox._new(f"GitHub ({login})", "github", _listing(data))
            summary = f"Read {len(data['repos'])} repos on GitHub: {n_new} new, {n_changed} updated."
            brainbox._update(item["id"], status="done", summary=summary, result=res, counts=res["counts"],
                             engine="GitHub", done=time.time())
            note = f"{n_new} new, {n_changed} updated from {len(data['repos'])} repos"
        else:
            summary = f"GitHub is up to date: I already know your {len(data['repos'])} repos."
            note = f"Up to date ({len(data['repos'])} repos)"
        _set_github(on=True, login=login, last=time.time(), note=note)
        log.info("connections: github %s", note)
        return {"ok": True, "text": summary, "changed": bool(n_new or n_changed)}


def disconnect_github(forget: bool = False) -> str:
    _set_github(on=False, note="")
    if not forget:
        return "GitHub is disconnected. What I learned from it stays (Undo on its Box items takes it back)."
    gone = [f["id"] for f in memory.load() if f.get("source") == "github"]
    for fid in gone:
        memory.forget_id(fid)
    for f in memory.load():       # projects / skills the user had: drop the GitHub line only
        if f.get("kind") in ("project", "ability") and GH_LINE in f.get("text", ""):
            mine = _without_gh_line(f["text"])
            if mine:
                memory.upsert({**f, "text": mine})
    return f"GitHub is disconnected and I forgot the {len(gone)} things that came from it."


# ------------------------------------------------------------ folders
def _norm_path(path: str) -> Path:
    return Path(str(path or "").strip().strip('"')).expanduser()


def add_folder(path: str) -> tuple[bool, str]:
    p = _norm_path(path)
    if not str(path or "").strip():
        return False, "Tell me which folder."
    if not p.is_dir():
        return False, f"I can't find the folder {p}."
    p = p.resolve()
    if p.parent == p or p == Path.home():
        return False, "That's a whole drive or your whole user folder: pick a smaller folder (e.g. Documents\\CV)."
    s = state()
    if any(Path(f["path"]) == p for f in s["folders"]):
        return True, f"{p.name} is already connected."
    if len(s["folders"]) >= MAX_FOLDERS:
        return False, f"I can watch {MAX_FOLDERS} folders at most; remove one first."
    s["folders"].append({"path": str(p), "last": 0, "seen": {}, "note": ""})
    _save(s)
    return True, f"Connected the folder {p.name}."


def remove_folder(path: str) -> bool:
    s = state()
    keep = [f for f in s["folders"] if Path(f["path"]) != _norm_path(path).resolve() and f["path"] != path]
    if len(keep) == len(s["folders"]):
        return False
    s["folders"] = keep
    _save(s)
    return True


def _scan(root: Path) -> list[tuple[str, Path, str]]:
    """(relative name, path, signature) of readable files, newest first."""
    out = []
    base_depth = len(root.parts)
    for p in root.rglob("*"):
        if len(out) >= FOLDER_SCAN:
            break
        rel_parts = p.parts[base_depth:]
        if any(part.lower() in SKIP_DIRS or part.startswith(".") for part in rel_parts[:-1]):
            continue
        if len(rel_parts) > FOLDER_DEPTH + 1 or p.suffix.lower() not in brainbox.TYPES or p.name.startswith(("~$", ".")):
            continue
        try:
            st = p.stat()
        except OSError:
            continue
        if not p.is_file() or st.st_size > brainbox.MAX_BYTES or st.st_size == 0:
            continue
        out.append(("/".join(rel_parts), p, f"{int(st.st_mtime)}:{st.st_size}", st.st_mtime))
    out.sort(key=lambda r: -r[3])
    return [r[:3] for r in out]


def take_folder(path: str) -> tuple[list[str], str]:
    """Put a folder's new / changed files into the Box. Returns (Box item ids, note)."""
    s = state()
    f = next((x for x in s["folders"] if x["path"] == path), None)
    if not f:
        return [], "not connected"
    root = Path(path)
    if not root.is_dir():
        f["note"] = "The folder isn't there any more."
        _save(s)
        return [], f["note"]
    seen = dict(f.get("seen") or {})
    todo = [r for r in _scan(root) if seen.get(r[0]) != r[2]]
    ids, skipped = [], 0
    for rel, p, sig in todo[:FOLDER_BATCH]:
        try:
            item = brainbox.add_file(p.name, p.read_bytes())
            brainbox._update(item["id"], name=f"{root.name}/{rel}"[:120])
            ids.append(item["id"])
        except (ValueError, OSError) as e:
            log.info("connections: skipped %s: %s", rel, e)
            skipped += 1
        seen[rel] = sig
    left = max(0, len(todo) - FOLDER_BATCH)
    note = (f"{len(ids)} file{'s' if len(ids) != 1 else ''} sent to the Box" if ids else "No new files") + \
        (f", {skipped} unreadable" if skipped else "") + (f", {left} more next time" if left else "")
    f.update(seen=seen, last=time.time(), note=note)
    _save(s)
    return ids, note


async def sync_folders(organize, only: str = "") -> dict:
    """Look at the connected folders (or one) and file what's new. organize(item_id) is Brain.organize_box."""
    folders = [f["path"] for f in state()["folders"] if not only or f["path"] == only]
    if not folders:
        return {"ok": False, "text": "No folder is connected."}
    all_ids, notes = [], []
    async with _sync_lock:
        for path in folders:
            ids, note = await asyncio.to_thread(take_folder, path)
            all_ids += ids
            notes.append(f"{Path(path).name}: {note}")
    if all_ids:
        async def run():
            for iid in all_ids:          # one after another (the Box files one at a time anyway)
                await organize(iid)
        task = asyncio.create_task(run())
        _tasks.add(task)
        task.add_done_callback(_tasks.discard)
    return {"ok": True, "text": "; ".join(notes) + ".", "items": all_ids}


# ------------------------------------------------------------ once a day
async def sync_due(organize) -> list[str]:
    """Sync what hasn't been synced for a day. Returns what it said."""
    said = []
    s = state()
    now = time.time()
    if s["github"]["on"] and now - (s["github"].get("last") or 0) > DAY:
        r = await sync_github()
        if r.get("changed"):
            said.append(r["text"])
    for f in s["folders"]:
        if now - (f.get("last") or 0) > DAY:
            r = await sync_folders(organize, only=f["path"])
            if r.get("items"):
                said.append(r["text"])
    return said


async def loop(organize, tell) -> None:
    await asyncio.sleep(180)                 # let the hub settle first
    while True:
        try:
            for text in await sync_due(organize):
                await tell("Brain: " + text)
        except Exception:
            log.exception("connections: daily sync failed")
        await asyncio.sleep(3600)
