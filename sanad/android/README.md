# Sanad Pocket (`sanad/android/`)

The user's S22 app (`app.sanad.pocket`, version 1.4, Android 8+; every build gets a newer versionCode). Since 1.4 a
Drive page (a `/d/` or `/u/` link, from the Drive tab's Open) opens in the app's own Drive screen (`openDrive`: a
second WebView under a Close / title / Browser bar, kept on that link's origin, downloads to Downloads with its
cookie), not in Chrome; the page asks with `sanad-pocket:drive?u=<link>` only when the app's user agent says 1.4+.
A thin native shell: it finds the
PC, then shows the hub's `/pocket` page (`../web/pocket.*`) in a WebView, and sends files shared to it from Android's
Share menu. A change to the page needs no rebuild; a change here does. Depth: [`../HANDOFF.md`](../HANDOFF.md).

## Files
| File | What |
|---|---|
| `PocketActivity.java` | the screen: states WELCOME / SCANNING / FOUND / NOT_FOUND / CONNECTING / OFFLINE / WEB, menu (Reload, Change PC, Find PC on Wi-Fi, About), WebView rules, renderer crash recovery |
| `Hub.java` | the PC's addresses (home LAN + Tailscale, prefs file `pocket`), `GET /api/share/hello`, the Wi-Fi /24 scan |
| `UploadService.java` | background uploads (dataSync foreground service, progress + result notifications, 3 tries per item) |
| `AndroidManifest.xml` | package, version, permissions, Share intent filters |
| `res/` | styles (true black + Sanad Blue), Android 12+ splash, adaptive icon, status-bar cloud |
| `build.ps1` | the build (below) |

## Build
- `powershell -ExecutionPolicy Bypass -File sanad\dev.ps1 build-phone` (= `android\build.ps1`; params `-Sdk`, `-Jdk`,
  `-BuildTools`, `-Platform`). No Gradle: aapt2 → javac (every .java) → d8 → zipalign → apksigner, with the local
  Android SDK and a JDK 21 (`JAVA_HOME` or `%USERPROFILE%\.jdks\jdk-21*`).
- Output: `build/Sanad-Pocket.apk` (gitignored). The hub serves it at `/pocket.apk`.
- **Keep `signing/`** (gitignored: `pocket.p12` + `password.txt`): updates must be signed with the same key or the
  phone refuses them. A fresh checkout makes a new key (fine for tests, not for the user's phone).
- Bump `versionCode` / `versionName` in `AndroidManifest.xml` for a release.

## Security (unchanged in 1.2)
Private LAN / Tailscale IPv4 addresses only; the WebView loads only the PC's origin; no file/content access, no JS
bridge; downloads only from `/api/share/file/`.
