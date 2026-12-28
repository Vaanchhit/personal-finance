"""Request authentication → the current user.

Three ways in, all resolving to a row in `users`:

  Authorization: Bearer pat_…     personal access token (scripts, Claude, other clients)
  Authorization: Bearer <JWT>     Supabase Auth session (AUTH_MODE=supabase)
  nothing                         AUTH_MODE=dev only: the first user (local single-user use, tests)

Supabase tokens are verified locally: HS256 with SUPABASE_JWT_SECRET, or
RS256/ES256 against the project's JWKS. ALLOWED_EMAILS restricts who may sign in."""
import hashlib
import secrets
import uuid
from functools import lru_cache
from typing import Annotated

import jwt
from fastapi import Depends, Header, HTTPException, Query, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from ..models import ApiToken, User
from ..clock import now_local

PAT_PREFIX = "pat_"
Month = Annotated[str | None, Query(pattern=r"^20[0-9]{2}-(0[1-9]|1[0-2])$")]      # 2027-01


# ----------------------------------------------------------------- tokens

def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def new_personal_token() -> str:
    return PAT_PREFIX + secrets.token_urlsafe(32)


def new_ingest_token() -> str:
    return secrets.token_urlsafe(18).replace("-", "x").replace("_", "y").lower()


def _user_from_pat(db: Session, token: str) -> User | None:
    row = db.scalar(select(ApiToken).where(ApiToken.token_hash == hash_token(token), ApiToken.revoked_at.is_(None)))
    if not row:
        return None
    row.last_used_at = now_local().replace(microsecond=0)
    db.commit()
    return db.get(User, row.user_id)


# ----------------------------------------------------------------- Supabase JWTs

@lru_cache(maxsize=4)
def _jwks_client(url: str) -> jwt.PyJWKClient:
    return jwt.PyJWKClient(url, cache_keys=True, lifespan=3600)


def verify_supabase_jwt(token: str) -> dict:
    s = get_settings()
    try:
        header = jwt.get_unverified_header(token)
    except jwt.PyJWTError as exc:
        raise HTTPException(401, f"Malformed token: {exc}") from exc
    alg = header.get("alg", "")
    try:
        if alg == "HS256":
            if not s.supabase_jwt_secret:
                raise HTTPException(401, "Unsupported token")
            key = s.supabase_jwt_secret
        elif alg in ("RS256", "ES256", "EdDSA"):
            if not s.supabase_url:
                raise HTTPException(500, "SUPABASE_URL is not configured (needed for JWKS)")
            key = _jwks_client(f"{s.supabase_url.rstrip('/')}/auth/v1/.well-known/jwks.json") \
                .get_signing_key_from_jwt(token).key
        else:
            raise HTTPException(401, f"Unsupported token algorithm {alg!r}")
        issuer = s.supabase_jwt_issuer.rstrip("/") or \
            (f"{s.supabase_url.rstrip('/')}/auth/v1" if s.supabase_url else None)
        return jwt.decode(token, key, algorithms=[alg], audience=s.supabase_jwt_audience, issuer=issuer,
                          leeway=30, options={"require": ["exp", "sub"]})
    except jwt.ExpiredSignatureError as exc:
        raise HTTPException(401, "Session expired, sign in again") from exc
    except jwt.PyJWTError as exc:
        raise HTTPException(401, f"Invalid token: {exc}") from exc


def user_for_claims(db: Session, claims: dict) -> User:
    """Map a verified Supabase identity to a users row, creating it on first login.
    A pre-existing row with the same email and no auth link (e.g. data copied
    from a local database) is claimed instead of creating a second user."""
    s = get_settings()
    email = (claims.get("email") or "").strip().lower() or None
    allowed = s.allowed_email_set
    if allowed and (not email or email not in allowed):
        raise HTTPException(403, "This account is not allowed to use this ledger")
    try:
        sub = uuid.UUID(str(claims["sub"]))
    except (KeyError, ValueError) as exc:
        raise HTTPException(401, "Token has no valid subject") from exc
    user = db.scalar(select(User).where(User.auth_user_id == sub))
    if not user and email:
        user = db.scalar(select(User).where(func.lower(User.email) == email, User.auth_user_id.is_(None)))
        if user:
            user.auth_user_id = sub
    if not user:
        if not allowed and not s.open_signup and db.scalar(select(User.id).where(User.auth_user_id.is_not(None))
                                                           .limit(1)):
            raise HTTPException(403, "This ledger is private")
        meta = claims.get("user_metadata") or {}
        user = User(auth_user_id=sub, email=email, display_name=meta.get("full_name") or meta.get("name")
                    or (email.split("@")[0] if email else None))
        db.add(user)
    if email and not user.email:
        user.email = email
    if not user.ingest_token:
        user.ingest_token = new_ingest_token()
    db.commit()
    return user


# ----------------------------------------------------------------- dependencies

def _dev_user(db: Session) -> User:
    user = db.scalar(select(User).order_by(User.created_at))
    if not user:
        user = User(display_name="Me", ingest_token=new_ingest_token())
        db.add(user)
        db.commit()
    elif not user.ingest_token:
        user.ingest_token = new_ingest_token()
        db.commit()
    return user


def current_user(request: Request, db: Session = Depends(get_db),
                 authorization: str | None = Header(default=None)) -> User:
    s = get_settings()
    token = authorization[7:].strip() if authorization and authorization.lower().startswith("bearer ") else None
    if token and token.startswith(PAT_PREFIX):
        user = _user_from_pat(db, token)
        if not user:
            raise HTTPException(401, "Invalid or revoked personal access token")
        request.state.auth_method = "pat"
        return user
    if s.auth_mode == "supabase":
        if not token:
            raise HTTPException(401, "Sign in required")
        request.state.auth_method = "session"
        return user_for_claims(db, verify_supabase_jwt(token))
    if s.auth_mode != "dev":
        raise HTTPException(500, f"Unknown AUTH_MODE {s.auth_mode!r}")
    if s.dev_auth_refusal:
        raise HTTPException(500, s.dev_auth_refusal)
    request.state.auth_method = "dev"
    return _dev_user(db)


def interactive_user(request: Request, user: User = Depends(current_user)) -> User:
    """For sensitive actions (creating tokens, connecting accounts): a signed-in
    session, not a personal access token."""
    if getattr(request.state, "auth_method", None) == "pat":
        raise HTTPException(403, "Personal access tokens cannot do this; use the dashboard")
    return user


def require_cron(authorization: str | None = Header(default=None),
                 x_cron_secret: str | None = Header(default=None)) -> None:
    secret = get_settings().cron_secret
    given = (authorization[7:].strip() if authorization and authorization.lower().startswith("bearer ")
             else (x_cron_secret or ""))
    if not secret or not secrets.compare_digest(given.encode(), secret.encode()):
        raise HTTPException(401, "Invalid cron secret")
