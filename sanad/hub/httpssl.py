"""One TLS context for every httpx client the hub makes (2026-12-09).

Each new httpx client otherwise builds its own context and parses certifi's whole CA bundle: ~150-200 ms on this PC,
on the event loop. /admin's model status (and other polls) made a client every few seconds, so the loop froze ~200 ms
every 10 s and the PC sound streamed to the phone stuttered (loopwatch.py found it). Sharing one context is safe.
"""
import httpx

SSL = httpx.create_ssl_context()
