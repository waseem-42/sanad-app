"""Read-only inventory for Sanad's Skills & MCP page."""
import json

from aitools import agent_registry
from jarvis import skills
from config import REPO_DIR

ROOT = REPO_DIR


def _json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}


def inventory() -> dict:
    project_skills = []
    for path in sorted((ROOT / ".claude" / "skills").glob("*/SKILL.md")):
        try:
            header = path.read_text(encoding="utf-8").split("---", 2)[1]
            description = next((line.split(":", 1)[1].strip() for line in header.splitlines()
                                if line.startswith("description:")), "")
        except (OSError, ValueError, IndexError):
            description = ""
        project_skills.append({"name": path.parent.name, "description": description})
    config = _json(ROOT / ".mcp.json")
    servers = config.get("mcpServers", {}) if isinstance(config, dict) else {}
    mcp = []
    if isinstance(servers, dict):
        for name, server in sorted(servers.items()):
            if not isinstance(server, dict):
                continue
            transport = server.get("type") or ("stdio" if "command" in server else "http")
            mcp.append({"name": name, "transport": str(transport),
                        "note": "Local knowledge graph" if name == "graphify" else "Project configuration"})
    return {"agents": agent_registry.discover(), "tools": [{"name": s.name, "group": s.group, "description": s.help, "examples": s.examples}
                      for s in skills.SKILLS], "project_skills": project_skills, "mcp": mcp}


def describe(topic: str) -> str:
    data = inventory()
    if topic == "mcp":
        names = ", ".join(server["name"] for server in data["mcp"])
        return f"Project MCP configuration lists {names}." if names else "The project has no configured MCP servers."
    return (f"Jarvis has {len(data['tools'])} tools. The project has {len(data['project_skills'])} Claude Code skills. "
            "Ask me what I can do, or open Jarvis → Settings.")
