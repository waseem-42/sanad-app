"""Local, persistent task list for Jarvis voice and chat commands."""
import logging
import re
import sqlite3
from contextlib import closing

from config import TASKS_DB

DB = TASKS_DB
ADD = re.compile(r"^(?:add (.+?) to my (?:tasks|task list|to[ -]?do list)|add (?:a )?task[ :]+(.+))$", re.I)
SHOW = re.compile(r"^(?:list my tasks|show my (?:tasks|task list|to[ -]?do list)|what(?:'s| is) on my (?:task|to[ -]?do) list)$", re.I)
DONE = re.compile(r"^(?:complete task|mark task) (?:number )?(\d+|one|two|three|four|five|six|seven|eight|nine|ten)(?: (?:as )?(?:done|complete))?$", re.I)
NUMBERS = "zero one two three four five six seven eight nine ten".split()


def _db():
    DB.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB)
    conn.execute("CREATE TABLE IF NOT EXISTS tasks (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT, "
                 "normalized TEXT UNIQUE)")
    return conn


def _safe(fn):
    """Database trouble -> a sentence for Jarvis, never an exception."""
    def run(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except (OSError, sqlite3.Error):
            logging.getLogger(__name__).exception("Could not access the Jarvis task list")
            return "I couldn't access your task list. Please try again."
    return run


@_safe
def add(title: str) -> str:
    title = " ".join(str(title or "").split()).rstrip(".")
    if not title or title.lower() in ("that", "this", "it", "that one", "this one", "something"):
        return "Which task? Say: add a task, then the task."
    if len(title) > 240:
        return "Please keep the task under 241 characters."
    key = title.casefold()
    with closing(_db()) as conn, conn:
        result = conn.execute("INSERT INTO tasks(title, normalized) SELECT ?, ? "
                              "WHERE NOT EXISTS (SELECT 1 FROM tasks WHERE normalized = ?)", (title, key, key))
        if result.rowcount:
            return f"Added task {result.lastrowid}: {title}."
        number, = conn.execute("SELECT id FROM tasks WHERE normalized = ?", (key,)).fetchone()
        return f"That's already task {number}."


@_safe
def done(number) -> str:
    token = str(number or "").strip().lower()
    token = str(NUMBERS.index(token)) if token in NUMBERS else token
    if not token.isdigit():
        return "Which task number?"
    with closing(_db()) as conn, conn:
        row = conn.execute("DELETE FROM tasks WHERE id = ? RETURNING title", (token,)).fetchone()
    return f"Completed: {row[0]}." if row else f"No open task numbered {token}."


@_safe
def list_text() -> str:
    with closing(_db()) as conn, conn:
        rows = conn.execute("SELECT id, title FROM tasks ORDER BY id").fetchall()
    return " ".join(f"{i}. {title}." for i, title in rows) or "Your task list is empty."


def count() -> int:
    try:
        with closing(_db()) as conn:
            return conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0]
    except (OSError, sqlite3.Error):
        return 0


def quick(raw: str) -> str | None:
    text = re.sub(r"^(?:(?:hey|ok|okay)\s+)?jarvis\b[, ]*", "", raw.strip(), flags=re.I)
    text = re.sub(r"^(?:please|can you|could you)\s+", "", text, flags=re.I)
    text = re.sub(r"[, ]+please[.!?]*$", "", text, flags=re.I).strip().rstrip(".!?").strip()
    m = ADD.fullmatch(text)
    if m:
        return add(m[1] or m[2])
    m = DONE.fullmatch(text)
    if m:
        return done(m[1])
    if SHOW.fullmatch(text):
        return list_text()
    return None
