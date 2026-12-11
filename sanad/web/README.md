# Sanad web pages (`sanad/web/`)

Every page Sanad shows. The hub serves this folder as static files (`app.mount("/", StaticFiles(...))` at the end of
`hub/server.py`); `/` (the phone panel), `/admin` and `/pocket` have their own routes. No build step: edit and reload.
Depth: [`../HANDOFF.md`](../HANDOFF.md) ("Rules for UI work"). Project map: [`../../docs/PROJECT_MAP.md`](../../docs/PROJECT_MAP.md).

## Which page is which
| URL | Who sees it | Files |
|---|---|---|
| `/` | the phone panel on the Galaxy J6 | `index.html`, `app.js`, `style.css`, `icons.js`, `manifest.json` |
| `/admin` | the PC (browser or the Windows app), home devices, Tailscale | `admin.html` (markup only) + `admin/` (below), `admin.webmanifest` |
| `/pocket` | the S22 (Sanad Pocket app or Chrome) | `pocket.html`, `pocket.css`, `pocket.js`, `pocket-net.js` (Network tab), `pocket-chat.js` (Jarvis tab), `pocket.webmanifest` |
| `/remote` | Sanad Remote: Pocket's Remote tab, a laptop's browser (signed in with the remote password) | `remote.html`, `remote.css`, `remote.js` (plain ES2017) |
| `/d/…`, `/u/…` on :8770 | anyone with a Drive link (the internet) | `drive_upload.html` (one file, ES5; served by `hub/drive/drive_routes.py`) |

Shared by all: `theme.css` (fonts, corner radius and motion tokens; no colours), `fonts/` (local woff2, OFL),
`brand/` (icons and the Cloud, written by `python hub/brand.py`; don't edit by hand), `icons.js` (button icons +
`SANAD_LAYOUT`, the tile grid used by the panel and the /admin preview). `gifs/` = screensaver media uploaded from /admin.

## Rules
- **The phone panel stays plain ES2017** in an IIFE: no `?.`, `??`, modules or build step, so the A7's Chrome 64 would
  still work. `tests/test_source.py` checks `app.js` and `icons.js`; `pocket.js` keeps to ES2017 too (by hand).
  /admin runs on the PC: modern JS is fine.
- **Never re-theme colours** without asking the user (Sanad Blue). Each page's look ends with a "taste" block and a
  "Mila look" block (end of `admin/mila.css`, `style.css`, `pocket.css`, `drive_upload.html`).
- AMOLED burn-in: black backgrounds, nothing bright and static, layouts drift, idle → dim. No vibration.
- /admin never uses `alert` / `confirm` / `prompt`: use `confirmDialog(msg, {title, ok, cancel, danger})` and `toast()`.
- A new browser caller of the hub must be same-origin (`SameOriginOnly`). The Drive server only serves `/theme.css`,
  three fonts and a few `brand/` icons (whitelist in `drive.build_app`, `tests/test_drive_theme.py`).

## /admin: files and what each owns
Classic scripts, loaded in this order by `admin.html`; they share one global scope, so later files may use what
earlier ones declare. Each page is a `<section id="tab-<name>">` in `admin.html`; the sidebar has 7 sections
(`GROUP` in `01-core.js`): Home, Buttons, Jarvis, Brain, Phone, Files and PC. Developer pages (`data-adv` in `#subnav`: Skills,
Logs) wait behind a **More** chip in the tab row. The top bar shows one connection summary (`#p-sum`);
the six detail pills open on click. Design tokens and components: `docs/DESIGN_SYSTEM.md`.

| File | Owns |
|---|---|
| `../icons.js` | button icons, `SANAD_LAYOUT` |
| `01-core.js` | helpers (`$`, `api()`, `toast()`), `confirmDialog`, tabs + sections (`GROUP`, `markTab`, `show`), the live link `/ws/admin`, connection bar `#conn`, status pills (`renderPills`) |
| `02-overview.js` | Home: overview, activity feed, health, phone info card |
| `22-home.js` | Home: icons, clock (rolling seconds, prayer bar), Ask bar, Jarvis card (face, state, chat bubbles `homeBubble*`) |
| `03-buttons.js` | Buttons: the deck editor |
| `04-voice.js` | Jarvis → Chat's status, and Settings: voice output, listening, mic, typing |
| `20-models.js` + `models.css` | Jarvis: the header (thinks with, Switch, Hear him) and Settings → Brain (Talks with, the model chain, Add an API, local scan) and voice cards (after Mila) |
| `pocket.js` `?embed=pc` | /admin → Jarvis's chat: Sanad Pocket's chat page in an iframe, only the chat, list pinned on the left when wide |
| `23-jarvis.js` + `jarvis.css` | Jarvis (2026-12-08, user's Q&A): pills Chat | Settings; Settings (`#jsettings`) = Brain · Voice · Hearing · Words; old `#models` / `#apps` links open it |
| `05-prayer.js` | Phone → Prayer |
| `06-apps.js` | Jarvis → Settings → Words: fix misheard words (the Apps & words page is gone) |
| `07-saver.js` | Phone → Screensaver |
| `08-webcam.js` | Phone → Webcam |
| `09-logs.js` | PC → More → Logs, restart overlay, page size |
| `10-network.js` | PC → Network: Wi-Fi devices, open ports, blocked sites |
| `11-drive.js` | Files → Drive links |
| `12-jarvis.js` | Jarvis's voice (Kokoro / Piper) and local model + memory controls |
| `15-share.js` | Files → Share (loaded before 14) |
| `16-workspace.js` | PC → System, Home → Setup → AI agents |
| `18-brain.js` | Brain (its own section, `brain.css`): the galaxy after Mila's brain page (Me, Projects, AI skills, Conversations, Plans), search, info card (Read / Copy for an agent / Open / VS Code / edit a fact), the Me folder card, learning + copies |
| `17-look.js` | the Mila look: card title tabs, top-bar Jarvis chip |
| `25-alive.js` + `alive.css` | the "desk at night" layer (2026-12-10): the Link line (top bar pills as one wire), Home's hero (clock + Jarvis card) and gadget tabs, eyes that follow the mouse, card light, ripples, Home → Health's live CPU line (`homeCpu`); Brain's cards and Jarvis → Settings' hero, lit list and section icon tiles (copied from the left list); one marked block per page group (Phone, PC, Files, Setup, Buttons) in both files, `ALIVE_RIPPLE` = which page ripples what |
| `19-remote.js` | PC → Remote: Sanad Remote on/off, who's connected (End), signed-in devices (Forget), the remote password (write-only) |
| `14-init.js` | start-up, loaded last |

Styles: `admin/admin.css` (base + one `/* ===== panel: x ===== */` block per page at the end) → `admin/workspace.css`
→ `admin/mila.css` (Sanad palette; its end also gives the sidebar text labels on a wide window).

Phone panel messages (`/ws/ui`) and every endpoint are listed in HANDOFF.
