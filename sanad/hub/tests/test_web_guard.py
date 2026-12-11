"""server.SameOriginOnly: other web pages can't drive the hub (CSRF, WebSocket hijack, DNS rebinding),
while the phone page, /admin, the S22 and curl/hook callers keep working."""
import pytest

import server

guard = server.SameOriginOnly(None)


def req(kind="http", method="POST", path="/api/ask", **h):
    return {"type": kind, "method": method, "path": path,
            "headers": [(k.replace("_", "-").encode(), v.encode()) for k, v in h.items()]}


ALLOWED = {
    "curl / hooks (no browser headers)": req(host="127.0.0.1:8765"),
    "admin page fetch": req(host="localhost:8765", origin="http://localhost:8765", sec_fetch_site="same-origin"),
    "S22 over the LAN": req(host="192.168.100.3:8765", origin="http://192.168.100.3:8765"),
    "phone page WebSocket": req("websocket", None, "/ws/ui", host="localhost:8765", origin="http://localhost:8765"),
    "IPv6 loopback": req(host="[::1]:8765", origin="http://[::1]:8765"),
    "typed URL": req(method="GET", path="/admin", host="localhost:8765", sec_fetch_site="none", sec_fetch_mode="navigate"),
    "link to /admin from another site": req(method="GET", path="/admin", host="localhost:8765",
                                            sec_fetch_site="cross-site", sec_fetch_mode="navigate"),
    "this PC's name": req(host=f"{server.socket.gethostname()}:8765"),
}

REFUSED = {
    "CSRF fetch text/plain": req(host="localhost:8765", origin="https://evil.example", sec_fetch_site="cross-site"),
    "CSRF form, old browser": req(host="localhost:8765", origin="https://evil.example"),
    "WebSocket hijack": req("websocket", None, "/ws/admin", host="localhost:8765", origin="https://evil.example"),
    "DNS rebinding": req(method="GET", path="/api/admin/drive", host="evil.example:8765",
                         origin="http://evil.example:8765", sec_fetch_site="same-origin"),
    "rebinding, no Origin": req(method="GET", path="/api/admin/webcam/snapshot", host="evil.example"),
    "<img> GET from another site": req(method="GET", path="/api/admin/seen/x", host="localhost:8765",
                                       sec_fetch_site="cross-site", sec_fetch_mode="no-cors"),
    "link straight to an API": req(method="GET", path="/api/admin/webcam/snapshot", host="localhost:8765",
                                   sec_fetch_site="cross-site", sec_fetch_mode="navigate"),
    "sandboxed / file page": req(host="localhost:8765", origin="null"),
    "a Drive page (port 8770)": req(host="localhost:8765", origin="http://localhost:8770", sec_fetch_site="same-site"),
}


@pytest.mark.parametrize("name", ALLOWED)
def test_allowed(name):
    assert guard.why_refused(ALLOWED[name]) is None


@pytest.mark.parametrize("name", REFUSED)
def test_refused(name):
    assert guard.why_refused(REFUSED[name])


# --- LanOnly + Tailscale: only the user's own tailnet devices, never the whole 100.64/10 (ISP CGNAT) range ---

def test_tailnet_only_known_devices(monkeypatch):
    from net import tailnet
    from server import LanOnly
    monkeypatch.setattr(tailnet, "read_ips", lambda: frozenset({"100.101.102.103"}))
    monkeypatch.setattr(tailnet, "_ips", frozenset())
    monkeypatch.setattr(tailnet, "_read_at", 0.0)
    assert not LanOnly.allowed("100.101.102.103")          # not a home address by itself
    assert LanOnly.tailnet_candidate("100.101.102.103") == "100.101.102.103"
    assert LanOnly.tailnet_candidate("::ffff:100.101.102.103") == "100.101.102.103"
    assert LanOnly.tailnet_candidate("8.8.8.8") is None
    assert tailnet.is_member("100.101.102.103")
    assert not tailnet.is_member("100.64.0.9")              # a CGNAT stranger
