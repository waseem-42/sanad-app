"""/admin → Jarvis → AI models (2026-12-08, after Mila's AI Models page): the ordered chain of brains with today's
use, Add an API (service list, Load models, Test), the scan for model apps on this PC, and the Kokoro voice grid's
"Hear him", and Talks with: Gemini Live (gemini_live.py, phase 3: on/off, its model, its 30 voices, Hear him on a
Gemini voice). The chain itself and the catalog live in models.py; API keys stay in providers.py's files and are never
sent back to a page (only whether there is one).
"""
import asyncio
import logging

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from jarvis import gemini_live
from jarvis import groq
from jarvis import models
from jarvis import providers
import server as S
from jarvis import tts
from routes.routes_share import check_fields, json_body

log = logging.getLogger("routes_models")
router = APIRouter()


def _row(eid: str, use: dict) -> dict:
    """One model as the page shows it: name, where it runs, today's use, Ready / Rate limited / Failing."""
    b = S.brain
    u = use.get(eid) or {}
    row = {"id": eid, "today": {k: int(u.get(k, 0)) for k in ("requests", "errors", "limited")},
           "status": models.status(eid, use), "cap": 0, "ok": True}
    if eid == "gemma":
        row.update(name=b.local_name() if (b.model or b.local_model) else "Local model", kind="local",
                   where="On this PC · Bionic · free, private", detail=b.local_model or "the first model in Bionic")
    elif eid == "groq":
        row.update(name=groq.name(b.groq_model), kind="cloud", where="Groq · cloud · fast, free plan",
                   detail=b.groq_model, cap=models.GROQ_DAILY, ok=groq.ready())
        if not row["ok"]:
            row["status"] = "No key"
    elif eid == "claude":
        row.update(name="Claude " + str(b.claude.model).title(), kind="cloud",
                   where="Your Claude subscription", detail=b.claude.model)
    else:
        p = next((r for r in providers.listed() if "provider:" + r["id"] == eid), None)
        local = bool(p) and models.is_local(p["url"])
        host = (p["url"].split("//")[-1].split("/")[0] if p else "")
        row.update(name=p["name"] if p else "Removed provider", kind="local" if local else "cloud",
                   where=("On this PC · " if local else "") + host + ("" if local or (p and p["has_key"]) else " · no key"),
                   detail=p["model"] if p else "", ok=bool(p))
    return row


def state() -> dict:
    use = models.today()
    chain = list(S.brain.chain) or [S.brain.engine]
    if chain[0] != S.brain.engine:
        chain = [S.brain.engine] + [e for e in chain if e != S.brain.engine]
    every = list(models.BUILTIN) + ["provider:" + r["id"] for r in providers.listed()]
    return {
        "chain": [_row(e, use) for e in chain],
        "others": [_row(e, use) for e in every if e not in chain],
        "last_resort": {"name": "Claude Haiku", "where": "Your Claude subscription · last resort, one question at a time"},
        "catalog": models.CATALOG,
        "voice": {"engine": tts.config.get("engine"), "voice": tts.config.get("voice"),
                  "speed": tts.config.get("speed"), "voices": [{"id": k, "name": v} for k, v in tts.VOICES.items()]},
        "vision": (S.settings.get("vision") or {}).get("engine") or "claude",
        "gemini": gemini_state(),
    }


def gemini_state() -> dict:
    """Talks with: Gemini Live. Never the key, only whether there is one."""
    c = S.live.cfg()
    return {"ready": gemini_live.ready(), "talk": bool(c.get("talk")), "on": S.live.on(),
            "model": c.get("model"), "voice": c.get("voice"), "error": S.live.last_error,
            "models": [{"id": i, "name": n, "note": d} for i, n, d in gemini_live.MODELS],
            "voices": [{"id": n, "style": s, "who": g} for n, s, g in gemini_live.VOICES]}


@router.get("/api/admin/ai-models")
async def admin_models():
    return state()


async def _save_chain(new: list) -> None:
    models.set_chain(S.settings["brain"], new)
    S.save_settings(S.settings)
    await asyncio.to_thread(S.apply_brain, True)
    await S.ui.push_settings()
    await S.ui.event("brain", f"Brain: {S.brain.engine_label()} first")


@router.post("/api/admin/ai-models/{cmd}")
async def admin_models_cmd(cmd: str, request: Request):
    body = await json_body(request, empty={})
    check_fields(body, id=str, dir=int, chain=list, service=str, url=str, key=str, model=str, name=str,
                 extra=str, voice=str, bionic=bool, engine=str)
    try:
        cur = models.chain(S.settings["brain"])
        eid = str(body.get("id") or "")
        if cmd == "use":                                  # Switch / Use: this one answers first
            await _save_chain([eid] + [e for e in cur if e != eid])
        elif cmd == "add":
            await _save_chain(cur + ([eid] if eid not in cur else []))
        elif cmd == "remove":
            await _save_chain([e for e in cur if e != eid])
        elif cmd == "move":
            i, d = (cur.index(eid) if eid in cur else -1), (1 if int(body.get("dir") or 0) > 0 else -1)
            if 0 <= i and 0 <= i + d < len(cur):
                cur[i], cur[i + d] = cur[i + d], cur[i]
            await _save_chain(cur)
        elif cmd == "order":
            await _save_chain([str(x) for x in body.get("chain") or []])
        elif cmd == "list":                               # Add an API → Load models
            return {"models": await models.list_models(body.get("url", ""), body.get("key", ""))}
        elif cmd == "test":                               # a saved model (id) or the Add an API form
            if eid.startswith("provider:"):
                import httpx
                import httpssl
                async with httpx.AsyncClient(verify=httpssl.SSL, timeout=30, follow_redirects=False) as client:
                    return {"text": await providers.test(eid[9:], client)}
            return {"text": await models.test(body.get("url", ""), body.get("key", ""), body.get("model", ""))}
        elif cmd == "save":                               # Add an API → Add: a provider at the end of the chain
            p = models.save_api(body.get("service", "custom"), body.get("url", ""), body.get("key", ""),
                                body.get("model", ""), body.get("name", ""))
            await _save_chain(cur + (["provider:" + p["id"]] if "provider:" + p["id"] not in cur else []))
            return {**state(), "text": f"Added {p['name']}."}
        elif cmd == "scan":                               # On this PC: model apps answering on this PC
            return {"servers": await models.scan_local(body.get("extra", ""))}
        elif cmd == "uselocal":                           # On this PC → Use: that model answers first
            model = body.get("model", "")
            if body.get("bionic"):
                S.settings["brain"]["local_model"] = model
                S.brain.local_model, S.brain.model = model, None
                await _save_chain(["gemma"] + [e for e in cur if e != "gemma"])
            else:
                p = models.save_api("custom", body.get("url", ""), "", model, f"{model.split('/')[-1]} (this PC)")
                await _save_chain(["provider:" + p["id"]] + [e for e in cur if e != "provider:" + p["id"]])
        elif cmd == "hear":                               # the voice grid's "Hear him": this voice, once
            v = body.get("voice", "")
            if v not in tts.VOICES:
                raise ValueError("Pick one of the voices.")
            await S.ui.speak("Hello, I'm Jarvis. This is how I sound.", kokoro=v)
            return {"ok": True}
        elif cmd == "talk":                               # Talks with: gemini | sanad (+ a Gemini voice / model)
            engine = body.get("engine", "")
            if engine not in ("gemini", "sanad", ""):
                raise ValueError("Talks with is gemini or sanad.")
            if body.get("model") and body["model"] not in gemini_live.MODEL_IDS:
                raise ValueError("Pick one of the Gemini Live models.")
            text = await S.ui.set_talk_with(engine, body.get("voice", ""), body.get("model", ""))
            return {**state(), "text": text}
        elif cmd == "ghear":                              # Hear him on a Gemini voice (cached after the first)
            try:
                pcm = await S.live.preview(body.get("voice", ""))
            except ValueError:
                raise
            except Exception as e:                        # refused key, no network, Google busy
                raise ValueError("Gemini didn't answer: " + str(e)[:160]) from None
            await S.ui.play_pcm(pcm, gemini_live.RATE_OUT)
            return {"ok": True}
        else:
            raise ValueError("Unknown action.")
    except ValueError as exc:
        return JSONResponse({"text": str(exc)}, status_code=400)
    except OSError:
        return JSONResponse({"text": "Could not save this change on the PC. Check folder permissions."}, status_code=500)
    return state()
