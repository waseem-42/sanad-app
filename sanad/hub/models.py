"""AI models (2026-12-08, after Mila's AI Models page, github.com/Faris372/Mila, CC BY-NC 4.0, FatihMakes; no Mila
code copied): Jarvis's ORDERED chain of brains, how much each was used today, Mila's "Add an API" service list and
the scan for model apps running on this PC.

settings.brain.chain = ["gemma", "groq", "claude", "provider:<id>", ...]: #1 answers; when it's down, out of its
limit or fails, the next one does (brain.Brain._handle). After the chain, one-shot Claude Haiku is the last resort.
settings.brain.engine is always chain[0] (older code and the Pocket picker read it).
  gemma          the local model in Bionic (LM Studio, config.LMSTUDIO_URL)
  groq           Groq's cloud (sanad/groq.key)
  claude         the user's Claude subscription (kept-open CLI)
  provider:<id>  a saved OpenAI-compatible API (providers.py: "Add an API" and local apps found by the scan)
Today's use (requests / errors / rate limited) per chain entry: config.MODEL_USAGE_FILE, the last USAGE_DAYS days.
"""
import asyncio
import json
import logging
import threading
import time
from urllib.parse import urlsplit

import config
import providers

log = logging.getLogger("models")

BUILTIN = ("gemma", "groq", "claude")
USAGE_FILE = config.MODEL_USAGE_FILE
USAGE_DAYS = 7
GROQ_DAILY = 1000            # Groq's free plan: ~1,000 requests a day per model (the bar on the Helpers row)

# Mila's service list (shaped for a person: label + a note). url = the OpenAI-compatible base address.
CATALOG = [
    {"id": "ollama", "label": "Ollama", "note": "on this PC · free", "local": True, "url": "http://127.0.0.1:11434/v1"},
    {"id": "lmstudio", "label": "LM Studio", "note": "on this PC · free", "local": True, "url": "http://127.0.0.1:1234/v1"},
    {"id": "llamacpp", "label": "llama.cpp", "note": "on this PC · free", "local": True, "url": "http://127.0.0.1:8080/v1"},
    {"id": "vllm", "label": "vLLM", "note": "on this PC · free", "local": True, "url": "http://127.0.0.1:8000/v1"},
    {"id": "jan", "label": "Jan", "note": "on this PC · free", "local": True, "url": "http://127.0.0.1:1337/v1"},
    {"id": "gemini", "label": "Google Gemini", "note": "cloud · free tier", "local": False,
     "url": "https://generativelanguage.googleapis.com/v1beta/openai", "model": "gemini-2.5-flash"},
    {"id": "openai", "label": "OpenAI", "note": "cloud · needs a key", "local": False, "url": "https://api.openai.com/v1"},
    {"id": "openrouter", "label": "OpenRouter", "note": "cloud · many models behind one key", "local": False,
     "url": "https://openrouter.ai/api/v1"},
    {"id": "deepseek", "label": "DeepSeek", "note": "cloud · needs a key", "local": False, "url": "https://api.deepseek.com/v1"},
    {"id": "mistral", "label": "Mistral", "note": "cloud · needs a key", "local": False, "url": "https://api.mistral.ai/v1"},
    {"id": "xai", "label": "xAI (Grok)", "note": "cloud · needs a key", "local": False, "url": "https://api.x.ai/v1"},
    {"id": "together", "label": "Together", "note": "cloud · needs a key", "local": False, "url": "https://api.together.xyz/v1"},
    {"id": "cerebras", "label": "Cerebras", "note": "cloud · needs a key", "local": False, "url": "https://api.cerebras.ai/v1"},
    {"id": "minimax", "label": "MiniMax", "note": "cloud · needs a key", "local": False, "url": "https://api.minimax.io/v1"},
    {"id": "custom", "label": "Something else", "note": "type the address yourself", "local": None, "url": ""},
]


def normalise(url: str) -> str:
    """What people paste -> a base address that works: a scheme added, localhost -> 127.0.0.1 (Windows resolves it
    to ::1 first and most model apps listen on IPv4 only), /v1 added only when there is no path at all."""
    url = (url or "").strip().rstrip("/")
    if not url:
        return ""
    if "://" not in url:
        url = "http://" + url
    scheme, _, rest = url.partition("://")
    host, slash, path = rest.partition("/")
    if host.split(":")[0].lower() == "localhost":
        port = host.partition(":")[2]
        host = "127.0.0.1" + (f":{port}" if port else "")
    url = f"{scheme}://{host}{slash}{path}".rstrip("/")
    return url if path else url + "/v1"


def is_local(url: str) -> bool:
    try:
        return (urlsplit(url).hostname or "") in ("127.0.0.1", "localhost", "::1")
    except ValueError:
        return False


# ------------------------------------------------------------ the chain
def _valid(eid: str, ids: set[str]) -> bool:
    return eid in BUILTIN or (eid.startswith("provider:") and eid[9:] in ids)


def chain(brain_settings: dict) -> list[str]:
    """The order Jarvis tries his brains in. Never empty. No saved chain (settings before 2026-12-08) = the old
    behaviour: the picked engine, then the local model, then Claude."""
    ids = {r["id"] for r in providers.listed()}
    saved = brain_settings.get("chain")
    if not isinstance(saved, list) or not saved:
        saved = [brain_settings.get("engine") or "gemma", "gemma", "claude"]
    out = []
    for e in saved:
        e = str(e)
        if _valid(e, ids) and e not in out:
            out.append(e)
    return out or ["gemma", "claude"]


def set_chain(brain_settings: dict, new: list) -> list[str]:
    """Save a new order (unknown / duplicate entries dropped). engine = #1. Returns the saved chain."""
    ids = {r["id"] for r in providers.listed()}
    out = []
    for e in new or []:
        e = str(e)
        if _valid(e, ids) and e not in out:
            out.append(e)
    if not out:
        raise ValueError("Keep at least one model in the list.")
    brain_settings["chain"] = out
    brain_settings["engine"] = out[0]
    return out


def put_first(brain_settings: dict, eid: str) -> list[str]:
    """Voice "switch to Groq" / the Use and Switch buttons: eid becomes #1, the rest keep their order."""
    return set_chain(brain_settings, [eid] + [e for e in chain(brain_settings) if e != eid])


def drop(brain_settings: dict, eid: str) -> list[str]:
    left = [e for e in chain(brain_settings) if e != eid]
    if not left:
        raise ValueError("Keep at least one model in the list.")
    return set_chain(brain_settings, left)


def add(brain_settings: dict, eid: str) -> list[str]:
    cur = chain(brain_settings)
    return cur if eid in cur else set_chain(brain_settings, cur + [eid])


# ------------------------------------------------------------ today's use
_lock = threading.Lock()
_usage: dict | None = None


def _load() -> dict:
    global _usage
    if _usage is None:
        try:
            _usage = json.loads(USAGE_FILE.read_text(encoding="utf-8"))
            if not isinstance(_usage, dict):
                _usage = {}
        except (OSError, ValueError):
            _usage = {}
    return _usage


def note(eid: str, result: str = "ok") -> None:
    """One request to a chain entry: result ok | error | limited. Never raises (an answer must not fail on this)."""
    if result not in ("ok", "error", "limited"):
        result = "error"
    day = time.strftime("%Y-%m-%d")
    try:
        with _lock:
            u = _load()
            row = u.setdefault(day, {}).setdefault(eid, {"requests": 0, "errors": 0, "limited": 0, "last": 0})
            row["requests"] += 1
            if result != "ok":
                row["errors" if result == "error" else "limited"] += 1
            row["last"] = round(time.time())
            row["state"] = result
            for old in sorted(u)[:-USAGE_DAYS]:
                u.pop(old, None)
            USAGE_FILE.parent.mkdir(parents=True, exist_ok=True)
            tmp = USAGE_FILE.with_suffix(".tmp")
            tmp.write_text(json.dumps(u), encoding="utf-8")
            tmp.replace(USAGE_FILE)
    except OSError as e:
        log.info("couldn't save model use: %s", e)


def today() -> dict:
    with _lock:
        return dict(_load().get(time.strftime("%Y-%m-%d"), {}))


def status(eid: str, use: dict | None = None) -> str:
    """Ready | Rate limited | Failing: from the LAST request today (a model that hit a limit at 9:00 and answered at
    9:05 is Ready again)."""
    row = (use if use is not None else today()).get(eid) or {}
    return {"limited": "Rate limited", "error": "Failing"}.get(row.get("state"), "Ready")


# ------------------------------------------------------------ talking to an API (Load models / Test / the scan)
def _client(timeout: float):
    import httpx
    import httpssl
    return httpx.AsyncClient(verify=httpssl.SSL, timeout=timeout, follow_redirects=False)


def _check_url(url: str) -> str:
    url = normalise(url)
    try:
        u = urlsplit(url)
        ok = u.scheme in ("http", "https") and u.hostname and u.username is None and not u.query
    except ValueError:
        ok = False
    if not ok:
        raise ValueError("Write the service's address (https://…/v1).")
    return url


async def list_models(url: str, key: str = "", timeout: float = 15.0) -> list[str]:
    """The model names an OpenAI-compatible service offers (GET /models). Embedding models left out."""
    url = _check_url(url)
    import httpx
    import httpssl
    try:
        async with _client(timeout) as c:
            r = await c.get(url + "/models", headers={"Authorization": "Bearer " + key} if key else {})
    except httpx.RequestError:
        raise ValueError("Could not reach that address. Is the service running and the address right?") from None
    if r.status_code != 200:
        raise ValueError(providers.http_error(r.status_code))
    try:
        d = r.json()
        rows = d.get("data") or d.get("models") or []
    except (ValueError, AttributeError):
        raise ValueError("The address answered, but not like an AI service. Check it ends in /v1.") from None
    names = sorted({str(m.get("id") or m.get("name") or "") for m in rows if isinstance(m, dict)} - {""})
    return [n for n in names if "embed" not in n.lower()]


async def test(url: str, key: str, model: str) -> str:
    """One tiny chat request. Returns the sentence for /admin; raises ValueError with what to fix."""
    url = _check_url(url)
    if not model:
        raise ValueError("Pick a model first.")
    import httpx
    import httpssl
    t0 = time.time()
    try:
        async with _client(30) as c:
            r = await c.post(url + "/chat/completions", headers={"Authorization": "Bearer " + key} if key else {},
                             json={"model": model, "max_tokens": 12,
                                   "messages": [{"role": "user", "content": "Reply with the word OK."}]})
    except httpx.RequestError:
        raise ValueError("Could not reach that address. Is the service running and the address right?") from None
    if r.status_code != 200:
        raise ValueError(providers.http_error(r.status_code))
    try:
        txt = str(r.json()["choices"][0]["message"].get("content") or "").strip()
    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
        raise ValueError("It answered, but not with a chat reply. Check the address and model.") from None
    return f"Works: it answered “{txt[:30] or '(empty)'}” in {time.time() - t0:.1f} s."


async def scan_local(extra: str = "") -> list[dict]:
    """Model apps running on this PC (Mila's "Local model"): each answering address with its models. Bionic (the
    local brain, config.LMSTUDIO_URL) comes first and is marked bionic=True."""
    servers = [{"id": "bionic", "label": "Bionic (Jarvis's local model)", "url": normalise(config.LMSTUDIO_URL),
                "bionic": True}]
    servers += [{"id": e["id"], "label": e["label"], "url": e["url"]} for e in CATALOG if e["local"] is True]
    if extra.strip():
        servers.insert(0, {"id": "custom", "label": "Your address", "url": _check_url(extra)})
    seen, uniq = set(), []
    for s in servers:
        if s["url"] not in seen:
            seen.add(s["url"])
            uniq.append(s)

    async def probe(s):
        try:
            return {**s, "bionic": bool(s.get("bionic")), "models": await list_models(s["url"], timeout=1.5)}
        except Exception:
            return None
    found = await asyncio.gather(*(probe(s) for s in uniq))
    return [f for f in found if f]


def save_api(service: str, url: str, key: str, model: str, name: str = "") -> dict:
    """Add an API: a provider record (providers.py: the key stays in sanad/providers/<id>.key, never in settings or
    pages). The same address + model again = that record (its key updated), not a second one."""
    entry = next((e for e in CATALOG if e["id"] == service), CATALOG[-1])
    url = _check_url(url or entry["url"])
    model = (model or "").strip()
    if not model:
        raise ValueError("Pick or type a model.")
    old = next((r for r in providers.listed() if r["url"] == url and r["model"] == model), None)
    if not key and not is_local(url) and entry["local"] is not True and not (old and old["has_key"]):
        raise ValueError("Paste the API key.")      # an empty key on a saved one keeps its key
    short = model.split("/")[-1]
    label = name.strip() or (f"{entry['label']} {short}" if entry["id"] != "custom" else short)
    if old is None:
        base, n = label[:70], 2
        names = {r["name"].casefold() for r in providers.listed()}
        while label.casefold() in names:
            label, n = f"{base} {n}", n + 1
    body = {"name": old["name"] if old else label, "url": url, "model": model, "key": key}
    if old:
        body["id"] = old["id"]
    return providers.save(body)
