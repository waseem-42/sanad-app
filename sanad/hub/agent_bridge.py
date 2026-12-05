"""Local stdio integrations. Forward only session metadata; the MCP tool is read-only."""
import json
import sys
import urllib.request

HUB = "http://127.0.0.1:8765"


def hook(agent, event, data):
    sid = data.get("conversationId") or data.get("sessionId") or data.get("session_id")
    if not sid or agent not in ("antigravity", "copilot"):
        return
    kind = data.get("notificationType") or data.get("notification_type") or ""
    payload = dict(session_id=str(sid), hook_event_name=event, cwd=data.get("cwd", ""),
                   notification_type=kind)
    req = urllib.request.Request(HUB + "/api/agent-event?src=" + agent, data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=1.5):
        pass


def rpc(msg):
    method = msg.get("method")
    if "id" not in msg:
        return
    reply = {"jsonrpc": "2.0", "id": msg["id"]}
    if method == "initialize":
        result = {"protocolVersion": "2024-11-05", "capabilities": {"tools": {}},
                  "serverInfo": {"name": "sanad", "version": "1.0"}}
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": [{"name": "sanad_status", "description": "Check whether the Sanad hub is reachable.",
                              "inputSchema": {"type": "object", "properties": {}}}]}
    elif method == "tools/call" and msg.get("params", {}).get("name") == "sanad_status":
        try:
            with urllib.request.urlopen(HUB + "/api/ping", timeout=2):
                status = "The Sanad hub is online."
        except OSError:
            status = "Sanad is offline. Start it from the Windows Start menu."
        result = {"content": [{"type": "text", "text": status}]}
    else:
        return reply | {"error": {"code": -32601, "message": "Unknown method or tool"}}
    return reply | {"result": result}


if __name__ == "__main__":
    if sys.argv[1:2] == ["hook"]:
        try:
            hook(sys.argv[2], sys.argv[3], json.load(sys.stdin))
        except (ValueError, OSError, TypeError):
            pass
        print("{}")
    else:
        for line in sys.stdin:
            try:
                reply = rpc(json.loads(line))
                if reply is not None:
                    print(json.dumps(reply), flush=True)
            except (ValueError, TypeError, AttributeError):
                print('{"jsonrpc":"2.0","id":null,"error":{"code":-32700,"message":"Invalid request"}}', flush=True)
