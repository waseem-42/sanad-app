# Sanad for Windows (`sanad/desktop/`)

The PC app: a native window (WinForms + WebView2, one C# file) that shows the hub's /admin page and nothing else.
Version 1.1.0 (2026-12-04). Depth: [`../HANDOFF.md`](../HANDOFF.md) → "Desktop, Pocket APK and workspace pages".

## Files
- `SanadDesktop.cs`: the whole app (what it does is listed at its top).
- `build.ps1`: builds `build/Sanad.exe` with the .NET Framework C# compiler and the WebView2 SDK (downloaded once from
  NuGet into `build/`). **Fails on any compiler warning.** Needs the brand files: `../web/brand/sanad.ico` and
  `app-foreground.png` (from `python hub/brand.py`).
- `build/` (gitignored): `Sanad.exe` + the WebView2 DLLs it needs next to it. Keep them together.

## Build and install
- `powershell -ExecutionPolicy Bypass -File sanad\dev.ps1 build-pc` (= `desktop\build.ps1`).
- `sanad\install_autostart.ps1 -AppOnly` points the Start menu "Sanad" at the new exe; the tray's Open and the taskbar
  pin use the same file. Closing the window leaves the hub running.

## Behaviour worth knowing
- Shows only `http://localhost:8765` inside the window; other links open in the default browser. No host objects, no
  web messages; DevTools only with `--dev`.
- A Drive page (Files → Drive links → Open: a `/d/` or `/u/` link) opens in its own Sanad window (`DriveWindow`,
  2026-12-04), not the browser: same profile and hardening, kept on that link's origin (other sites → browser),
  uploads, downloads (WebView2's download bar → Downloads) and video full screen work.
- Not connected: a branded connecting / offline screen (Try now / Start the hub / Open logs / Open in browser),
  retries 1-10 s; starts the hub once by itself (checks its own child, the `Local\Sanad.Hub` mutex and the hub exe);
  checks `/api/ping` every 5 s and shows "Lost connection" after 5 failures.
- Recovers from WebView crashes (rebuilds on browser-process exit, reloads on renderer crash/hang; "The page keeps
  stopping" after 3 crashes in 2 min); a WebView2-missing screen.
- One window per session: a second start brings it forward and forwards `--page=`.
- Arguments: `--page=<section>` (an /admin `#hash`), `--share`, `--dev`, `--instance=X --port=N` (an isolated test
  copy with its own mutex, profile and window file).
- Keys: F5 / Ctrl+R reload, F11 full screen, Ctrl+0 / Ctrl+± zoom, Alt+← / → back / forward.
- State and log: `%LOCALAPPDATA%\Sanad\` (`window[-X].txt` placement per monitor layout, `desktop.log`, rotates at 512 KB).
- Taskbar jump list: Home, Jarvis, Buttons, Phone, Share files, PC (AppId `Sanad.Desktop`).
