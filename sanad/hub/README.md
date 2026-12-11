# Sanad hub (`sanad/hub/`)

The Python program on the PC that does all the work: serves the phone panel, /admin and /pocket, runs Jarvis, talks
to the phone over adb, runs Drive. Python 3.12, a uv project (`pyproject.toml`, `uv.lock`, venv in `.venv/`).
Depth: [`../HANDOFF.md`](../HANDOFF.md). Project map: [`../../docs/PROJECT_MAP.md`](../../docs/PROJECT_MAP.md).

## Run and test
- `powershell -File sanad\dev.ps1 run` (or `uv run python main.py` here): starts the hub in the foreground. Only one hub
  runs per Windows session (`main.py` holds the `Local\Sanad.Hub` mutex): restart the live one from /admin or the tray.
- `dev.ps1 test [pytest args]` = `.venv/Scripts/python.exe -m pytest -q`. `dev.ps1 eval` = `eval_jarvis.py --repeat 3`.
- **Tests never act on the real PC**: `tests/conftest.py` (`no_real_pc`, autouse) fakes every key press, mouse move,
  app open/close, volume, lock and power action. A new real side effect goes through `pc/actions.py` and gets faked there
  (and in `eval_jarvis.sandbox()` if the instant path can reach it).
- **Importing `server.py` is safe** (review step 3.1, 2026-12-10): it opens no log, reads no settings and starts no
  audio or adb (`tests/test_server_import.py`); `settings` holds the defaults until `server.init()` runs. Never call
  `init()` in a test (it opens hub.log; conftest points the data folder at a temp one: `SANAD_DATA_DIR`). Rules the hub checks before the brain live
  in `jarvis/phrases.py`.

## Entry points
- `main.py`: launcher (single-hub mutex, `--wait-port` after a restart), `datadir.migrate()` (runtime state ->
  `sanad/data/`, once, before config is imported), then `server.init()` (logs + the migration's report, settings.json,
  history) and `uvicorn` on `server.app`.
- `server.py`: the core (a map of the file is at its top): settings (`DEFAULT_SETTINGS` = the settings schema),
  `UIHub` (`ui`: broadcasts to the phone and /admin), PC sound (`pc_play`/`pc_stop`), callbacks, `lifespan`,
  middleware (`LanOnly`, `SameOriginOnly`).
- `UIHub`'s methods by area are mixins in `ui/ui_*.py` (review step 3.2, 2026-12-10): `ui_voice.py` (heard -> brain,
  dictation, say / speak, the speech queue), `ui_call.py` (Gemini Live, live calls), `ui_power.py` (confirm-first
  actions, voice shutdown, night, idle dim), `ui_timers.py` (timers, reminders, adhan), `ui_controls.py` (Jarvis's
  tools that change settings), `ui_status.py` (`brain_context`, `status_report`). `server.py` keeps `__init__` and
  the broadcast core. Every background loop (`*_loop`) is in `ui/loops.py`, started by `lifespan`.
- Route modules, the `ui_*.py` mixins and `loops.py` reach the core as `S.<name>` (`import server as S`) at call
  time, never a copy: tests patch `server.X` and the moved code sees it.

## Modules by area
Entry points and the core stay flat in `sanad/hub/`; everything else is in a package by area (review step 3.4a,
2026-12-10; module names unchanged). Import a module as `from jarvis import brain`, `from drive import drive`,
`from pc import actions` (the same local name as before, so tests and `eval_jarvis.sandbox()` patch `brain.X`,
`drive.X`, `actions.X` on the module object as always). Tests that read source files use `conftest.HUB_CODE` /
`hub_file("brain.py")`, never `HUB.glob("*.py")` (that misses the packages). Runtime data is not here: see "State files".

**Flat: entry points and core**
| Module | What |
|---|---|
| `main.py` | launcher (above); Windows autostart and /admin → Restart run it by path |
| `server.py` | core (above) |
| `config.py` | ports, URLs, Claude profiles and **every runtime file path** ("runtime files", all in `DATA_DIR`) |
| `datadir.py` | `sanad/data/`: DATA_DIR, ITEMS (every runtime item), `path()` (the old place while an item is only there), `migrate()` (rename only, never overwrite, stops at a failure) |
| `background.py` | `spawn(coro, name)`: every fire-and-forget task (kept until it ends, a failure logged by name) |
| `loopwatch.py` / `httpssl.py` / `secret_file.py` | event-loop stall watchdog / one TLS context for every httpx client / DPAPI-encrypted key files |
| `eval_jarvis.py` | offline eval: does the local model pick the right tool? (`dev.ps1 eval`) |
| `make_exe.py` | builds `.venv/Scripts/Sanad.exe` (one "Sanad" process in Task Manager) |
| `brand.py` | draws the Cloud; `python brand.py` writes `../web/brand/` |
| `github_sync.py` / `public_repo.py` / `token_report.py` | Sanad's own GitHub repo (upload / update) / the public copy / where Claude Code's tokens go |
| `agent_bridge.py` | stdio bridge for AI agents' hooks + MCP: **run by path** from the hooks `agent_registry` installs, so it stays here |
| `setup_guide.py` / `updates.py` | Home → Setup checklist / updates for installed copies |

**`ui/`: server.py's parts**
| Module | What |
|---|---|
| `ui_voice.py`, `ui_call.py`, `ui_power.py`, `ui_timers.py`, `ui_controls.py`, `ui_status.py` | `UIHub` by area (mixins, above) |
| `loops.py` | the background loops (`*_loop`), started by `server.lifespan` |

**`routes/`: HTTP and WebSocket endpoints** (each reaches the core as `S.<name>`)
| Module | What |
|---|---|
| `routes_phone.py` | phone endpoints: buttons, state, `/ws/ui`, `/ws/mic`, `/ws/mic-webm`, `/ws/cam`, `run_command` |
| `routes_admin.py` | /admin endpoints: config, settings, prayer, voices, commands, memory, apps, phone, brain, system/skills/graph, restart |
| `routes_net.py` | /admin → Network (router, blocked sites, ports) and Drive |
| `routes_share.py` | Share shelf (`/api/share*`, `/api/share/hello`, `/pocket.apk`) |
| `routes_models.py` | Jarvis → AI models (`/api/admin/ai-models*`) |
| `routes_chat.py` | Sanad Pocket → Jarvis tab (`/api/pocket/chat*`) |
| `routes_remote.py` | Sanad Remote (`/remote`, `/api/remote/*`, `/ws/remote`) + /admin → PC → Remote (`/api/admin/remote*`) |

**`jarvis/`: brain, voice, skills, memory**
| Module | What |
|---|---|
| `skills.py` | **everything Jarvis can do**: `SKILLS` (tools) + `KNOWLEDGE` (his manual). New feature = add it here |
| `brain.py` | class Brain: prompt building, Claude, fallbacks, `handle` (the route). Map of all parts at its top |
| `brain_tools.py` | `call_tool`: the handler of every tool the AI picks (new skill = handler here) |
| `brain_local.py` | local model (Bionic) + Groq rounds, the tool loop `_ask_lmstudio` |
| `brain_screen.py` | screen, clipboard, mouse (`look_at_screen`, `click_on_screen`) |
| `brain_quick.py` | `quick`: the instant path (no AI) |
| `brain_words.py` / `brain_reply.py` | constants, regexes, `SYSTEM`, `MISHEARD` / answer clean-up (`tighten`) |
| `models.py` | the ordered chain of brains (#1 answers, the next when it can't), today's use per model, Add an API, the scan for model apps |
| `providers.py` | user-configured chat providers (each key bound to one endpoint) |
| `claude_live.py` | the kept-open `claude -p` process (brain and "eyes") |
| `groq.py` | Groq models, key (`sanad/data/groq.key`), busy timers |
| `gemini_live.py` | Talks with: Gemini Live (speech to speech, all his tools), falls back to the chain + Kokoro; `LiveCall` = "Hey Jarvis, live" |
| `pocket_chat.py` | Sanad Pocket → Jarvis tab: typed chat with any model |
| `voice.py` | wake word, VAD, Whisper |
| `tts.py` | Kokoro / Piper voices, loudness, sentence splitting |
| `pcmic.py` / `mic_decoder.py` | PC microphone / phone mic webm → PCM |
| `phrases.py` | rules before the brain (yes/no, allow/deny, repeat, speaker, PC sound, typing mode) |
| `screen.py` | screenshots only when asked (regions, pointer, kept copies for /admin) |
| `assist.py` | calculate, clipboard |
| `commands.py` | step helpers for a button's "Several steps" (My commands itself was deleted 2026-12-08) |
| `me.py` / `learn.py` / `journal.py` | the Me folder (`sanad/data/me/`): what Jarvis knows about the user, the free scan of projects + AI skills, prompt block, recall, the Brain galaxy's data / facts Jarvis learns (Keep / Skip) / the diary of conversations |
| `github_account.py` | your GitHub account in the Brain: token (DPAPI-encrypted), status / disconnect, repos → `sanad/data/me/github.md` (not `github_sync.py`) |
| `tasklist.py` / `reminders.py` | voice task list / reminders at a clock time |
| `prayer.py` / `weather.py` | prayer times (offline, Umm al-Qura) / weather (Open-Meteo, cached) |

**`aitools/`: the AI tools on this PC**
| Module | What |
|---|---|
| `agents.py` / `agent_runner.py` | AI session status from hooks / `ask_agent` |
| `agent_registry.py` | finds coding agents, installs the hooks that run `agent_bridge.py` |
| `approvals.py` / `quota.py` | Claude Code Allow/Deny prompts + Always-allow rules / AI usage (Claude profiles, Codex) |
| `aidetect.py` | Check for AI: which AI tools are on this PC + signed in; feeds Usage and AI Sessions (one CATALOG entry per AI) |
| `aialerts.py` | phone notifications when an AI needs the user |
| `aiskills.py` | the user's SKILL.md library |
| `workspace.py` | read-only inventory: AI agents in Home → Setup, MCP for Jarvis |

**`phone/`: phone link and device**
| Module | What |
|---|---|
| `adb_link.py` | `adb reverse` keep-alive, Wi-Fi adb fallback |
| `kiosk.py` | opens the panel in Chrome, fullscreen, rotation, keep awake, sleep/wake |
| `device.py` | which phone is plugged in (`device.current()`), prepares a new one |
| `phone.py` | battery/ACC, storage, RAM, screenshot, brightness for /admin → Phone |
| `webcam.py` | phone camera → OBS Virtual Camera |
| `pcaudio.py` | PC sound → the phone's speaker |
| `night.py` / `power.py` | night mode / follow the PC's shutdown, sleep and resume |

**`drive/`: Drive and Share**
| Module | What |
|---|---|
| `drive.py` | Drive public face: paths, shared state, re-exports (map at its top); `drive.X` reaches every part (`from drive import drive`) |
| `drive_pin.py` / `drive_links.py` / `drive_requests.py` / `drive_trash.py` / `drive_photos.py` | passwords / links / upload requests + shared folders / trash / thumbnails + same files (review step 3.3; import `drive`, not these) |
| `drive_routes.py` / `drive_server.py` / `drive_phone.py` | the public /d/ + /u/ routes (build_app) / ShareServer + HttpFront / background copies to the phone |
| `drive_media.py` / `zipstream.py` | thumbnails, dates, same-file hashes / folder .zip while it downloads |
| `phonestore.py` | Drive files on the phone's storage + memory card |
| `tls_ip.py` | Let's Encrypt certificate for the public IP |
| `share.py` | the Share shelf (PC ↔ Pocket) |

**`pc/`: PC control and info**
| Module | What |
|---|---|
| `actions.py` | **the only place that touches the PC**: open/close apps, keys, typing, mouse, volume, lock, app index |
| `deck.py` | buttons: folders, steps, two states, long press, live label values (buttons.json schema at its top) |
| `media.py` / `onair.py` / `discordmute.py` | now playing / mic or camera in use / Discord mute state |
| `pcstats.py` | CPU, RAM, GPU |
| `pctools.py` | /admin → PC → System tools: apps grouped (End task / priority), "why is it slow", cleanup, big files, phone panel alerts |
| `soundboard.py` / `krisp.py` | Safi's sounds → Discord / Krisp on/off |
| `remote_view.py` | Sanad Remote: the screen as JPEG frames (only during a session), mouse / keys from the page, sign-in (password `sanad/data/remote.key` → device cookie, sha256 kept), sessions |
| `tray.py` / `traymenu.py` | the cloud in the Windows tray (moods, menu, notifications, opens the Windows app) / its dark menu |

**`net/`: network**
| Module | What |
|---|---|
| `lan.py` | this PC's home network (gateway, /24 prefix) found at run time |
| `router.py` | Wi-Fi device blocking on the stc router |
| `sitefilter.py` | blocked websites (router parental control) |
| `ports.py` | UPnP port forwards + Windows Firewall |
| `tailnet.py` | Tailscale members (who may reach the hub from outside) |

**Schedules** (loops in `ui/loops.py`, started by `server.lifespan`): `jarvis/prayer.py` + `prayer_loop`,
`jarvis/reminders.py` + `reminders_loop`, `phone/night.py` + `night_loop`, `jarvis/weather.py` (cached lookups),
`learn_loop`, `deck_loop`, `screen_keep_loop`, `mic_watch_loop`, `idle_unload_loop`, `pc_stats_loop`, `onair_loop`,
`discord_loop`.

## State files
Every file and folder the hub reads or writes is listed in `config.py` under "runtime files": all in `sanad/data/`
(`DATA_DIR`, gitignored; since 2026-12-10). A new one also goes in `datadir.ITEMS` (`tests/test_datadir.py` checks), so
an existing install moves it. The tests run with `SANAD_DATA_DIR` = an empty temp folder (conftest).
Modules keep their own names for them (`memory.FILE`, `share.SHARE_DIR`, `device.PROFILE_FILE`...) because tests point
those at temp folders. None of it is in git (settings.json, buttons.json and ports.json were until 2026-12-10;
a fresh install gets `DEFAULT_SETTINGS` and `starter_buttons.json`); keys and personal state must stay out.
