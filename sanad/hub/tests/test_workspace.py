import json

from aitools import workspace


def test_mcp_inventory_excludes_command_secrets(tmp_path, monkeypatch):
    monkeypatch.setattr(workspace, "ROOT", tmp_path)
    (tmp_path / ".mcp.json").write_text(json.dumps({"mcpServers": {"graphify": {
        "command": "graphify-mcp", "args": ["private-path"], "env": {"TOKEN": "private-value"}}}}), encoding="utf-8")
    assert workspace.inventory()["mcp"] == [{"name": "graphify", "transport": "stdio", "note": "Local knowledge graph"}]
