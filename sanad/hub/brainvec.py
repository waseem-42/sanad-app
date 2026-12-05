"""The Brain's sense of meaning (2026-12-05): embeddings of every Brain entry, so "tell me about my mic app" finds
Safi and "what programming languages do I know" finds the C++ course, even with no shared word.

Bionic (LM Studio) ships an embedding model (nomic-embed-text v1.5, ~140 MB, ~7 ms a question once loaded). Each
entry's vector is kept in memory_vectors.json (gitignored, rebuilt by itself when entries change or the model does),
so a question costs one small embedding. memory.rank() mixes these scores with its word matching.

Never needed: with Bionic closed (cloud-only use), no embedding model, or any error, every call returns None and the
Brain matches words only. It never starts Bionic, and a question never waits for the model to load (that happens
in the background, once). The user can turn it off: settings.memory.semantic = False.
Tests fake `_post` / `_models` (conftest): never the real Bionic.
"""
import asyncio
import hashlib
import json
import logging
import socket
import time

import httpx

from config import LMSTUDIO_URL, MEMORY_VECTORS_FILE

log = logging.getLogger("brainvec")

FILE = MEMORY_VECTORS_FILE
BATCH = 32
QUERY_TIMEOUT = 1.5         # a question never waits longer than this for its meaning
MODEL_TTL = 60              # how long "which embedding model is loaded" is believed
_lock = asyncio.Lock()
_cache: dict = {"model": None, "ts": 0.0, "loaded": False}
_index: dict | None = None  # {"model": id, "items": {entry id: {"h": hash, "v": [floats]}}}
_warming: asyncio.Task | None = None
_get_settings = None        # callable -> settings (server sets it)
last: dict = {"state": "off", "why": "", "ts": 0.0}     # for /admin → Brain ("Meaning search: on, nomic")


def configure(get_settings) -> None:
    global _get_settings
    _get_settings = get_settings


def enabled() -> bool:
    try:
        return (_get_settings() if _get_settings else {}).get("memory", {}).get("semantic", True) is not False
    except Exception:
        return True


def _port_open() -> bool:
    host, _, port = LMSTUDIO_URL.split("//")[-1].partition(":")
    try:
        socket.create_connection((host, int(port or 80)), timeout=0.3).close()
        return True
    except OSError:
        return False


async def _models() -> list[dict]:
    """Bionic's models: [{key, type, loaded}] ([] when it's closed)."""
    if not await asyncio.to_thread(_port_open):
        return []
    async with httpx.AsyncClient(timeout=3) as client:
        r = await client.get(f"{LMSTUDIO_URL}/api/v1/models")
        r.raise_for_status()
    return [{"key": m.get("key") or "", "type": m.get("type") or "", "loaded": bool(m.get("loaded_instances"))}
            for m in r.json().get("models", [])]


async def _post(model: str, texts: list[str], timeout: float) -> list[list[float]]:
    async with httpx.AsyncClient(timeout=timeout) as client:
        r = await client.post(f"{LMSTUDIO_URL}/v1/embeddings", json={"model": model, "input": texts})
        r.raise_for_status()
    data = sorted(r.json()["data"], key=lambda d: d.get("index", 0))
    return [d["embedding"] for d in data]


async def model() -> tuple[str | None, bool]:
    """(embedding model key, loaded now) or (None, False). Cached for a minute."""
    if time.time() - _cache["ts"] < MODEL_TTL:
        return _cache["model"], _cache["loaded"]
    try:
        ms = [m for m in await _models() if m["type"].startswith("embed") or "embed" in m["key"].lower()]
    except Exception as e:
        log.debug("embedding models unknown: %s", e)
        ms = []
    best = sorted(ms, key=lambda m: (not m["loaded"], "nomic" not in m["key"].lower()))
    _cache.update(model=best[0]["key"] if best else None, loaded=bool(best and best[0]["loaded"]), ts=time.time())
    return _cache["model"], _cache["loaded"]


def _prefix(mid: str, kind: str) -> str:
    return (("search_query: " if kind == "q" else "search_document: ") if "nomic" in mid.lower() else "")


def doc_text(f: dict, label: str = "") -> str:
    return " ".join(x for x in (label + ":" if label else "", f.get("title") or "", f.get("text") or "") if x)[:1200]


def _hash(s: str) -> str:
    return hashlib.sha1(s.encode("utf-8", "replace")).hexdigest()[:12]


def _load() -> dict:
    global _index
    if _index is None:
        try:
            _index = json.loads(FILE.read_text(encoding="utf-8"))
            assert isinstance(_index.get("items"), dict)
        except Exception:
            _index = {"model": "", "items": {}}
    return _index


def _save(idx: dict) -> None:
    try:
        tmp = FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(idx, separators=(",", ":")), encoding="utf-8")
        tmp.replace(FILE)
    except OSError as e:
        log.info("couldn't save the meaning index: %s", e)


async def sync(facts: list[dict], labels: dict[str, str], timeout: float = 60) -> bool:
    """Embed the entries that are new or changed; drop the gone ones. True = the index matches the Brain now."""
    mid, _loaded = await model()
    if not mid:
        return False
    async with _lock:
        idx = _load()
        if idx.get("model") != mid:
            idx.update(model=mid, items={})
        want = {f["id"]: doc_text(f, labels.get(f["kind"], "")) for f in facts}
        todo = [(i, t) for i, t in want.items() if idx["items"].get(i, {}).get("h") != _hash(t)]
        changed = bool(todo) or bool(set(idx["items"]) - set(want))
        for i in [i for i in idx["items"] if i not in want]:
            del idx["items"][i]
        try:
            for n in range(0, len(todo), BATCH):
                part = todo[n:n + BATCH]
                vecs = await _post(mid, [_prefix(mid, "d") + t for _i, t in part], timeout)
                for (i, t), v in zip(part, vecs):
                    idx["items"][i] = {"h": _hash(t), "v": [round(x, 5) for x in v]}
        except Exception as e:
            log.info("meaning index: embedding failed (%s); words only for now", e)
            if changed:
                _save(idx)
            return False
        if changed:
            _save(idx)
            log.info("meaning index: %d entries embedded with %s", len(todo), mid)
        return True


def _cos(a: list[float], b: list[float]) -> float:
    num = sum(x * y for x, y in zip(a, b))
    den = (sum(x * x for x in a) * sum(y * y for y in b)) ** 0.5
    return num / den if den else 0.0


def warm(facts: list[dict], labels: dict[str, str]) -> None:
    """Load the model / embed the entries in the background (never during a question)."""
    global _warming
    if _warming and not _warming.done():
        return
    try:
        _warming = asyncio.get_running_loop().create_task(sync(facts, labels))
    except RuntimeError:
        pass


async def scores(query: str, facts: list[dict], labels: dict[str, str],
                 timeout: float = QUERY_TIMEOUT) -> dict[str, float] | None:
    """entry id -> cosine with the question; None = words only this time (off, no model, not loaded yet, slow)."""
    if not enabled() or not facts or not (query or "").strip():
        last.update(state="off" if not enabled() else last["state"])
        return None
    try:
        mid, loaded = await model()
        if not mid:
            last.update(state="none", why="no embedding model in Bionic (or Bionic is closed)", ts=time.time())
            return None
        idx = _load()
        stale = idx.get("model") != mid or any(
            idx["items"].get(f["id"], {}).get("h") != _hash(doc_text(f, labels.get(f["kind"], ""))) for f in facts)
        if not loaded or stale:
            warm(facts, labels)                 # next question has it; this one uses what's there
        if not loaded or idx.get("model") != mid:
            last.update(state="warming", why=f"loading {mid}", ts=time.time())
            return None
        import memory                           # here: memory doesn't import brainvec, no cycle either way
        qv = (await asyncio.wait_for(_post(mid, [_prefix(mid, "q") + memory.core_query(query)[:500]], timeout),
                                     timeout))[0]
        out = {f["id"]: _cos(qv, idx["items"][f["id"]]["v"]) for f in facts if f["id"] in idx["items"]}
        last.update(state="on", why=mid, ts=time.time())
        return out or None
    except Exception as e:
        _cache["ts"] = 0.0                      # look for the model again next time
        last.update(state="error", why=str(e)[:120], ts=time.time())
        log.debug("meaning scores failed: %s", e)
        return None


def status() -> dict:
    idx = _load()
    return {"enabled": enabled(), "state": last["state"], "why": last["why"], "model": idx.get("model") or "",
            "entries": len(idx.get("items") or {})}
