# Sanad (سند)

**Turn an old Android phone into an always-on desk companion for your Windows PC.**

The phone stays plugged into the PC by USB and becomes a touch panel next to your keyboard. A program on the PC (the
**hub**) does all the work: it serves the panel, runs a "Hey Jarvis" voice assistant, shares files, and gives you an
admin page to set everything up. Nothing is installed on the desk phone: the panel is a web page in its Chrome.

> *Sanad* is Arabic for "support" or "something to lean on".

**Open source ([MIT](LICENSE))**: use it, change it, rename it, share it or build your own product on it, for
anything, including commercial use. Just keep the copyright notice. See [Make it yours](#make-it-yours).

![The phone panel](docs/screenshots/phone-panel.png)

## Download

### **[⬇ Download Sanad for Windows (Sanad-Setup.exe)](https://github.com/waseem-42/sanad-app/releases/latest/download/Sanad-Setup.exe)**

Open it, choose whether to download Jarvis's voices and start with Windows, then press **Install**. It sets up Sanad (no admin rights, no Python or other
tools to install first), puts **Sanad** on your desktop and Start menu, and opens Sanad on its Setup page.

Everything in the **[latest release](https://github.com/waseem-42/sanad-app/releases/latest)**:

| File | For |
|---|---|
| **Sanad-Setup.exe** | Your Windows 10/11 PC. Installs everything for your account (no admin rights needed). |
| **Sanad-Pocket.apk** | Your *main* Android phone (optional): share files with the PC, remote buttons, ask Jarvis, control the PC. |
| **SHA256SUMS.txt** | SHA-256 hashes of both release downloads. Compare with `Get-FileHash .\Sanad-Setup.exe -Algorithm SHA256` (or the APK filename). |

Windows builds are unsigned. SmartScreen may warn about an unknown publisher. Check the download source and
release checksums before choosing **More info → Run anyway**. A checksum verifies bytes, not publisher identity.
Android asks you to allow installing from your browser or file manager the first time.

---

## What it does

| Part | What you get |
|---|---|
| **Phone panel** | A black, burn-in-safe touch panel: stream-deck style buttons (open apps, press keys, run steps, folders, toggles, live values), now playing, clock and prayer times, timers and reminders, AI session status (Claude / Codex / local model), night mode and a screensaver. |
| **Jarvis** | A "Hey Jarvis" voice assistant (phone mic or a PC mic). Opens apps, presses keys, types, controls media and volume, clicks things on the screen, looks at the screen *only when you ask*, remembers facts, keeps tasks and reminders, and runs your own voice commands. |
| **Admin page** | `http://localhost:8765/admin`: set up everything (Home, Buttons, Jarvis, Brain, Phone, Files, PC). |
| **Sanad for Windows** | A native window for the admin page (Start menu, tray, taskbar) that starts and reconnects to the hub by itself. |
| **Sanad Pocket** | An Android app for your main phone: a shared shelf of files and notes with the PC, remote buttons, ask Jarvis, remote control of the PC, and phone alerts when Claude Code / Codex need you. Finds the PC on Wi-Fi by itself. |
| **Sanad Remote** | See and control the PC from Pocket or a laptop browser (password protected, home network or Tailscale only). |
| **Drive** | Download links and shared upload folders for other people (HTTPS, passwords, previews, trash), stored on the PC or the desk phone. |
| **Webcam** | The desk phone's camera as a PC webcam through OBS Virtual Camera. |
| **Stand** | A 3D-printable phone stand ([`stand/`](stand/)). |

Sanad reads whatever phone is plugged in (model, screen, Android version, storage, root) and adapts to it.

---

## Install

### 1. On the PC
Run **Sanad-Setup.exe** and press **Install**. It:
- installs into `%LOCALAPPDATA%\Programs\Sanad` (your account only);
- downloads Python 3.12 and Sanad's packages with [uv](https://docs.astral.sh/uv/) (a few GB the first time,
  mostly the NVIDIA speech-recognition libraries) and Android's `adb`;
- optionally downloads Jarvis's voices (about 417 MB; off by default and available later in Setup);
- installs Microsoft Edge WebView2 if the PC doesn't have it yet (Windows 11 already does);
- adds **Sanad** to the desktop and Start menu, optionally starts the hub at every login (visible, on by default), and opens the Sanad window.

When it's done, Sanad opens on **Home → Setup** and asks how you'll use it:

- **With a desk phone:** **Connect → Open → Try**. Plug in the desk phone, open the panel, then tap **Volume up**
  and check the PC's volume. The starter layout also includes media keys, Downloads, Screenshot, Lock PC and Show
  desktop. No AI is needed for buttons.
- **No phone: control this PC from my laptop:** **Password → Allow → Laptop**. Set the remote password, press
  **Allow in Windows Firewall** (one Yes on the PC), then open the link Setup shows in the laptop's browser and
  sign in. Nothing is installed on the laptop, and no one else has to accept anything. Away from home: see
  [Laptop from anywhere](#laptop-from-anywhere).

Install Sanad-Setup.exe only on the PC you want to control. The laptop only needs a browser (and Tailscale to
reach the PC from outside).

The page shows one next action. **Voice assistant (Jarvis)** and **Extras** are collapsed optional groups:
configure them any time. With Jarvis configured, ask *"what's left to set up?"* for the next action.

![Setup](docs/screenshots/admin-setup.png)

**Updates:** Sanad checks this repo's releases once a day. When a new version is out, every Sanad page shows
**"Sanad X is out · Update now"** (and Jarvis tells you; *"update Sanad"* works too). Update now downloads the new
Setup (checksum-checked) and installs it: your settings, buttons, Brain and files are kept, and the phone app then
offers its own update. Uninstall from **Settings → Apps → Sanad**.

### 2. The desk phone (an old Android phone)
1. On the phone: **Settings → About phone → Software information → tap "Build number" 7 times**, then turn on
   **Developer options → USB debugging**.
2. Plug it into the PC, unlock it, and accept **"Allow USB debugging?"** (tick "Always allow").
3. The hub finds it, opens the panel in its Chrome, and keeps it awake. Check **Sanad → Phone**. If more than one
   phone is plugged in, pick the desk phone there ("Use as Sanad's phone").

*(Optional, Samsung)* `sanad/phone/setup_j6.sh` debloats a phone and sets it up as a panel. It was written for a
Galaxy J6: read it and edit `j6_debloat.txt` for your phone first.

### 3. Try a button
Tap **Volume up** on the phone and check the PC volume. Change the layout in **Sanad → Buttons**.

### 4. Give Jarvis a brain *(optional)*
Open **Sanad → Jarvis** and pick an AI:
- **Local model** (free, private): an OpenAI-compatible server such as LM Studio on `127.0.0.1:1235` with a small
  model (tested: Qwen 3.5 4B, ~3.5 GB VRAM). For "look at my screen", load the model's vision file too.
- **Groq** (fast, free cloud tier): paste your key from console.groq.com. What you say goes to Groq when it's picked.
- **Claude** (cloud): install Claude Code and sign in; Jarvis uses `claude -p` as a brain or fallback.
- **Custom provider** (local or cloud): enter the provider URL and model under Jarvis → Brain → Custom AI providers.
  Data goes to the server you choose.

Then say **"Hey Jarvis, what can you do?"**

### 5. Your main phone *(optional)*
Install **Sanad-Pocket.apk** (from the release, or from your PC: `http://<PC's IP>:8765/pocket.apk`). Open it and
press **Find my PC**.

---

## Screenshots

| | |
|---|---|
| ![Home](docs/screenshots/admin-overview.png) | ![Buttons](docs/screenshots/admin-buttons.png) |
| ![Jarvis](docs/screenshots/admin-voice.png) | ![Brain](docs/screenshots/admin-brain.png) |
| ![Files](docs/screenshots/admin-share.png) | ![Remote](docs/screenshots/admin-remote.png) |

---

## Laptop from anywhere

Control your PC from a laptop at home or away, with no phone and no one on the other end:

1. **On the PC:** install Sanad (above), choose **No phone: control this PC from my laptop** in Home → Setup, set
   the remote password and press **Allow in Windows Firewall**.
2. **On the PC and the laptop:** install [Tailscale](https://tailscale.com/download) and sign in to the **same**
   Tailscale account on both. Tailscale is free for personal use and only your own devices can join.
3. **On the laptop:** open the **From anywhere** link from Home → Setup (`http://<PC's Tailscale IP>:8765/remote`,
   or `http://<pc-name>.<your-tailnet>.ts.net:8765/remote`), sign in with the remote password, and bookmark it.
   At home the **At home (Wi-Fi)** link works too.

The PC must be on and signed in to Windows (Sanad runs as you, so it can't show the lock screen or UAC prompts).
Never port-forward 8765: Sanad refuses the internet and lets in only your home network and your own Tailscale
devices.

## Optional extras

| Extra | How |
|---|---|
| **Webcam** | Install OBS Studio (it brings the virtual camera). Turn the webcam on from the panel or Sanad → Phone. |
| **Soundboard into Discord** | Install VB-Audio Cable and set Discord's mic to "CABLE Output". |
| **From outside the home** | Install [Tailscale](https://tailscale.com) on the PC and your phone or laptop, then use `http://<PC's Tailscale IP>:8765/admin`. **Don't** port-forward 8765. Laptop steps below. |
| **Drive links for other people** | Sanad → Files. Public links need the Drive server's port open on your router (Sanad can do it by UPnP); it serves only the link pages. |
| **Wi-Fi devices / open ports** | Sanad → PC → Network. Open ports works with any router with UPnP on; listing and blocking Wi-Fi devices works with Huawei HG8145-family routers. |
| **Root** (battery limit, watchdog) | Not needed. If the desk phone is rooted with Magisk, Sanad installs a watchdog and can pause charging at 80 % with ACC. |
| **Your projects folder** | Jarvis's "ask Claude about my project" and "learn my projects" read `Documents` by default; set the `SANAD_PROJECTS` environment variable to use another folder. |

---

## Everyday use
- **Panel**: tap buttons; long-press for the second action. Edit them in Sanad → Buttons.
- **Jarvis**: "Hey Jarvis" then e.g. *"open Discord"*, *"volume 30"*, *"pause"*, *"remind me at 5 to call mom"*,
  *"remember that my locker code is…"*, *"add a task buy milk"*, *"what's on my screen?"*, *"click the Settings
  icon"*. Make your own commands in Sanad → Jarvis → My commands.
- **Files**: drop files and notes in Sanad → Files, or Android's Share menu → Sanad on your main phone.
- **Restart the hub**: from Sanad (PC → System) or the tray icon.

---

## Security
Sanad controls your PC, so it is locked down to your home:
- The admin page has **no password by design**, so the hub **refuses every client that isn't on your local network**
  (or your own Tailscale devices), and refuses requests made by other websites (CSRF, WebSocket hijack and DNS
  rebinding protection).
- **Never port-forward port 8765** to the internet. Use Tailscale for access from outside.
- Sanad Remote (seeing and controlling the screen) needs its own password, set in Sanad → PC → Remote.
- Jarvis looks at the screen only when you ask, and the screenshot is deleted right after.
- Keys and passwords stay in files on your PC (`sanad/*.key`); they are never uploaded anywhere.

---

## Troubleshooting

| Problem | Try |
|---|---|
| Setup stopped at "Installing Python" | Check the internet connection and run Setup again (it continues). The log is `%LOCALAPPDATA%\Sanad\setup.log`. Setup 1.3.1 and older failed on PCs with Python 3.15 (`pyvirtualcam ... cp315`): use the latest Setup. |
| The laptop can't open the Remote link | On the PC: Home → Setup → **Let your devices reach this PC** (Windows Firewall). At home, set the home network to **Private** in Windows Settings, or use the Tailscale link. Is Tailscale signed in on both, to the same account? |
| Phone shows `unauthorized` | Unlock the phone and accept the USB debugging prompt. Replug the cable. |
| Panel says it can't reach the hub | Is the hub running (tray icon)? Replug USB; the hub redoes `adb reverse` by itself. Logs: `%LOCALAPPDATA%\Programs\Sanad\sanad\logs\hub.log`. |
| Jarvis doesn't hear the wake word | Sanad → Jarvis → Voice: pick the right microphone, and check the phone's Chrome has mic permission. |
| Jarvis hears but doesn't answer | No brain is available: start your local model server, add a Groq key, or sign in to Claude Code. |
| Admin page refused from another device | It must be on the same home network (or your Tailscale). Use `http://<PC's IP>:8765/admin`. |

---

## Make it yours
Everything is plain, readable code: Python for the hub, plain HTML/CSS/JS for every page, one C# file for the
Windows app, plain Java for the phone app. No build step for the pages: edit a file, refresh the browser.

| I want to change... | Edit |
|---|---|
| The panel's buttons | Sanad → Buttons (no code), or `sanad/buttons.json` |
| What Jarvis says to my own phrases | Sanad → Jarvis → My commands (no code), or `sanad/commands.json` |
| A new thing Jarvis can do | `sanad/hub/jarvis/skills.py` (add a `Skill` + a `KNOWLEDGE` line), its handler in `brain.Brain.call_tool` |
| Jarvis's personality and rules | the `SYSTEM` prompt in `sanad/hub/jarvis/brain.py` |
| Jarvis's name / wake word | `sanad/hub/jarvis/voice.py` (openWakeWord model) and the prompt in `brain.py` |
| Colours, fonts, corners | `sanad/web/theme.css` (shared), `sanad/web/admin/mila.css` (admin), `sanad/web/style.css` (panel) |
| The phone panel | `sanad/web/index.html`, `app.js`, `style.css` (keep its JS plain ES2017 for old phones) |
| The admin page | `sanad/web/admin.html` + the numbered files in `sanad/web/admin/` |
| Prayer times city, adhan | Sanad → Prayer (add your own adhan recording there; none ships with Sanad) |
| Any setting's default | `DEFAULT_SETTINGS` in `sanad/hub/server.py` |
| The Windows app / installer | `sanad/desktop/SanadDesktop.cs`, `SanadSetup.cs` |
| The phone app (Pocket) | `sanad/android/` (`build.ps1` builds it with your own signing key) |
| The stand | `stand/stand.py` (generates the STL files) |

Run your changed hub with `sanad\dev.ps1 run` and check it with `sanad\dev.ps1 test`. Fork the repo, open pull
requests, or ship your own version: it's yours to customize however you want.

---

## Build it yourself
```powershell
git clone https://github.com/waseem-42/sanad-app.git
cd sanad-app\sanad\hub
uv sync                                                        # Python 3.12 + packages into .venv
cd ..
powershell -ExecutionPolicy Bypass -File dev.ps1 help          # every command
powershell -ExecutionPolicy Bypass -File dev.ps1 run           # start the hub in this window
powershell -ExecutionPolicy Bypass -File dev.ps1 test          # unit tests (they never touch the real PC)
powershell -ExecutionPolicy Bypass -File dev.ps1 build         # Windows app + Sanad Pocket
```
- To enable Jarvis's spoken replies from a checkout, download the voice files through **Home → Setup**, or put them in `sanad/models/`: `kokoro-v1.0.onnx` + `voices-v1.0.bin`
  ([kokoro-onnx releases](https://github.com/thewh1teagle/kokoro-onnx/releases)) and `en_US-lessac-medium.onnx` +
  `.json` ([Piper voices](https://huggingface.co/rhasspy/piper-voices/tree/main/en/en_US/lessac/medium)), and adb at
  `%LOCALAPPDATA%\Android\Sdk\platform-tools\adb.exe`.
- The Windows app needs only Windows (the built-in .NET Framework compiler). Sanad Pocket needs the Android SDK
  (build-tools 36.1, platform android-36.1) and JDK 21; the first build makes your own signing key in
  `sanad/android/signing/`: keep it, or later builds can't update the app.

```
sanad/
  hub/        the Python hub (FastAPI): server, Jarvis, phone link, Drive, Share, Remote, tests
  web/        every page: phone panel (index.html), /admin, /pocket, /remote, Drive pages, theme, fonts, icons
  desktop/    Sanad for Windows (C# WinForms + WebView2) and the installer
  android/    Sanad Pocket (plain Java, built without Gradle)
  phone/      scripts for the desk phone itself (setup, debloat list, root watchdog)
  dev.ps1     every dev command: run, test, eval, build, check
stand/        3D-printable phone stand
```
Rules worth knowing before you change things:
- **Every feature must be usable by Jarvis**: add a skill and a knowledge entry in `sanad/hub/jarvis/skills.py`
  (`tests/test_skills.py` fails otherwise).
- **Tests never act on the real PC**: key presses, mouse moves and app actions go through `hub/pc/actions.py`, which the
  tests fake.
- **The phone panel's JavaScript stays plain ES2017** (no `?.`, `??` or modules) so old phones' Chrome still runs it.


## License
See [CONTRIBUTING.md](CONTRIBUTING.md) for development and tests, and [SECURITY.md](SECURITY.md) for private reports.

[MIT](LICENSE): free to use, modify and redistribute, also commercially. Fonts, the WebView2 SDK, Python packages and
voice files keep their own licenses: see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
