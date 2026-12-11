"""Background tasks that can't vanish (review step 2.2, 2026-12-10).

`asyncio.create_task(coro)` with nobody keeping the task: the loop holds it only weakly, so it can be garbage-collected
mid-run, and when it fails Python prints "Task exception was never retrieved" with no name, maybe much later or never
(hub.log had these from heard, _run_agent, say). `spawn(coro, name)` keeps every running task in a set and logs a
failure at once, by name, with its traceback. A cancelled task (hub shutdown) is not a failure.

Use `spawn` for every fire-and-forget task. Code that keeps its own task and awaits or cancels it (gemini_live,
pocket_chat, soundboard, routes_remote) may keep using create_task (tests/test_background.py checks the rest).
"""
import asyncio
import logging
from collections.abc import Coroutine

log = logging.getLogger("tasks")

_running: set[asyncio.Task] = set()


def spawn(coro: Coroutine, name: str | None = None) -> asyncio.Task:
    """Start `coro` on the running loop; the task is kept until it ends and its failure is logged as `name`."""
    task = asyncio.get_running_loop().create_task(coro, name=name or getattr(coro, "__qualname__", None))
    _running.add(task)
    task.add_done_callback(_done)
    return task


def spawn_soon(loop: asyncio.AbstractEventLoop, coro_fn, name: str | None = None) -> None:
    """From any thread: spawn `coro_fn()` on `loop` (the coroutine is made on the loop, so it's never left unawaited)."""
    loop.call_soon_threadsafe(lambda: spawn(coro_fn(), name))


def _done(task: asyncio.Task) -> None:
    _running.discard(task)
    if task.cancelled():
        return
    exc = task.exception()          # also marks it retrieved: no "never retrieved" line later
    if exc is not None:
        log.error("background task %s failed: %r", task.get_name(), exc, exc_info=exc)


def running() -> list[str]:
    """Names of the background tasks running now (debugging)."""
    return sorted(t.get_name() for t in _running)
