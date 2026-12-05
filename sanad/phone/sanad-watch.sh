#!/system/bin/sh
# Sanad watchdog (Magisk boot script: /data/adb/service.d/sanad-watch.sh, runs as root at every boot).
# Also replugs USB in software when the PC has not enumerated the phone (see replug below).
# If the PC hub stops answering for ~1 minute (PC off, asleep, unplugged, hub crashed), turn the screen off
# and give it a normal 30 s timeout. When the PC comes back, the hub wakes the screen and reopens the Sanad panel.
# The PC normally does this itself at shutdown (hub/power.py); this is the backup for power cuts and crashes.
# Install / update from the PC:  python sanad/phone/install_watchdog.py

BB=/data/adb/magisk/busybox
URL=http://127.0.0.1:8765/api/ping      # adb reverse tunnel to the hub
PIDFILE=/dev/.sanad-watch.pid

# one copy only
if [ -f $PIDFILE ] && kill -0 "$(cat $PIDFILE)" 2>/dev/null; then exit 0; fi
echo $$ > $PIDFILE

miss=0
asleep=0
usbfix=0
unconf=0
USBCTL=/sys/class/usb_notify/usb_control/disable
GADGET=/sys/class/android_usb/android0/state

# Software cable replug. At PC boot the phone keeps USB power (charging) but the PC never enumerates it until the
# cable is pulled (2026-11-18 and 2026-11-19). Toggling sys.usb.config only re-pulls the data line and did NOT fix
# it (tested 2026-11-19); Samsung's usb_notify client block runs the same path as a real unplug/plug: virtual VBUS
# off -> udc_disable + PHY shutdown, then VBUS on -> PHY init + udc_enable.
replug() {
  usbfix=$(date +%s)
  log -t sanad-watch "$1: replugging USB in software"
  echo ON_CLIENT_HS > $USBCTL
  sleep 4
  echo OFF > $USBCTL
}

# adb over Wi-Fi survives reboots. PC cold boot 2026-11-23: after the "cable misread" reboot the MUIC said USB but
# the USB controller never turned on (dmesg: no "Turn on gadget" until a real replug), so neither the software
# replug nor the reboot helped, and `adb tcpip` (lost at reboot) meant no Wi-Fi fallback either. With this the hub
# reaches the phone over Wi-Fi and the panel opens anyway. Needs the PC's adb key (RSA auth), LAN only.
[ "$(getprop persist.adb.tcp.port)" = "5555" ] || setprop persist.adb.tcp.port 5555

unk=0
LASTBOOT=/data/adb/sanad-watch.reboot   # time of our last "cable misread" reboot (survives the reboot)

while true; do
  now=$(date +%s)
  online=$(cat /sys/class/power_supply/usb/online 2>/dev/null)
  cable=$(cat /sys/class/sec/switch/attached_dev 2>/dev/null)
  # ACC pauses charging with batt_slate_mode, which also drops usb/online to 0 although the cable is still in.
  # Samsung's MUIC (cable detection chip) still says "USB" then (J6, 2026-11-22), so count that as cable in too.
  case "$cable" in USB*) online=1 ;; esac
  # PC cold boot (J6, 2026-11-22): this PC cuts USB power when off. At boot the port gets power before the PC's USB
  # answers, the MUIC's charger detection times out (dmesg "TIMEOUT_OPEN DETECTED", attached_dev "UNKNOWN") and it
  # never turns USB data on. A software replug can't fix it (the USB layer never saw a cable), unbinding the MUIC
  # driver panics the kernel, a real replug or a reboot does. So: UNKNOWN cable + no hub for ~45 s -> reboot.
  # Guards: not in the first 3 min after boot, at most once per 15 min (no reboot loop on a strange charger).
  if [ "$cable" = "UNKNOWN" ]; then unk=$((unk + 1)); else unk=0; fi
  if [ $unk -ge 3 ] && [ $miss -ge 3 ]; then
    up=$(cut -d. -f1 /proc/uptime)
    last=$(cat $LASTBOOT 2>/dev/null || echo 0)
    if [ "$up" -ge 180 ] && [ $((now - last)) -ge 900 ]; then
      echo $now > $LASTBOOT
      log -t sanad-watch "cable read as UNKNOWN (PC booting when it powered the port), no hub: rebooting"
      sync
      svc power reboot sanad-usb || reboot
    fi
  fi
  # PC side never configured us although the cable has power: replug after ~30 s, then at most every 2 min
  # (a PC that is off but keeps USB power also lands here; replugging then is harmless).
  if [ "$online" = "1" ] && [ "$(cat $GADGET 2>/dev/null)" != "CONFIGURED" ]; then
    unconf=$((unconf + 1))
    if [ $unconf -ge 2 ] && [ $((now - usbfix)) -ge 120 ]; then replug "USB power but not enumerated"; fi
  else
    unconf=0
  fi
  if $BB wget -q -T 4 -O /dev/null "$URL" 2>/dev/null; then
    miss=0
    asleep=0
  else
    miss=$((miss + 1))
    # Backup: enumerated (or the state lies) but no hub for ~2 min while the cable has power. Max every 5 min.
    if [ $miss -ge 8 ] && [ "$online" = "1" ] && [ $((now - usbfix)) -ge 300 ]; then
      replug "hub unreachable ~2 min with USB power"
    fi
    if [ $miss -ge 4 ] && [ $asleep -eq 0 ]; then
      settings put system screen_off_timeout 30000
      svc power stayon false
      if dumpsys power | grep -q 'mWakefulness=Awake'; then input keyevent KEYCODE_SLEEP; fi
      log -t sanad-watch "hub unreachable for ~1 min: screen off"
      asleep=1
    fi
  fi
  sleep 15
done
