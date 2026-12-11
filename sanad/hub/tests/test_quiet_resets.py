"""The harmless Windows "client dropped its socket" traceback is skipped on every loop (hub + Drive servers);
anything else still reaches asyncio's normal handler. hub.log had 450+ of these from the Drive threads."""
from drive import drive


class Loop:
    def __init__(self):
        self.seen = []

    def default_exception_handler(self, context):
        self.seen.append(context)


class Handle:
    def __repr__(self):
        return "<Handle _ProactorBasePipeTransport._call_connection_lost(None)>"


def test_connection_reset_on_lost_is_skipped():
    loop = Loop()
    drive.quiet_resets(loop, {"exception": ConnectionResetError(10054), "handle": Handle()})
    assert loop.seen == []


def test_other_errors_still_logged():
    loop = Loop()
    drive.quiet_resets(loop, {"exception": ValueError("real bug"), "handle": Handle()})
    drive.quiet_resets(loop, {"exception": ConnectionResetError(10054), "handle": "<Handle other()>"})
    assert len(loop.seen) == 2


def test_share_server_installs_it(monkeypatch):
    import asyncio
    import uvicorn
    got = {}

    async def fake_serve(self, sockets=None):
        got["handler"] = asyncio.get_running_loop().get_exception_handler()

    monkeypatch.setattr(uvicorn.Server, "serve", fake_serve)
    s = drive.ShareServer()
    s.start(0)
    s.thread.join(timeout=5)
    assert got["handler"] is drive.quiet_resets
    s.server = None
