"""Two-layer auth: Cloudflare Access JWT (optional, verified when configured) + app password session cookie."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import threading
import time

import httpx
from fastapi import Request

COOKIE = "karaoke_session"
MAX_AGE = 30 * 24 * 3600


def client_ip(request: Request, trust_cf: bool) -> str:
    if trust_cf:
        ip = request.headers.get("cf-connecting-ip")
        if ip:
            return ip.strip()
    return request.client.host if request.client else "unknown"


# ---------------------------------------------------------------- session cookie
def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def make_session(key: str, now: float | None = None) -> str:
    payload = _b64(json.dumps({"iat": int(now or time.time()), "n": secrets.token_hex(4)}).encode())
    sig = _b64(hmac.new(key.encode(), payload.encode(), hashlib.sha256).digest())
    return f"{payload}.{sig}"


def check_session(key: str, token: str | None, now: float | None = None) -> bool:
    if not key or not token or "." not in token:
        return False
    payload, sig = token.rsplit(".", 1)
    good = _b64(hmac.new(key.encode(), payload.encode(), hashlib.sha256).digest())
    if not hmac.compare_digest(good, sig):
        return False
    try:
        iat = int(json.loads(_unb64(payload))["iat"])
    except (ValueError, KeyError, TypeError):
        return False
    return 0 <= (now or time.time()) - iat <= MAX_AGE


def check_password(expected: str, given: str | None) -> bool:
    if not expected or given is None:
        return False
    return hmac.compare_digest(hashlib.sha256(expected.encode()).digest(), hashlib.sha256(given.encode()).digest())


# ---------------------------------------------------------------- Cloudflare Access
class AccessVerifier:
    def __init__(self, team_domain: str, aud: str, transport: httpx.BaseTransport | None = None):
        self.team = team_domain.strip().removeprefix("https://").rstrip("/")
        self.aud = aud.strip()
        self.transport = transport
        self._keys: dict = {}
        self._fetched = 0.0
        self._lock = threading.Lock()

    @property
    def enabled(self) -> bool:
        return bool(self.team and self.aud)

    def _jwks(self, force: bool = False) -> dict:
        with self._lock:
            if force or not self._keys or time.time() - self._fetched > 12 * 3600:
                with httpx.Client(timeout=10, transport=self.transport) as c:
                    r = c.get(f"https://{self.team}/cdn-cgi/access/certs")
                    r.raise_for_status()
                    self._keys = {k["kid"]: k for k in r.json().get("keys", [])}
                    self._fetched = time.time()
            return self._keys

    def verify(self, token: str | None) -> dict | None:
        if not token:
            return None
        import jwt
        from jwt.algorithms import RSAAlgorithm

        try:
            kid = jwt.get_unverified_header(token).get("kid")
            keys = self._jwks()
            if kid not in keys:
                keys = self._jwks(force=True)
            jwk = keys.get(kid)
            if not jwk:
                return None
            pub = RSAAlgorithm.from_jwk(json.dumps(jwk))
            return jwt.decode(token, pub, algorithms=["RS256"], audience=self.aud,
                              issuer=f"https://{self.team}", leeway=30)
        except Exception:  # noqa: BLE001
            return None
