#!/usr/bin/env bash
# Set up the Galaxy J6 (SM-J600F, Android 10) as the Sanad panel after a wipe. Run from Git Bash on the PC:
#   bash sanad/phone/setup_j6.sh
# Before: finish the setup wizard (skip every account, no screen lock), Developer options + USB debugging on, "Allow" ADB.
# Not scriptable (do by hand): Settings > Display > Dark mode ON (Samsung ignores `cmd uimode`);
#   pull down quick panel fully > ⋮ > Quick panel layout > "Show brightness on top" ON.
set -u
export MSYS_NO_PATHCONV=1
HERE="$(cd "$(dirname "$0")" && pwd)"
ADB="$LOCALAPPDATA/Android/Sdk/platform-tools/adb.exe"
A() { "$ADB" ${SERIAL:+-s "$SERIAL"} "$@"; }    # SERIAL=<adb serial> when more than one phone is plugged in

A wait-for-device

echo "== debloat (undo one: adb shell cmd package install-existing <pkg>)"
ok=0; fail=""
while read -r p; do
  case "$p" in ""|\#*) continue;; esac
  r=$(A shell "pm uninstall --user 0 $p" </dev/null 2>&1 | tr -d '\r')
  [ "$r" = Success ] && ok=$((ok+1)) || fail="$fail $p"
done < "$HERE/j6_debloat.txt"
echo "removed $ok; not removed (already gone or missing):$fail"

echo "== settings"
A shell '
settings put global device_name "Galaxy J6"
settings put global window_animation_scale 0.5; settings put global transition_animation_scale 0.5; settings put global animator_duration_scale 0.5
settings put global wifi_scan_always_enabled 0; settings put global ble_scan_always_enabled 0
settings put system screen_off_timeout 60000
settings put system lockscreen_sounds_enabled 0; settings put system dtmf_tone 0; settings put system sound_effects_enabled 0; settings put system haptic_feedback_enabled 0
settings put global stay_on_while_plugged_in 7
settings put system accelerometer_rotation 1; settings put system user_rotation 1
settings put global policy_control immersive.navigation=com.android.chrome
settings put secure ui_night_mode 2
pm grant com.android.chrome android.permission.RECORD_AUDIO; pm grant com.android.chrome android.permission.CAMERA
dumpsys deviceidle whitelist +com.android.chrome >/dev/null
settings put secure user_setup_personalization_state 10; am force-stop com.google.android.setupwizard   # drops "Finish setting up your SM-J600F" (its switch is locked)
echo settings-ok' </dev/null
# Rooted only: Samsung posts "Security notice: Unauthorised actions have been detected" ~300 times a day because of
# root (its notification switch is locked). Undo: pm enable <same components>.
A shell "su -c 'pm disable com.samsung.android.securitylogagent/.receivers.SeDenialReceiver; pm disable com.samsung.android.securitylogagent/.receivers.TimaReceiver; am force-stop com.samsung.android.securitylogagent'" </dev/null 2>&1 | grep -q disabled && echo "security notice off" || echo "security notice: not rooted yet, re-run after root"
# (The factorymode flip that was here, 2026-12-07, is gone: Samsung rewrites factorymode=ON at boot and store_mode=1
# came from ACC's switch test. ACC's charging switch needs a trailing " --": docs/devices/j6.md -> Battery: ACC.)

echo "== black wallpaper (home + lock): push, index, open the AOSP cropper, tap its SET WALLPAPER button (top left)"
BLACK="$(cygpath -w "$(mktemp -d)")\\black.png"   # Windows path: ffmpeg.exe / adb.exe can't read Git Bash's /tmp
ffmpeg -loglevel error -y -f lavfi -i color=black:s=1480x1480 -frames:v 1 "$BLACK" && A push "$BLACK" /sdcard/Pictures/black.png >/dev/null
A shell 'am broadcast -a android.intent.action.MEDIA_SCANNER_SCAN_FILE -d file:///sdcard/Pictures/black.png >/dev/null; sleep 2' </dev/null
ID=$(A shell 'content query --uri content://media/external/images/media --projection _id --where "_display_name=\"black.png\""' </dev/null | grep -oE '_id=[0-9]+' | head -1 | cut -d= -f2)
if [ -n "$ID" ]; then
  A shell "am start -a android.service.wallpaper.CROP_AND_SET_WALLPAPER -d content://media/external/images/media/$ID -t image/png --grant-read-uri-permission -n com.android.wallpapercropper/.WallpaperCropActivity >/dev/null" </dev/null
  sleep 3; A shell 'input tap 224 56' </dev/null; echo "wallpaper set (check the home screen)"
else echo "black.png not indexed; set the wallpaper by hand"; fi

echo "== compile hot apps for speed (takes a few minutes)"
for p in com.android.chrome com.google.android.webview com.sec.android.app.launcher com.android.systemui com.sec.android.inputmethod; do
  printf '%s: ' "$p"; A shell "cmd package compile -m speed -f $p" </dev/null | tr -d '\r'
done

echo "== done. Open Chrome once and accept its first-run screen, then the hub opens the panel (or /admin > Phone > Open)."
