"""Local stdio integrations. Forward only session metadata; the MCP tool is read-only."""
import json
import sys
import urllib.request
import urllib.parse
import urllib.error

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
                  "serverInfo": {"name": "sanad", "version": "1.0"},
                  'instructions': 'Call sanad_profile at the start of a task to know the user. '
                                  'Use sanad_brain_search for more context. '
                                  "sanad_skills lists the user's own AI skills; read one with sanad_skill when a task matches. "
                                  'These tools are read-only.'}
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": [{"name": "sanad_status", "description": "Check whether the Sanad hub is reachable.",
                              "inputSchema": {"type": "object", "properties": {}}},
                            {'name': 'sanad_profile', 'description': 'Who the user is: call at the start of a task.',
                             'inputSchema': {'type': 'object', 'properties': {}, 'additionalProperties': False}},
                            {'name': 'sanad_brain_search', 'description': 'Search the shared Brain for more about the user.',
                             'inputSchema': {'type': 'object', 'properties': {'query': {'type': 'string'}},
                                             'required': ['query'], 'additionalProperties': False}},
                            {'name': 'sanad_skills', 'description': "List the user's shared AI skills.",
                             'inputSchema': {'type': 'object', 'properties': {}, 'additionalProperties': False}},
                            {'name': 'sanad_skill', 'description': 'Read an AI skill when its description matches the task.',
                             'inputSchema': {'type': 'object', 'properties': {'name': {'type': 'string'}},
                                             'required': ['name'], 'additionalProperties': False}}]}
    elif method == 'tools/call' and msg.get('params', {}).get('name') in ('sanad_profile', 'sanad_brain_search', 'sanad_skills', 'sanad_skill'):
        params = msg['params']
        args = params.get('arguments') or {}
        field = {'sanad_brain_search': 'query', 'sanad_skill': 'name'}.get(params['name'])
        if not isinstance(args, dict) or (field and not isinstance(args.get(field), str)):
            return reply | {'error': {'code': -32602, 'message': 'Provide a text query or skill name.'}}
        path = '/api/brain/profile?from=mcp'
        if params['name'] == 'sanad_brain_search':
            path = '/api/brain/search?' + urllib.parse.urlencode({'from': 'mcp', 'q': args['query'][:500]})
        elif params['name'] == 'sanad_skills':
            path = '/api/brain/skills?from=mcp'
        elif params['name'] == 'sanad_skill':
            path = '/api/brain/skill?' + urllib.parse.urlencode({'from': 'mcp', 'name': args['name'][:300]})
        try:
            with urllib.request.urlopen(HUB + path, timeout=3) as response:
                text = response.read(200000 if params['name'] == 'sanad_skill' else 16000).decode('utf-8', errors='replace')
            result = {'content': [{'type': 'text', 'text': text}]}
        except urllib.error.HTTPError as exc:
            text = 'Sharing with AIs is off or access was refused.' if exc.code == 403 else 'The Brain could not be read.'
            result = {'isError': True, 'content': [{'type': 'text', 'text': text}]}
        except OSError:
            result = {'isError': True, 'content': [{'type': 'text', 'text': 'Sanad is offline. Start it from the Windows Start menu.'}]}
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
