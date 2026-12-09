# Phone tooling (`sanad/phone/`)

Scripts for the Galaxy J6 itself (the device, not the app: the panel is `../web/index.html`). The phone's story
(root, ACC, watchdog, USB boot bug, Wi-Fi): [`../../docs/devices/j6.md`](../../docs/devices/j6.md). Day-to-day adb:
skill `sanad-phone`. Don't move or rename these files: the hub (`device.py`) and the phone's installed watchdog
refer to them.

| File | What | Run |
|---|---|---|
| `setup_j6.sh` | sets the J6 up after a wipe: debloat, settings, Chrome grants, notifications, device name | `bash sanad/phone/setup_j6.sh` (Git Bash) |
| `j6_debloat.txt` | the packages `setup_j6.sh` removes (Samsung KG / FOTA / Knox stay on purpose) | read by `setup_j6.sh` |
| `sanad-watch.sh` | the watchdog (Magisk boot script, root): screen off when the hub is gone, USB replug (also while the panel runs over Wi-Fi), no reboot on a misread cable (2026-12-06: a real replug is needed), adb on Wi-Fi | installed by the next line |
| `install_watchdog.py` | pushes the watchdog to `/data/adb/service.d/` and starts it (`--remove` undoes it); the hub runs it for a new rooted phone | `python sanad/phone/install_watchdog.py` |
| `wpactl/` | `wpactl.c` (wpa_supplicant control client) + `wlpm.c` (Broadcom Wi-Fi power mode); no libc | `sh build.sh` with the PC's LLVM, push to `/data/local/tmp`, run as root |

Rules: needs root for the watchdog and `wpactl`; never unbind the MUIC driver (kernel panic); Samsung blocks injected
taps on security dialogs (the user taps those). `sanad-watch.sh` must keep LF line endings (`.gitattributes`).
