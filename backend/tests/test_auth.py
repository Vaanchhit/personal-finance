"""Supabase JWT auth, personal access tokens and dev mode."""
import time
import uuid

import jwt
import pytest

from app.config import get_settings
from app.models import ApiToken, User

SECRET = "test-jwt-secret-at-least-32-bytes-long!!"


def token(sub=None, email="asha@example.com", exp_in=3600, secret=SECRET, aud="authenticated", **extra):
    claims = {"sub": str(sub or uuid.uuid4()), "email": email, "aud": aud, "exp": int(time.time()) + exp_in,
              "role": "authenticated", **extra}
    return jwt.encode(claims, secret, algorithm="HS256")


@pytest.fixture
def supabase_mode(monkeypatch):
    monkeypatch.setattr(get_settings(), "auth_mode", "supabase")


def bearer(t):
    return {"Authorization": f"Bearer {t}"}


def test_dev_mode_uses_first_user(client, user):
    r = client.get("/api/me")
    assert r.status_code == 200 and r.json()["id"] == str(user.id)


def test_dev_mode_refused_when_deployed(client, user, monkeypatch):
    monkeypatch.setenv("VERCEL", "1")
    assert client.get("/api/me").status_code == 500


def test_supabase_requires_a_session(client, db, supabase_mode):
    assert client.get("/api/overview").status_code == 401
    assert client.get("/api/me", headers=bearer("not-a-jwt")).status_code == 401


def test_supabase_jwt_creates_user_on_first_login(client, db, supabase_mode):
    sub = uuid.uuid4()
    r = client.get("/api/me", headers=bearer(token(sub, user_metadata={"full_name": "Asha Mehta"})))
    assert r.status_code == 200
    u = db.query(User).filter_by(auth_user_id=sub).one()
    assert u.email == "asha@example.com" and u.display_name == "Asha Mehta" and u.ingest_token
    # second request maps to the same row
    assert client.get("/api/me", headers=bearer(token(sub))).json()["id"] == str(u.id)
    assert db.query(User).count() == 1


def test_supabase_jwt_rejections(client, db, supabase_mode):
    assert client.get("/api/me", headers=bearer(token(exp_in=-120))).status_code == 401          # expired
    assert client.get("/api/me", headers=bearer(token(secret="x" * 40))).status_code == 401     # wrong key
    assert client.get("/api/me", headers=bearer(token(aud="anon"))).status_code == 401          # wrong audience
    assert db.query(User).count() == 0


def test_allowed_emails(client, db, supabase_mode, monkeypatch):
    monkeypatch.setattr(get_settings(), "allowed_emails", "owner@example.com, other@example.com")
    assert client.get("/api/me", headers=bearer(token(email="intruder@example.com"))).status_code == 403
    assert client.get("/api/me", headers=bearer(token(email="Owner@Example.com"))).status_code == 200


def test_existing_row_is_claimed_by_email(client, db, user, supabase_mode):
    """Data copied from a local database (user row without an auth link) is
    claimed by the owner's first sign-in instead of starting empty."""
    user.email = "asha@example.com"
    db.commit()
    sub = uuid.uuid4()
    assert client.get("/api/me", headers=bearer(token(sub))).json()["id"] == str(user.id)
    db.refresh(user)
    assert user.auth_user_id == sub


def test_personal_access_tokens(client, db, user):
    created = client.post("/api/tokens", json={"name": "claude"}).json()
    pat = created["token"]
    assert pat.startswith("pat_") and created["prefix"] == pat[:12]
    row = db.query(ApiToken).one()
    assert row.token_hash != pat and pat not in row.token_hash          # only the hash is stored
    assert "token" not in client.get("/api/tokens").json()[0]
    # usable for normal reads, also in supabase mode
    get_settings().auth_mode = "supabase"
    try:
        assert client.get("/api/me", headers=bearer(pat)).json()["id"] == str(user.id)
        # …but not for creating more tokens
        assert client.post("/api/tokens", json={"name": "x"}, headers=bearer(pat)).status_code == 403
        assert client.get("/api/me", headers=bearer("pat_wrong")).status_code == 401
    finally:
        get_settings().auth_mode = "dev"
    client.delete(f"/api/tokens/{created['id']}")
    assert client.get("/api/me", headers=bearer(pat)).status_code == 401
    db.refresh(row)
    assert row.last_used_at is not None and row.revoked_at is not None


def test_users_see_only_their_own_data(client, db, user, supabase_mode):
    from datetime import datetime

    from app.processing.ledger import add_manual
    add_manual(db, user.id, amount=99, direction="debit", when=datetime(2026, 12, 1, 10), description="Cash: tea",
               category="Food", subcategory="Cafe")
    db.commit()
    other = client.get("/api/transactions", headers=bearer(token(email="someone@example.com"))).json()
    assert other["total"] == 0


def test_cron_requires_secret(client, db):
    assert client.post("/api/cron/tick").status_code == 401
    assert client.post("/api/cron/tick", headers=bearer("wrong")).status_code == 401
    r = client.post("/api/cron/tick", headers=bearer("test-cron-secret"))
    assert r.status_code == 200 and "results" in r.json()


def test_asymmetric_supabase_keys_via_jwks(client, db, supabase_mode, monkeypatch):
    """New Supabase projects sign sessions with ES256; the public key comes from JWKS."""
    from types import SimpleNamespace

    from cryptography.hazmat.primitives.asymmetric import ec

    from app.api import deps
    private = ec.generate_private_key(ec.SECP256R1())
    other = ec.generate_private_key(ec.SECP256R1())
    monkeypatch.setattr(get_settings(), "supabase_url", "https://example.supabase.co")
    monkeypatch.setattr(deps, "_jwks_client", lambda url: SimpleNamespace(
        get_signing_key_from_jwt=lambda t: SimpleNamespace(key=private.public_key())))
    claims = {"sub": str(uuid.uuid4()), "email": "asha@example.com", "aud": "authenticated",
              "exp": int(time.time()) + 600, "iss": "https://example.supabase.co/auth/v1"}
    good = jwt.encode(claims, private, algorithm="ES256")
    forged = jwt.encode(claims, other, algorithm="ES256")
    assert client.get("/api/me", headers=bearer(good)).status_code == 200
    assert client.get("/api/me", headers=bearer(forged)).status_code == 401


def test_auth_defaults_to_supabase(monkeypatch):
    from app.config import Settings
    monkeypatch.delenv("AUTH_MODE", raising=False)
    assert Settings(_env_file=None).auth_mode == "supabase"


def test_dev_mode_refused_on_postgres(client, user, monkeypatch):
    monkeypatch.setattr(get_settings(), "database_url", "postgresql://u:p@db.example.test:6543/postgres")
    r = client.get("/api/me")
    assert r.status_code == 500 and "SQLite" in r.json()["detail"]


def test_issuer_is_checked_when_supabase_url_is_set(client, db, supabase_mode, monkeypatch):
    monkeypatch.setattr(get_settings(), "supabase_url", "https://proj.supabase.co")
    assert client.get("/api/me", headers=bearer(token(iss="https://evil.example.test/auth/v1"))).status_code == 401
    assert client.get("/api/me", headers=bearer(token())).status_code == 401              # no iss at all
    assert client.get("/api/me", headers=bearer(token(iss="https://proj.supabase.co/auth/v1"))).status_code == 200
