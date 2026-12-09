"""Install (or update) the phone watchdog as a Magisk boot script and start it now.
Run:     python sanad/phone/install_watchdog.py
Remove:  python sanad/phone/install_watchdog.py --remove
"""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ADB = Path(os.environ["LOCALAPPDATA"]) / "Android" / "Sdk" / "platform-tools" / "adb.exe"
SRC = Path(__file__).with_name("sanad-watch.sh")
DST = "/data/adb/service.d/sanad-watch.sh"


def adb(*args: str) -> str:
    serial = os.environ.get("ANDROID_SERIAL")
    target = ["-s", serial] if serial else []
    r = subprocess.run([str(ADB), *target, *args], capture_output=True, text=True, encoding="utf-8",
                       errors="replace", stdin=subprocess.DEVNULL, timeout=20)
    if r.returncode:
        raise RuntimeError(r.stderr.strip() or "ADB command failed")
    return (r.stdout + r.stderr).strip()


def su(cmd: str) -> str:
    return adb("shell", "su -c '" + cmd.replace("'", "'\\''") + "'")


def main() -> None:
    old = "/data/adb/service.d/deck-watch.sh"
    stop = (f"for pidfile in /dev/.deck-watch.pid /dev/.sanad-watch.pid; do "
            'if [ -f "$pidfile" ]; then kill "$(cat "$pidfile")" 2>/dev/null; fi; '
            f'rm -f "$pidfile"; done; rm -f {old}')
    if "--remove" in sys.argv:
        print(su(f"{stop}; rm -f {DST}") or "removed")
        return

    tmp = "/data/local/tmp/sanad-watch.sh"
    data = SRC.read_bytes().replace(b"\r\n", b"\n")
    with tempfile.NamedTemporaryFile(delete=False) as f:
        staged = Path(f.name)
        f.write(data)
    try:
        print(adb("push", str(staged), tmp))
    finally:
        staged.unlink(missing_ok=True)
    print(su(f"mkdir -p /data/adb/service.d && cp {tmp} {DST}.tmp && chmod 755 {DST}.tmp && "
             f"mv {DST}.tmp {DST} && rm {tmp} && {{ {stop}; }} && "
             f"{{ nohup sh {DST} >/dev/null 2>&1 & }} && sleep 1 && "
             f'kill -0 "$(cat /dev/.sanad-watch.pid)" && ls -l {DST}'))


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, OSError, subprocess.TimeoutExpired) as e:
        sys.exit(f"Watchdog setup failed: {e}")
