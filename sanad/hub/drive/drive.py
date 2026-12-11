"""Sanad Drive: drop files in sanad/data/drive/, send a link, the other person's browser downloads it.

- Every file (or folder, sent as a .zip) in DRIVE_DIR gets a random link token, kept in
  sanad/data/drive_links.json ({name: {token, created, expires, downloads, last}}).
- A second, tiny web server (ShareServer, its own thread) listens on 0.0.0.0:<port>
  and answers ONLY GET/HEAD /d/<token>. The hub itself (port 8765) listens on 0.0.0.0 but refuses anything that
  isn't this PC, the LAN or Tailscale (server.LanOnly + SameOriginOnly); 8765 is never port-forwarded.
- The port is opened on the router with UPnP (ports.igd) and in Windows Firewall
  (one UAC prompt, ports.run_elevated_netsh).
- Link = https://<public IP>/d/<token> once the free Let's Encrypt IP certificate is in place (tls_ip.py, 2026-11-22;
  router 443 -> HTTPS share server), else http://<public IP>:<port>/d/<token>. Old http links redirect to https.
  The public IP comes from the router; it
  can change when the router reconnects, which breaks links already sent.
- Upload requests ("get files from someone"): a link http://<public IP>:<port>/u/<token> opens a
  page where anyone with it can send files. They land in sanad/data/inbox/<request name>/ right away
  (sanad/data/drive_requests.json {id: {name, token, folder, created, expires, max_bytes, open, files,
  bytes, last}}). Uploads go in 8 MB chunks to a .part file, so a dropped connection resumes. Each .part has a
  .json beside it (name, folder, size): GET /u/<token>/partial lists unfinished uploads, so after the page was
  closed (browser shut, phone died) the sender picks the same files again and they carry on (kept 7 days).
- Phone storage (phonestore.py: the phone's own storage up to a quota + its microSD, one pool): Drive items on
  the phone have link keys "phone:<name>"; upload requests with "to": "phone" put received files there. Copies
  to the phone are slow (~5-15 MB/s),
  so they run on one background thread (_worker): files waiting for it sit in hidden ".tophone" folders on
  the PC (picked up again after a restart). Moving a file between the PC and the phone keeps its link.
- "manage" requests (default for new ones, 2026-11-19) are shared folders, like Google Drive: the /u/<token> page
  browses the folder (sub-folders too), previews, downloads (GET /u/<token>/f/<path>, Range), makes folders
  (POST /u/<token>/mkdir) and deletes files or folders (POST /u/<token>/del; both need the X-Sanad header).
  Uploads go into the folder being viewed (?path=), a dropped folder keeps its structure. A closed link still
  browses and downloads (no uploads, no changes); an expired one shows nothing. Deleting the link deletes its
  files too (PC: Recycle Bin). The link's "bytes"/"files" are what is in the folder now (recounted on deletes).
- Share and Drive are one place (2026-12-05, user: "make the share and the drive together"): the Share shelf's files
  (share.py, PC <-> the user's own phone) live in DRIVE_DIR too. A file put on the shelf has a PRIVATE link ("off":
  true in drive_links.json): lookup refuses it until the user picks "Get link" (set_private(name, False)), so
  sending something to your own phone never makes it public. Files uploaded as Drive files get live links as before.
- Passwords (2026-11-22): any download link ("pin" in drive_links.json) or shared folder ("pin" in
  drive_requests.json) can need a password, set in /admin. Without the cookie the link shows a password page
  (POST pin=...); a right one sets an HttpOnly cookie scoped to /d/<token> or /u/<token> whose value is
  HMAC(drive_secret.key, token + pin), so changing the password or making a new link logs everyone out.
  /admin gets the same value as "auth" and adds ?a=<auth> to its own previews/Open links. Wrong guesses are
  limited per IP (PIN_IP_MAX per 15 min) and per link (PIN_LINK_MAX per hour, then nobody new gets in for a while).
- Ideas from Immich (2026-11-23, own code): thumbnails + date taken (drive_media.py; GET /u/<token>/t/<path>,
  /d/<token>?t=1), a Photos view of a shared folder grouped by the day taken (GET /u/<token>/photos), a trash
  (deleting moves things to sanad/data/drive_trash/<id>/ or the phone's Sanad/.trash/<id>/ for TRASH_DAYS days, restore
  puts them back with the same link; sanad/data/drive_trash.json), and duplicates: a finished upload identical to a file
  already in the shared folder (same size + sha256) is dropped, and the page asks first (POST /u/<token>/has, quick
  hash of the first and last MB) so a file that's already there isn't sent again.

Map (review step 3.3: drive.py was 2,450 lines; it is now the public face: constants, shared state, re-exports).
Every `drive.X` still works; the moved code reads this file's state as `D.<name>` at call time, so tests that patch
`drive.X` apply. Import `drive`, never a drive_*.py part directly.
- drive.py: settings/paths, PhoneItem, shared state (_lock, TLS, jobs, TRASH_DAYS, on_received...), the `share` /
  `share_tls` servers.
- drive_pin.py: passwords (HMAC cookie, rate limits) | drive_links.py: files + links (DRIVE_DIR, LINKS_FILE)
- drive_requests.py: upload requests (inbox, shared folders, chunked uploads) | drive_trash.py: trash
- drive_photos.py: photos, thumbnails, same files | drive_routes.py: the public /d/ and /u/ routes (build_app)
- drive_server.py: ShareServer (the public server's thread), HttpFront (plain-HTTP port: ACME check + redirect to https)
- drive_phone.py: phone storage, background copies (_worker).
/admin's Drive endpoints are in routes_net.py; the page the public sees is web/drive_upload.html.
"""
import logging
import re
import queue
import threading

from config import (DRIVE_DIR as _DRIVE_DIR, DRIVE_INBOX_DIR, DRIVE_LINKS_FILE, DRIVE_REQUESTS_FILE,
                    DRIVE_SECRET_FILE, DRIVE_TRASH_DIR, DRIVE_TRASH_FILE, LOG_DIR)
from drive import drive_media as media  # noqa: F401 (drive.X users)
from drive import phonestore  # noqa: F401 (drive.X users)
from drive.phonestore import PhoneError  # noqa: F401 (drive.X users)

log = logging.getLogger("drive")

DRIVE_DIR = _DRIVE_DIR                # made by server.init() (never at import: tests, the data migration)
LINKS_FILE = DRIVE_LINKS_FILE
ZIP_DIR = LOG_DIR / "drive_zip"
FW_KEY = "drive"
INBOX_DIR = DRIVE_INBOX_DIR
PARTS_DIR = INBOX_DIR / ".parts"
REQ_FILE = DRIVE_REQUESTS_FILE
CHUNK_MAX = 32 * 1024 * 1024        # the page sends 8 MB chunks; refuse anything much bigger
DISK_RESERVE = 5 * 1024 ** 3        # never let uploads fill the disk past this
SECRET_FILE = DRIVE_SECRET_FILE
PIN_MAX_LEN = 32
PIN_IP_MAX = 8                      # wrong passwords per IP per 15 min
PIN_LINK_MAX = 40                   # wrong passwords per link per hour (all IPs)
on_received = None                  # main sets it: fn(request_name, file_name, size), called from the share thread
SKIP = {"desktop.ini", "thumbs.db", ".ds_store"}
_lock = threading.RLock()
PHONE = "phone:"                    # link key prefix of Drive items on the phone (":" can't be in a PC name)
STAGE_DRIVE = DRIVE_DIR / ".tophone"   # <hex>/<name>: uploaded here, waiting to be copied to the card
STAGE_INBOX = INBOX_DIR / ".tophone"   # <rid>/<hex>/<name>: received for a phone request, waiting for the card


class PhoneItem:
    def __init__(self, name, rel=None):
        self.name, self.rel = name, rel or "drive/" + name


def is_phone(key):
    return str(key).startswith(PHONE)


# ---------------------------------------------------------------- shared state (moved code reads it as D.<name>)
_secret_val = b""
_fails: dict = {}                    # ("ip", ip) / ("link", token) -> [times of wrong passwords]
WIN_RESERVED = re.compile(r"(?i)(con|prn|aux|nul|com[0-9¹²³]|lpt[0-9¹²³]|conin\$|conout\$)")
FOLDER_COLORS = ("blue", "green", "teal", "purple", "pink", "red", "orange", "gray")   # "" = the default (amber)
_reserve_lock = threading.Lock()      # its own lock: disk_left may ask the phone (slow), so not _lock
TRASH_DIR = DRIVE_TRASH_DIR     # <id>/<name>: PC items in the trash
TRASH_FILE = DRIVE_TRASH_FILE
PH_TRASH = ".trash"                      # the phone's Sanad/.trash/<id>/<name> (hidden: never listed)
TRASH_DAYS = 30                          # routes_net sets it from settings drive.trash_days; 0 = no trash
_filling: set = set()
# HTTPS state, set by routes_net.drive_apply: on = the HTTPS share server runs with a certificate for `ip`
TLS = {"on": False, "ip": "", "until": None, "error": ""}
HTTPS_PORT = 8771             # internal port of the HTTPS share server; the router forwards 443 to it
_q: "queue.Queue" = queue.Queue()
jobs: dict = {}          # key -> {"what", "name", "size", "state": waiting|copying|failed, "error"}
_worker_thread = None
on_job_done = None       # main sets it: fn(text) for the admin activity feed


# ---------------------------------------------------------------- the parts (re-exported: drive.X keeps working)
from drive.drive_pin import (  # noqa: E402,F401
    _secret,
    clean_pin,
    pin_auth,
    pin_cookie,
    pin_blocked,
    pin_failed,
)
from drive.drive_links import (  # noqa: E402,F401
    _visible,
    _load,
    _save,
    _dir_size,
    sync,
    lookup,
    own_file,
    count_download,
    relink,
    set_expiry,
    set_private,
    set_pin,
    safe_name,
    unique_path,
    item_path,
    delete,
    recycle,
    zip_for,
)
from drive.drive_requests import (  # noqa: E402,F401
    _rload,
    _rsave,
    _rget,
    req_live,
    req_create,
    req_never_expire,
    req_set,
    clean_sub,
    _join,
    _proot,
    req_delete,
    req_on_phone,
    req_folder,
    req_lookup,
    _staged,
    req_list,
    req_target,
    _recount,
    _colors_under,
    req_color,
    _colors_edit,
    _colors_take,
    _colors_put,
    req_mkdir,
    req_remove,
    _parts,
    _parts_size,
    _parts_pending,
    req_left,
    disk_left,
    reserve_part,
    clean_parts,
    part_meta,
    partials,
    _mark_from_internet,
    req_finish,
    req_listing,
)
from drive.drive_trash import (  # noqa: E402,F401
    _tload,
    _tsave,
    _trash_put,
    trash_listing,
    trash_of,
    _free_name,
    trash_restore,
    _trash_drop,
    trash_purge,
    trash_empty,
)
from drive.drive_photos import (  # noqa: E402,F401
    _req_all,
    _file_chunks,
    req_zip,
    _src_id,
    _fill_taken,
    req_media,
    req_thumb,
    item_thumb,
    _phone_sha,
    req_same,
    req_dup_of_part,
    drive_same,
    phone_raw,
)
from drive.drive_routes import (  # noqa: E402,F401
    build_app,
)
from drive.drive_server import (  # noqa: E402,F401
    quiet_resets,
    ShareServer,
    link,
    public_base,
    _private,
    HttpFront,
    listing,
)
from drive.drive_phone import (  # noqa: E402,F401
    jobs_list,
    _enqueue,
    _enqueue_inbox,
    _enqueue_drive_upload,
    _rmdirs,
    _done,
    stage_upload,
    queue_staged,
    phone_room,
    move,
    _worker,
    start_worker,
)


share = ShareServer()
share_tls = ShareServer(https=True)
