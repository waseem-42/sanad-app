"""Free HTTPS for Sanad Drive links: a Let's Encrypt certificate for the public IP itself (no domain needed).

Let's Encrypt issues IP-address certificates since 2026-01-15, only with the "shortlived" profile (160 hours), so
this renews every ~3 days and whenever the public IP changes. The user agreed to the Let's Encrypt Subscriber
Agreement for this (2026-11-22).

Proof of control = ACME http-01: Let's Encrypt fetches http://<IP>/.well-known/acme-challenge/<token> on port 80.
The router forwards 80 -> the Drive's plain-HTTP port (UPnP) only while a check runs; the HTTP share server
answers the challenge from `pending` (drive.build_app). Minimal ACME (RFC 8555) client: ES256 account key,
POST-as-GET, nonces, polling. Blocking calls; run in a thread.

Files (gitignored): sanad/data/drive_tls/{account.pem, account.json, key.pem, cert.pem}
"""
import base64
import hashlib
import ipaddress
import json
import logging
import threading
import time
from datetime import datetime, timedelta, timezone

import httpx

import httpssl
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature

from config import DRIVE_TLS_DIR

log = logging.getLogger("tls")

PROD = "https://acme-v02.api.letsencrypt.org/directory"
STAGING = "https://acme-staging-v02.api.letsencrypt.org/directory"
DIR = DRIVE_TLS_DIR
RENEW_BEFORE = timedelta(hours=72)        # 160 h certificates: renew after ~3.7 days
UA = "Sanad-Drive/1.0 (home file sharing; minimal ACME client)"

pending: dict[str, str] = {}              # http-01 token -> key authorization (served by the HTTP share server)
_lock = threading.Lock()


class AcmeError(Exception):
    pass


def b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _load_or_make_key(path):
    if path.exists():
        return serialization.load_pem_private_key(path.read_bytes(), None)
    k = ec.generate_private_key(ec.SECP256R1())
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                     serialization.NoEncryption()))
    return k


class Acme:
    def __init__(self, directory=PROD, account_file="account"):
        self.http = httpx.Client(verify=httpssl.SSL, timeout=30, headers={"User-Agent": UA})
        self.dir = self.http.get(directory).raise_for_status().json()
        self.key = _load_or_make_key(DIR / f"{account_file}.pem")
        self.acct_file = DIR / f"{account_file}.json"
        nums = self.key.public_key().public_numbers()
        self.jwk = {"crv": "P-256", "kty": "EC", "x": b64(nums.x.to_bytes(32, "big")), "y": b64(nums.y.to_bytes(32, "big"))}
        self.thumb = b64(hashlib.sha256(json.dumps(self.jwk, sort_keys=True, separators=(",", ":")).encode()).digest())
        self.kid = None
        self.nonce = None

    def _nonce(self):
        if self.nonce:
            n, self.nonce = self.nonce, None
            return n
        return self.http.head(self.dir["newNonce"]).headers["Replay-Nonce"]

    def post(self, url, payload, retry=True):
        """Signed POST; payload None = POST-as-GET."""
        prot = {"alg": "ES256", "nonce": self._nonce(), "url": url}
        prot.update({"kid": self.kid} if self.kid else {"jwk": self.jwk})
        p64 = b64(json.dumps(prot).encode())
        body64 = "" if payload is None else b64(json.dumps(payload).encode())
        der = self.key.sign(f"{p64}.{body64}".encode(), ec.ECDSA(hashes.SHA256()))
        r, s = decode_dss_signature(der)
        sig = b64(r.to_bytes(32, "big") + s.to_bytes(32, "big"))
        resp = self.http.post(url, content=json.dumps({"protected": p64, "payload": body64, "signature": sig}),
                              headers={"Content-Type": "application/jose+json"})
        self.nonce = resp.headers.get("Replay-Nonce")
        if resp.status_code >= 400:
            try:
                err = resp.json()
            except Exception:
                err = {"detail": resp.text[:200]}
            if retry and err.get("type", "").endswith(":badNonce"):
                return self.post(url, payload, retry=False)
            raise AcmeError(f"{err.get('type', resp.status_code)}: {err.get('detail', '')}")
        return resp

    def account(self):
        if self.acct_file.exists():
            self.kid = json.loads(self.acct_file.read_text())["kid"]
            return
        r = self.post(self.dir["newAccount"], {"termsOfServiceAgreed": True})   # agreed by the user, 2026-11-22
        self.kid = r.headers["Location"]
        self.acct_file.write_text(json.dumps({"kid": self.kid, "tos": self.dir.get("meta", {}).get("termsOfService"),
                                              "agreed": datetime.now().isoformat(timespec="seconds")}))
        log.info("Let's Encrypt account created")

    def _poll(self, url, until=("valid",), fail=("invalid",), secs=90):
        end = time.time() + secs
        while time.time() < end:
            d = self.post(url, None).json()
            if d.get("status") in until:
                return d
            if d.get("status") in fail:
                ch = [c.get("error") for c in d.get("challenges", []) if c.get("error")]
                raise AcmeError(f"{d.get('status')}: {ch[0].get('detail') if ch else d.get('error', d)}")
            time.sleep(2)
        raise AcmeError(f"timed out waiting for {url}")

    def issue(self, ip: str, open_port80, close_port80):
        """Order a certificate for `ip`; returns (key PEM, cert chain PEM)."""
        self.account()
        order = {"identifiers": [{"type": "ip", "value": ip}]}
        if "shortlived" in self.dir.get("meta", {}).get("profiles", {}):
            order["profile"] = "shortlived"
        r = self.post(self.dir["newOrder"], order)
        order_url, od = r.headers["Location"], r.json()
        try:
            for az_url in od["authorizations"]:
                az = self.post(az_url, None).json()
                if az.get("status") == "valid":
                    continue
                ch = next(c for c in az["challenges"] if c["type"] == "http-01")
                pending[ch["token"]] = f"{ch['token']}.{self.thumb}"
                open_port80()
                self.post(ch["url"], {})
                self._poll(az_url)
        finally:
            pending.clear()
            close_port80()
        key = ec.generate_private_key(ec.SECP256R1())
        csr = (x509.CertificateSigningRequestBuilder()
               .subject_name(x509.Name([]))          # IP certificates carry the address only in the SAN
               .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address(ip))]), critical=False)
               .sign(key, hashes.SHA256()))
        self.post(od["finalize"], {"csr": b64(csr.public_bytes(serialization.Encoding.DER))})
        od = self._poll(order_url, fail=("invalid",))
        chain = self.post(od["certificate"], None).text
        key_pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                    serialization.NoEncryption()).decode()
        return key_pem, chain


def cert_info(path=None):
    """{'ips': [...], 'not_after': datetime, 'issuer': str} of the saved certificate, or None."""
    path = path or DIR / "cert.pem"
    if not path.exists():
        return None
    c = x509.load_pem_x509_certificate(path.read_bytes())
    try:
        ips = [str(i) for i in c.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
               .get_values_for_type(x509.IPAddress)]
    except x509.ExtensionNotFound:
        ips = []
    return {"ips": ips, "not_after": c.not_valid_after_utc, "issuer": c.issuer.rfc4514_string()}


def usable(ip: str) -> bool:
    """A saved certificate covers `ip` and is still valid for at least an hour."""
    i = cert_info()
    return bool(i and ip in i["ips"] and i["not_after"] - datetime.now(timezone.utc) > timedelta(hours=1))


def needs_renewal(ip: str) -> bool:
    i = cert_info()
    return not (i and ip in i["ips"] and i["not_after"] - datetime.now(timezone.utc) > RENEW_BEFORE)


def renew(ip: str, open_port80, close_port80, directory=PROD) -> bool:
    """Get a fresh certificate for `ip` and save it (key first, then cert: the share server reloads both)."""
    with _lock:
        acme = Acme(directory, "account" if directory == PROD else "account-staging")
        key_pem, chain = acme.issue(ip, open_port80, close_port80)
        if directory != PROD:
            (DIR / "staging-cert.pem").write_text(chain)
            return True
        tmp_k, tmp_c = DIR / "key.pem.new", DIR / "cert.pem.new"
        tmp_k.write_text(key_pem)
        tmp_c.write_text(chain)
        tmp_k.replace(DIR / "key.pem")
        tmp_c.replace(DIR / "cert.pem")
        i = cert_info()
        log.info("HTTPS certificate for %s until %s", ip, i["not_after"].strftime("%Y-%m-%d %H:%M UTC"))
        return True
