# Sanad Pocket (`sanad/android/`)

The user's S22 app (`app.sanad.pocket`, version 1.8, Android 8+; every build gets a newer versionCode). Since 1.4 a
Drive page (a `/d/` or `/u/` link, from the Drive tab's Open) opens in the app's own Drive screen (`openDrive`: a
second WebView under a Close / title / Browser bar, kept on that link's origin, downloads to Downloads with its
cookie), not in Chrome; the page asks with `sanad-pocket:drive?u=<link>` only when the app's user agent says 1.4+.
A thin native shell: it finds the
PC, then shows the hub's `/pocket` page (`../web/pocket.*`) in a WebView, and sends files shared to it from Android's
Share menu. A change to the page needs no rebuild; a change here does. Depth: [`../HANDOFF.md`](../HANDOFF.md).

## Files
| File | What |
|---|---|
| `PocketActivity.java` | the screen: states WELCOME / SCANNING / FOUND / NOT_FOUND / CONNECTING / OFFLINE / WEB, menu (Reload, Change PC, Find PC on Wi-Fi, About), WebView rules, renderer crash recovery (both WebViews) |
| `Hub.java` | the PC's addresses (home LAN + Tailscale, prefs file `pocket`), `GET /api/share/hello`, the Wi-Fi /24 scan, `findAgain` (a stale home address) |
| `UploadService.java` | background uploads (dataSync foreground service, progress + result notifications, 3 tries per item; resumes after a kill) |
| `AlertService.java` | AI notifications: long poll of `/api/pocket/alerts`, backoff 3 s … 60 s, re-polls at once when the network changes |
| `AlertActions.java`, `AnswerActivity.java` | Allow / Deny / Always and question answers from a notification → `/api/approval/<id>/…` |
| `Updater.java`, `UpdatedReceiver.java`, `BootReceiver.java` | "Update now" (`/api/pocket/latest`, `/pocket.apk`); restart AI notifications after an update / reboot |

## Recovering by itself (2026-12-06)
- **Can't reach the PC**: a page load error (network) never shows Chrome's error page: the native "Can't reach" screen
  says why (403 = Tailscale sign-in, 404 = old hub, other = restart Sanad) and retries after 5, 10, 20, 30 s (only
  while the app is on screen; a network change or coming back retries at once). The wait goes back to 5 s only after
  the page loaded, so a PC that answers `/api/share/hello` but can't serve `/pocket` isn't asked every 5 s forever.
- **Stale home address** (the router gave the PC a new IP): after one failed round on Wi-Fi the app scans the Wi-Fi
  quietly (at most every 2 min) for the same PC by name. It switches by itself only when that PC reports the
  Tailscale address already remembered (a same-named PC on a café Wi-Fi doesn't); otherwise the offline screen offers
  "Use the new address" (one tap).
- **WebView renderer gone** (crash or memory): the page or the Drive screen is rebuilt; the app doesn't close.
- **Background connection note**: the foreground service's note ("Sanad / Connected") is on its own minimum-importance channel (`sanad_watch_quiet`): silent, collapsed, no pop-up or badge. To hide it completely (1.8): tap the note (it opens Android's switch for that channel; the app also offers it once and in ⋮ → Hide the "Connected" note) and turn off 'Background connection'. Android raises a running service's note to LOW until the user does this, so the app can't hide it alone. The service and the real alerts (own channel `ai_asks`) keep working either way.
- **AI notifications**: the long poll is dropped and re-sent at once when the default network changes (Wi-Fi ↔ mobile
  data, Tailscale), backs off 3 s … 60 s while the PC is away, never busy-loops on an instant empty answer, holds no
  wakelock, and stops at once (the open request is disconnected). A refused foreground start (Android 12+ background
  rule) stops the service instead of crash-looping.
- **Uploads**: `START_REDELIVER_INTENT` + the items already sent per job id (prefs file `uploads`): after a kill the
  job continues with the next item; if Android refuses the restart, a "Sending stopped" notification says to share
  again. Android 15's dataSync time limit (`onTimeout`) stops it with the same kind of note.

## Android versions
`minSdkVersion 26` (Android 8), `targetSdkVersion 34`, compiled against `android-36.1`. Everything above API 26 is
behind a `Build.VERSION.SDK_INT` check (startForeground types 29/34, accessibility headings 28, long version code 28,
splash 31 via `values-v31`, `setRequireUserAction` / `FLAG_MUTABLE` / FGS behaviour 31, notification permission and
`RECEIVER_NOT_EXPORTED` 33; `onTimeout` is simply never called before 35). It also installs on Android 10 (API 29,
e.g. the Galaxy J6).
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
