"""User-configured chat providers. Each private record binds the credential to one endpoint."""
import json
import os
import re
import threading
import uuid
from urllib.parse import urlsplit

import httpx

from config import PROVIDER_DIR

_lock = threading.RLock()


def _path(pid):
    if not isinstance(pid, str) or not re.fullmatch(r"[0-9a-f]{32}", pid):
        raise ValueError("Choose a saved provider.")
    return PROVIDER_DIR / (pid + ".key")


def read(pid):
    try:
        return json.loads(_path(pid).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise ValueError("This provider is unavailable. Open Jarvis → Settings → Brain to add it again.") from None


def summary(row):
    return {k: row[k] for k in ("id", "name", "url", "model")} | {
        "suffix": row["key"][-4:] if len(row["key"]) > 4 else "", "has_key": bool(row["key"])}


def listed():
    rows = []
    for path in sorted(PROVIDER_DIR.glob("*.key")):
        try:
            rows.append(summary(read(path.stem)))
        except (ValueError, KeyError, TypeError):
            continue
    return sorted(rows, key=lambda r: r["name"].casefold())


def save(body):
    name, model, url = (str(body.get(k) or "").strip() for k in ("name", "model", "url"))
    if not name or len(name) > 80 or not model or len(model) > 200:
        raise ValueError("Enter a provider name and the model ID from that provider.")
    try:
        u = urlsplit(url)
        valid = (u.scheme in ("http", "https") and u.hostname and u.port != 0 and u.username is None
                 and not u.query and not u.fragment and not re.search(r"[\\\s\x00-\x1f]", url))
    except ValueError:
        valid = False
    if not valid:
        raise ValueError("Enter an HTTP or HTTPS API base URL without credentials, query, or fragment.")
    url = url.rstrip("/")
    key = str(body.get("key") or "").strip()
    if key and (not key.isascii() or not key.isprintable()):
        raise ValueError("Enter a single-line API key.")
    with _lock:
        pid = body.get("id") or uuid.uuid4().hex
        old = read(pid) if body.get("id") else {}
        if any(r["id"] != pid and r["name"].casefold() == name.casefold() for r in listed()):
            raise ValueError("Choose a different provider name.")
        if old.get("key") and not key and not body.get("clear_key"):
            if url != old["url"]:
                raise ValueError("Enter the key again for the new address, or select Use without a key.")
            key = old["key"]
        row = dict(id=pid, name=name, model=model, url=url, key=key)
        PROVIDER_DIR.mkdir(exist_ok=True)
        path = _path(pid)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(row), encoding="utf-8")
        os.replace(tmp, path)
        return summary(row)


def remove(pid):
    with _lock:
        _path(pid).unlink(missing_ok=True)


def endpoint(row):
    return row["url"] + "/chat/completions"


def headers(row):
    return {"Authorization": "Bearer " + row["key"]} if row["key"] else {}


def http_error(status):
    return {401: "The provider refused the key. Check the key and try again.",
            403: "This key cannot use that model. Check its permissions.",
            404: "Check the API base URL and model ID.",
            429: "The provider reached its request or credit limit."}.get(status,
            f"The provider declined the request (HTTP {status}). Check the model ID and API base URL.")


async def test(pid, client):
    row = read(pid)
    try:
        response = await client.post(endpoint(row), headers=headers(row), json={"model": row["model"],
            "messages": [{"role": "user", "content": "Reply OK"}]})
        if response.status_code != 200:
            raise ValueError(http_error(response.status_code))
        try:
            msg = response.json()["choices"][0]["message"]["content"]
            if not isinstance(msg, str) or not msg.strip():
                raise KeyError
        except (KeyError, IndexError, TypeError, json.JSONDecodeError):
            raise ValueError("The endpoint did not return a chat reply. Check its API base URL.") from None
    except httpx.RequestError:
        raise ValueError("Could not connect. Check the address, certificate and whether the server is running.") from None
    return "OK — the model replied."
