import json
import time

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm

from app.auth import AccessVerifier, check_password, check_session, make_session

TEAM = "team.cloudflareaccess.com"
AUD = "aud-123"


@pytest.fixture(scope="module")
def keypair():
    k = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = json.loads(RSAAlgorithm.to_jwk(k.public_key()))
    jwk["kid"] = "kid1"
    return k, jwk


def verifier(jwk):
    t = httpx.MockTransport(lambda req: httpx.Response(200, json={"keys": [jwk]}))
    return AccessVerifier(TEAM, AUD, transport=t)


def token(k, **over):
    claims = {"aud": [AUD], "iss": f"https://{TEAM}", "email": "henri@yoshikigo.top",
              "exp": int(time.time()) + 600, "iat": int(time.time())}
    claims.update(over)
    return jwt.encode(claims, k, algorithm="RS256", headers={"kid": "kid1"})


def test_access_valid(keypair):
    k, jwk = keypair
    assert verifier(jwk).verify(token(k))["email"] == "henri@yoshikigo.top"


def test_access_wrong_aud(keypair):
    k, jwk = keypair
    assert verifier(jwk).verify(token(k, aud=["other"])) is None


def test_access_expired(keypair):
    k, jwk = keypair
    assert verifier(jwk).verify(token(k, exp=int(time.time()) - 3600)) is None


def test_access_garbage(keypair):
    _, jwk = keypair
    assert verifier(jwk).verify("not.a.jwt") is None
    assert verifier(jwk).verify(None) is None


def test_session_cookie():
    tok = make_session("key")
    assert check_session("key", tok)
    assert not check_session("other", tok)
    assert not check_session("key", tok[:-2] + "xx")
    assert not check_session("key", make_session("key", now=time.time() - 40 * 86400))
    assert not check_session("", tok)


def test_password():
    assert check_password("a", "a") and not check_password("a", "b") and not check_password("", "")


def test_middleware_enforces_access(data_dir, monkeypatch, keypair):
    k, jwk = keypair
    monkeypatch.setenv("CF_ACCESS_TEAM_DOMAIN", TEAM)
    monkeypatch.setenv("CF_ACCESS_AUD", AUD)
    from app.config import reset_settings
    reset_settings()
    from fastapi.testclient import TestClient
    from app.main import create_app
    app = create_app()
    app.state.access = verifier(jwk)
    with TestClient(app) as c:
        assert c.get("/api/health").status_code == 200           # local healthcheck stays open
        assert c.post("/api/login", json={"password": "secret-pw"}).status_code == 403
        h = {"Cf-Access-Jwt-Assertion": token(k)}
        assert c.post("/api/login", json={"password": "secret-pw"}, headers=h).status_code == 204
        assert c.get("/api/songs", headers=h).status_code == 200
