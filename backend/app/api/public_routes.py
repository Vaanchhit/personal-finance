"""Endpoints called by machines, not by a signed-in browser. Each carries its
own proof instead of a user session:

  POST /api/cron/tick                      CRON_SECRET bearer (GitHub Actions)
  POST /api/integrations/google/push       GMAIL_PUSH_TOKEN in the Pub/Sub push URL
  POST /api/inbound/email/{ingest_token}   the user's secret ingest token
  POST /webhooks/twilio/whatsapp           X-Twilio-Signature (HMAC-SHA1, auth token)
  GET/POST /webhooks/whatsapp              Meta Cloud API (verify token / app-secret signature)
"""
import base64
import hashlib
import hmac
import json
import logging
import secrets
import time

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import PlainTextResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import budget
from ..cash import conversation, linking, twilio, whatsapp
from ..config import get_settings
from ..db import get_db
from ..ingestion import inbound
from ..ingestion.pipeline import ingest_email
from ..models import Integration, User
from ..phones import normalise_phone
from ..sync.cron import MAX_BUDGET_SECONDS, tick
from ..sync.gmail_sync import sync_user
from .deps import require_cron
from ..clock import now_local

log = logging.getLogger(__name__)
router = APIRouter()


# ----------------------------------------------------------------- cron

@router.api_route("/api/cron/tick", methods=["GET", "POST"], dependencies=[Depends(require_cron)])
def cron_tick(budget: float = 40.0, db: Session = Depends(get_db)):
    return tick(db, budget_seconds=min(max(budget, 5.0), MAX_BUDGET_SECONDS))


# ----------------------------------------------------------------- Gmail push

@router.post("/api/integrations/google/push", status_code=204)
async def google_push(request: Request, token: str = "", db: Session = Depends(get_db)):
    expected = get_settings().gmail_push_token
    if not expected or not secrets.compare_digest(token.encode(), expected.encode()):
        raise HTTPException(403, "Invalid push token")
    try:
        envelope = await request.json()
        data = json.loads(base64.b64decode(envelope["message"]["data"]))
        address = str(data["emailAddress"]).lower()
    except (ValueError, KeyError, TypeError):
        return Response(status_code=204)   # ack malformed messages so Pub/Sub does not retry forever
    # a Gmail address can be connected to only one user (enforced on connect and by a unique index)
    integ = db.scalar(select(Integration).where(Integration.provider == "google", Integration.status == "connected",
                                                func.lower(Integration.account_email) == address)
                      .order_by(Integration.created_at).limit(1))
    if integ:
        # Pub/Sub wants the ack within 10 s: do a short bounded sync and let the
        # cron tick finish anything left (an unfinished run is resumed there).
        user = db.get(User, integ.user_id)
        end = time.monotonic() + PUSH_BUDGET_SECONDS
        try:
            with budget.deadline(end):
                sync_user(db, user, deadline=end)
        except Exception:   # never fail the ack; the next tick retries
            db.rollback()
            log.exception("push-triggered sync failed")
    return Response(status_code=204)


# ----------------------------------------------------------------- inbound email

@router.post("/api/inbound/email/{ingest_token}")
async def inbound_email(ingest_token: str, request: Request, db: Session = Depends(get_db)):
    if len(ingest_token) < 16:
        raise HTTPException(404, "Unknown address")
    user = db.scalar(select(User).where(User.ingest_token == ingest_token))
    if not user:
        raise HTTPException(404, "Unknown address")
    raw = await request.body()
    if len(raw) > 1_500_000:
        raise HTTPException(413, "Email too large")
    if request.headers.get("content-type", "").startswith("application/json"):
        try:
            payload = json.loads(raw)
        except ValueError as exc:
            raise HTTPException(400, "Invalid JSON") from exc
    else:
        form = await request.form()
        payload = {k: v for k, v in form.items() if isinstance(v, str)}
    if not isinstance(payload, dict):
        raise HTTPException(400, "Expected a JSON object")
    msg = inbound.to_message(payload)
    if not msg.sender or not msg.body:
        raise HTTPException(422, "An email needs a sender and a body")
    result = ingest_email(db, user.id, msg, provider="inbound")
    return {k: v for k, v in result.items() if k in ("status", "kind", "transaction_id", "order_id", "needs_review")}


# ----------------------------------------------------------------- Twilio WhatsApp

def _signed_urls(request: Request) -> list[str]:
    s = get_settings()
    path = request.url.path + (f"?{request.url.query}" if request.url.query else "")
    urls = [s.twilio_webhook_url] if s.twilio_webhook_url else []
    urls.append(s.backend_public_url.rstrip("/") + path)
    proto = request.headers.get("x-forwarded-proto", request.url.scheme)
    host = request.headers.get("x-forwarded-host", request.headers.get("host", request.url.netloc))
    urls.append(f"{proto}://{host}{path}")
    return list(dict.fromkeys(urls))


# Twilio times out a webhook after 15 s and Meta retries slow ones: replies are
# built within this budget. An LLM fallback that can't finish in time fails
# fast, and the message gets the deterministic reply instead.
WEBHOOK_BUDGET_SECONDS = 10.0
PUSH_BUDGET_SECONDS = 6.0


@router.post("/webhooks/twilio/whatsapp")
async def twilio_whatsapp(request: Request, db: Session = Depends(get_db)):
    form = await request.form()
    params = {k: v for k, v in form.items() if isinstance(v, str)}
    if get_settings().twilio_validate_signature:
        signature = request.headers.get("x-twilio-signature")
        if not any(twilio.valid_signature(u, params, signature) for u in _signed_urls(request)):
            raise HTTPException(403, "Invalid Twilio signature")
    number = normalise_phone(params.get("From", ""))
    body = (params.get("Body") or "").strip()
    user = db.scalar(select(User).where(User.whatsapp_number == number)) if number else None
    if not user and number:    # unverified numbers can only complete linking, never write to a ledger
        reply = linking.try_link(db, number, body)
        db.commit()
        return Response(twilio.twiml(reply), media_type="application/xml")
    if not user or not body or conversation.already_handled(db, user.id, params.get("MessageSid")):
        db.commit()
        return Response(twilio.twiml(None), media_type="application/xml")
    now = now_local().replace(microsecond=0)
    conversation.note_inbound(db, user.id, now, body)
    with budget.within(WEBHOOK_BUDGET_SECONDS):
        reply = conversation.respond(db, user.id, body, now=now)
    conversation.log_event(db, user.id, {"out": reply, "ok": True, "via": "twiml"})
    db.commit()
    return Response(twilio.twiml(reply), media_type="application/xml")


# ----------------------------------------------------------------- Meta WhatsApp Cloud API (optional)

@router.get("/webhooks/whatsapp", response_class=PlainTextResponse)
def whatsapp_verify(request: Request):
    p = request.query_params
    token = get_settings().whatsapp_verify_token
    if token and p.get("hub.mode") == "subscribe" and secrets.compare_digest(
            p.get("hub.verify_token", "").encode(), token.encode()):
        return p.get("hub.challenge", "")
    raise HTTPException(403)


@router.post("/webhooks/whatsapp")
async def whatsapp_incoming(request: Request, db: Session = Depends(get_db)):
    raw = await request.body()
    secret = get_settings().whatsapp_app_secret
    signature = request.headers.get("x-hub-signature-256", "")
    expected = "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest() if secret else None
    if not expected or not hmac.compare_digest(signature, expected):
        raise HTTPException(403, "Invalid signature")
    try:
        payload = json.loads(raw)
    except ValueError as exc:
        raise HTTPException(400, "Invalid JSON") from exc
    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            for msg in change.get("value", {}).get("messages", []):
                if msg.get("type") != "text":
                    continue
                number = normalise_phone("+" + msg.get("from", ""))
                text = msg.get("text", {}).get("body", "")
                user = db.scalar(select(User).where(User.whatsapp_number == number)) if number else None
                if not user:   # only a verified number writes to a ledger; others may only link
                    reply = linking.try_link(db, number, text) if number else None
                    db.commit()
                    if reply:
                        whatsapp.send_text(reply, number)
                    continue
                if conversation.already_handled(db, user.id, msg.get("id")):
                    continue
                conversation.note_inbound(db, user.id, now_local().replace(microsecond=0), text)
                with budget.within(WEBHOOK_BUDGET_SECONDS):
                    reply = conversation.respond(db, user.id, text)
                db.commit()
                with budget.within(4):
                    whatsapp.send_text(reply, user.whatsapp_number)
    return {"ok": True}
