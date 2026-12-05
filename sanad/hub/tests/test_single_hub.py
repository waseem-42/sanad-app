"""main.single_hub: one hub per Windows session (the Sanad window's "Start the hub" must never make a second one).
Uses its own mutex name, never the real hub's."""
import sys
import threading
import uuid

import pytest

import main

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows named mutex")


def test_a_second_hub_is_refused_while_one_runs():
    name = f"Local\\Sanad.Test.{uuid.uuid4().hex}"
    held, release, result = threading.Event(), threading.Event(), {}

    def first_hub():
        result["handle"] = main.single_hub(0, name)
        held.set()
        release.wait(5)

    t = threading.Thread(target=first_hub)
    t.start()
    assert held.wait(5)
    assert result["handle"]
    assert main.single_hub(0, name) is None          # refused at once
    assert main.single_hub(0.6, name) is None        # still refused after waiting
    release.set()
    t.join(5)
    # the first hub ended without letting go (a crash): the next one may start
    assert main.single_hub(3, name)                  # (the OS thread may outlive join() by a moment)


def test_a_restart_waits_for_the_old_hub():
    name = f"Local\\Sanad.Test.{uuid.uuid4().hex}"
    held, result = threading.Event(), {}

    def old_hub():
        result["handle"] = main.single_hub(0, name)
        held.set()
        threading.Event().wait(0.8)                  # exits a moment later, like /api/admin/restart

    t = threading.Thread(target=old_hub)
    t.start()
    assert held.wait(5)
    assert main.single_hub(5, name)                  # got it once the old one was gone
    t.join(5)
