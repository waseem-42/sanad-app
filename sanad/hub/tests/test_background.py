"""background.spawn: fire-and-forget tasks are kept until they end and their failures are logged by name
(review step 2.2). Before, hub.log had "Task exception was never retrieved" from heard, _run_agent and say."""
import asyncio
import gc
import logging
import re
import threading
from pathlib import Path

import background
from conftest import HUB_CODE

HUB = Path(__file__).resolve().parent.parent
# Modules that keep their own tasks and await / cancel them; everything else must use background.spawn.
OWN_TASKS = {"background.py", "gemini_live.py", "pocket_chat.py", "routes_remote.py", "soundboard.py"}


async def test_a_failure_is_logged_by_name(caplog):
    async def boom():
        raise ValueError("nope")
    with caplog.at_level(logging.ERROR, logger="tasks"):
        task = background.spawn(boom(), "say hello")
        await asyncio.sleep(0)
        await asyncio.sleep(0)
    assert task.done()
    assert "background task say hello failed: ValueError('nope')" in caplog.text
    assert "Traceback" in caplog.text
    assert task not in background._running


async def test_default_name_is_the_coroutine():
    async def push_states():
        await asyncio.sleep(0)
    task = background.spawn(push_states())
    assert "push_states" in task.get_name()
    await task


async def test_kept_while_running_and_cancel_is_not_a_failure(caplog):
    started = asyncio.Event()

    async def forever():
        started.set()
        await asyncio.Event().wait()
    task = background.spawn(forever(), "loop")
    await started.wait()
    gc.collect()                                 # nobody else holds it: the set does
    assert task in background._running and "loop" in background.running()
    with caplog.at_level(logging.ERROR, logger="tasks"):
        task.cancel()
        await asyncio.sleep(0)
        await asyncio.sleep(0)
    assert task.cancelled() and "failed" not in caplog.text
    assert task not in background._running


async def test_spawn_soon_from_another_thread():
    loop = asyncio.get_running_loop()
    done = asyncio.Event()

    async def note():
        done.set()
    t = threading.Thread(target=background.spawn_soon, args=(loop, note, "drive event"))
    t.start()
    t.join()
    await asyncio.wait_for(done.wait(), 2)


def test_no_bare_create_task_in_the_hub():
    bare = re.compile(r"asyncio\.(create_task|ensure_future)\(")
    found = []
    for f in HUB_CODE:
        if f.name in OWN_TASKS:
            continue
        for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            if bare.search(line.split("#")[0]):
                found.append(f"{f.name}:{n}: {line.strip()}")
    assert not found, "use background.spawn(coro, name) instead:\n" + "\n".join(found)
