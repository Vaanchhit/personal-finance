"""The signed-in user's profile, personal access tokens and connections
(Gmail, inbound email address, WhatsApp number, LLM usage)."""
from uuid import UUID

from cryptography.fernet import InvalidToken
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import budget
from ..cash import conversation, linking, twilio, whatsapp
from ..cash import service as cash
from ..config import get_settings
from ..crypto import CryptoNotConfigured, decrypt, encrypt, sign_state, verify_state
from ..db import get_db
from ..integrations import google
from ..llm.service import usage_summary
from ..models import ApiToken, Integration, User
from ..phones import normalise_phone
from ..sync import gmail_cadence, state
from ..sync.gmail_sync import NOTICE_KEY, RETRY_KEY, RUN_KEY, integration_for, sync_user
from .deps import current_user, hash_token, interactive_user, new_ingest_token, new_personal_token
from .serialize import iso
from ..clock import now_local

router = APIRouter(prefix="/api")


# ----------------------------------------------------------------- profile

def _inbound(user: User) -> dict:
    s = get_settings()
    return {"token": user.ingest_token,
            "webhook_url": f"{s.backend_public_url.rstrip('/')}/api/inbound/email/{user.ingest_token}",
            "address": f"{user.ingest_token}@{s.inbound_email_domain}" if s.inbound_email_domain else None}


def _me(user: User) -> dict:
    return {"id": str(user.id), "email": user.email, "display_name": user.display_name,
            "whatsapp_number": user.whatsapp_number, "whatsapp_pending_number": user.whatsapp_pending_number,
            "auth_mode": get_settings().auth_mode}


@router.get("/me")
def me(user: User = Depends(current_user)):
    return _me(user)


class ProfileIn(BaseModel):
    display_name: str | None = Field(None, max_length=80)
    whatsapp_number: str | None = Field(None, max_length=30)   # "" clears it


@router.patch("/me")
def update_me(body: ProfileIn, db: Session = Depends(get_db), user: User = Depends(interactive_user)):
    """A new WhatsApp number is not trusted until you send the returned code
    from that phone ("LINK 123456"); until then it routes nothing."""
    out: dict = {}
    if body.display_name is not None:
        user.display_name = body.display_name.strip() or None
    if body.whatsapp_number is not None:
        if body.whatsapp_number.strip() == "":
            linking.clear(user)
        else:
            number = normalise_phone(body.whatsapp_number)
            if not number:
                raise HTTPException(422, "That doesn't look like a phone number. Use the international form, "
                                         "e.g. +91 98200 12345")
            if number != user.whatsapp_number:
                code = linking.start(db, user, number)
                sender = get_settings().twilio_whatsapp_from.removeprefix("whatsapp:") or "the Ledger WhatsApp number"
                out = {"link_code": code, "link_instructions": f"From {number}, send LINK {code} to {sender} "
                                                               "within 30 minutes."}
    db.commit()
    return {**_me(user), **out}


# ----------------------------------------------------------------- personal access tokens

class TokenIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)


def _token_dict(t: ApiToken) -> dict:
    return {"id": str(t.id), "name": t.name, "prefix": t.token_prefix, "created_at": iso(t.created_at),
            "last_used_at": iso(t.last_used_at), "revoked": t.revoked_at is not None}


@router.get("/tokens")
def list_tokens(db: Session = Depends(get_db), user: User = Depends(current_user)):
    rows = db.scalars(select(ApiToken).where(ApiToken.user_id == user.id).order_by(ApiToken.created_at.desc())).all()
    return [_token_dict(t) for t in rows]


@router.post("/tokens")
def create_token(body: TokenIn, db: Session = Depends(get_db), user: User = Depends(interactive_user)):
    """The token is returned once; only its hash is stored."""
    token = new_personal_token()
    row = ApiToken(user_id=user.id, name=body.name.strip(), token_prefix=token[:12], token_hash=hash_token(token))
    db.add(row)
    db.commit()
    return {**_token_dict(row), "token": token}


@router.delete("/tokens/{token_id}")
def revoke_token(token_id: UUID, db: Session = Depends(get_db), user: User = Depends(interactive_user)):
    row = db.get(ApiToken, token_id)
    if not row or row.user_id != user.id:
        raise HTTPException(404, "Token not found")
    row.revoked_at = row.revoked_at or now_local().replace(microsecond=0)
    db.commit()
    return _token_dict(row)


# ----------------------------------------------------------------- connections overview

@router.get("/integrations")
def integrations(db: Session = Depends(get_db), user: User = Depends(current_user)):
    s = get_settings()
    integ = integration_for(db, user.id)
    wa = state.get(db, user.id, conversation.KEY)
    log = state.get(db, user.id, conversation.LOG_KEY).get("items", [])[-8:]
    out = {
        "google": {"configured": google.configured(), "connected": bool(integ and integ.status != "revoked"),
                   "status": integ.status if integ else None, "email": integ.account_email if integ else None,
                   "last_sync_at": iso(integ.last_sync_at) if integ else None,
                   "last_error": integ.last_error if integ else None, "push": bool(s.gmail_pubsub_topic),
                   "cadence": gmail_cadence.status(db, user.id),
                   "backlog": len(state.get(db, user.id, RUN_KEY).get("pending", [])),
                   "retry_queue": len(state.get(db, user.id, RETRY_KEY).get("ids", {})),
                   "notice": state.get(db, user.id, NOTICE_KEY).get("notice")},
        "inbound_email": _inbound(user),
        "whatsapp": {"number": user.whatsapp_number, "pending_number": user.whatsapp_pending_number,
                     "twilio_configured": twilio.configured(),
                     "meta_configured": whatsapp.configured(), "mode": s.twilio_mode,
                     "webhook_url": s.twilio_webhook_url or f"{s.backend_public_url.rstrip('/')}/webhooks/twilio/whatsapp",
                     "sender": s.twilio_whatsapp_from or None, "template_configured": bool(s.twilio_checkin_content_sid),
                     "last_inbound_at": wa.get("last_inbound_at"), "in_24h_window": conversation.in_window(db, user.id),
                     "reminder": cash.due_reminder(db, user.id), "recent": log},
        "llm": usage_summary(db, user.id),
    }
    db.commit()
    return out


@router.post("/inbound/rotate")
def rotate_inbound(db: Session = Depends(get_db), user: User = Depends(interactive_user)):
    """New secret inbound address; the old one stops working immediately."""
    user.ingest_token = new_ingest_token()
    db.commit()
    return _inbound(user)


# ----------------------------------------------------------------- Gmail

@router.get("/integrations/google/start")
def google_start(user: User = Depends(interactive_user)):
    if not google.configured():
        raise HTTPException(400, "Gmail is not configured on the server (GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET, "
                                 "TOKEN_ENCRYPTION_KEY)")
    return {"url": google.authorization_url(sign_state({"uid": str(user.id), "p": "google"}))}


class GoogleCompleteIn(BaseModel):
    code: str = Field(min_length=1, max_length=2000)
    state: str = Field(min_length=1, max_length=2000)


@router.post("/integrations/google/complete")
def google_complete(body: GoogleCompleteIn, db: Session = Depends(get_db), user: User = Depends(interactive_user)):
    """Google redirects the browser to the frontend (/integrations/google), which
    posts the code here *with the signed-in user's session*. The state must
    have been issued to this same user, so a code obtained by someone else
    can't be attached to your account (login CSRF)."""
    data = verify_state(body.state)
    if not data or data.get("p") != "google":
        raise HTTPException(400, "This Gmail sign-in link has expired; start again from Settings")
    if data.get("uid") != str(user.id):
        raise HTTPException(403, "This Gmail sign-in was started by a different account")
    try:
        tokens = google.exchange_code(body.code)
        refresh = tokens.get("refresh_token")
        if not refresh:
            raise HTTPException(400, "Google sent no refresh token; remove Ledger's access at "
                                     "myaccount.google.com/permissions and connect again")
        profile = google.GmailClient(refresh).profile()
    except google.GoogleError as exc:
        raise HTTPException(502, "Google rejected the connection, try again") from exc
    address = (profile.get("emailAddress") or "").strip().lower() or None
    if address and db.scalar(select(Integration).where(Integration.provider == "google", Integration.user_id != user.id,
                                                       func.lower(Integration.account_email) == address)):
        google.revoke(refresh)
        raise HTTPException(409, "That Gmail account is already connected to another Ledger user")
    integ = integration_for(db, user.id)
    if not integ:
        integ = Integration(user_id=user.id, provider="google")
        db.add(integ)
    integ.encrypted_refresh_token = encrypt(refresh)
    integ.account_email = address
    integ.scopes = tokens.get("scope", google.SCOPE)
    integ.status, integ.last_error, integ.history_id, integ.watch_expires_at = "connected", None, None, None
    state.put(db, user.id, RUN_KEY, {})   # a new connection starts a fresh backfill
    db.commit()
    return {"status": "connected", "email": address}


@router.post("/integrations/google/sync")
def google_sync_now(db: Session = Depends(get_db), user: User = Depends(current_user)):
    import time
    if not integration_for(db, user.id):
        raise HTTPException(400, "Gmail is not connected")
    if not google.configured():
        raise HTTPException(400, "Gmail is not configured on the server")
    end = time.monotonic() + 40
    with budget.deadline(end):
        return sync_user(db, user, deadline=end)


@router.delete("/integrations/google")
def google_disconnect(db: Session = Depends(get_db), user: User = Depends(interactive_user)):
    integ: Integration | None = integration_for(db, user.id)
    if not integ:
        return {"ok": True}
    try:   # best effort: tell Google to drop the grant; the stored copy is deleted regardless
        if integ.encrypted_refresh_token:
            google.revoke(decrypt(integ.encrypted_refresh_token))
    except (CryptoNotConfigured, InvalidToken):
        pass
    db.delete(integ)
    db.commit()
    return {"ok": True}
