"""External ingestion API, for clients that read mail themselves and push it
here (for example Claude or a script, authenticated with a personal access
token). The backend's own Gmail sync (cron) does not use these endpoints.

  GET  /api/sync/status                 cadence, Gmail and WhatsApp state
  POST /api/sync/gmail/known            which message ids are new
  POST /api/sync/gmail                  a batch of messages to ingest
  POST /api/sync/gmail/external-parsed  a transaction the client extracted itself"""
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..cash import conversation, twilio
from ..cash import service as cash
from ..config import get_settings
from ..db import get_db
from ..ingestion.parsers.base import EmailMessage, ParsedTransaction
from ..ingestion.pipeline import MAX_ATTEMPTS, ingest_email, run_post_ingest_jobs
from ..intelligence import insights as I
from ..models import EmailEvent, Transaction, User
from ..processing.ledger import ingest_parsed
from ..subscriptions.detector import detect
from ..sync import gmail_cadence, state
from .deps import current_user

router = APIRouter(prefix="/api/sync")


@router.get("/status")
def sync_status(db: Session = Depends(get_db), user: User = Depends(current_user)):
    wa = state.get(db, user.id, conversation.KEY)
    out = {"gmail": gmail_cadence.status(db, user.id),
           "whatsapp": {"configured": twilio.configured() and bool(user.whatsapp_number),
                        "last_poll_at": wa.get("last_poll_at"), "last_inbound_at": wa.get("last_inbound_at"),
                        "reminder": cash.due_reminder(db, user.id)}}
    db.commit()
    return out


class KnownIn(BaseModel):
    message_ids: list[str]


@router.post("/gmail/known")
def gmail_known(body: KnownIn, db: Session = Depends(get_db), user: User = Depends(current_user)):
    """Which of these Gmail message ids still need fetching? (skips bodies already
    ingested, and failures that have used up their retries)"""
    seen = set(db.scalars(select(EmailEvent.message_id).where(
        EmailEvent.user_id == user.id, EmailEvent.message_id.in_(body.message_ids),
        or_(EmailEvent.status != "failed", EmailEvent.attempts >= MAX_ATTEMPTS))).all())
    return {"new": [m for m in body.message_ids if m not in seen], "already_ingested": len(seen)}


class MailIn(BaseModel):
    message_id: str
    sender: str
    subject: str = ""
    body: str
    received_at: datetime


class GmailBatch(BaseModel):
    messages: list[MailIn] = Field(default_factory=list)
    final: bool = True    # last batch of this sync: record it for the cadence


def _local(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt
    return dt.astimezone(get_settings().tz).replace(tzinfo=None)


@router.post("/gmail")
def gmail_batch(body: GmailBatch, db: Session = Depends(get_db), user: User = Depends(current_user)):
    results, created = [], 0
    for m in body.messages:
        r = ingest_email(db, user.id, EmailMessage(m.message_id, m.sender.strip().lower(), m.subject, m.body,
                                                   _local(m.received_at)), defer_jobs=True)
        created += 1 if r.get("created") else 0
        results.append(r)
    # the client may extract these itself and post them to /gmail/external-parsed
    needs_parsing = [r["message_id"] for r in results if r.get("status") == "failed"]
    newest = max((_local(m.received_at) for m in body.messages), default=None)
    out = {"results": results, "created": created, "needs_parsing": needs_parsing}
    s = state.get(db, user.id, "gmail_pending")
    s["created"] = s.get("created", 0) + created
    s["seen"] = s.get("seen", 0) + len(body.messages)
    if newest and (not s.get("newest") or newest.isoformat() > s["newest"]):
        s["newest"] = newest.isoformat()
    if created or body.final:
        run_post_ingest_jobs(db, user.id)   # once per batch, not per email
    if body.final:
        detect(db, user.id)
        I.generate(db, user.id)
        out["cadence"] = gmail_cadence.record_sync(
            db, user.id, s.get("created", 0), s.get("seen", 0),
            datetime.fromisoformat(s["newest"]) if s.get("newest") else None)
        s = {}
    state.put(db, user.id, "gmail_pending", s)
    out["review_items"] = sum(1 for r in results if r.get("transaction_id") and r.get("needs_review"))
    db.commit()
    return out


class ExternallyParsed(BaseModel):
    """A transaction an external client extracted from an email our parsers could not read."""
    message_id: str
    sender: str
    subject: str = ""
    received_at: datetime
    is_transaction: bool = True
    institution: str = "unknown"
    amount: float | None = Field(None, gt=0)
    direction: Literal["debit", "credit"] | None = None
    transaction_date: datetime | None = None
    account_mask: str | None = None
    account_type: Literal["savings", "current", "credit_card", "wallet"] | None = None
    reference: str | None = None
    counterparty_name: str | None = None
    counterparty_identifier: str | None = None
    payment_method: str | None = None     # upi | card | netbanking | atm | autopay
    raw_text: str = ""                    # the sentence describing the transaction, verbatim
    status: Literal["success", "failed", "pending"] = "success"
    extracted_by: str = Field("an external client", max_length=40)


@router.post("/gmail/external-parsed")
def gmail_external_parsed(body: ExternallyParsed, db: Session = Depends(get_db), user: User = Depends(current_user)):
    ev = db.scalar(select(EmailEvent).where(EmailEvent.user_id == user.id, EmailEvent.provider == "gmail",
                                            EmailEvent.message_id == body.message_id))
    if ev and ev.status in ("parsed", "duplicate", "ignored"):
        # already handled (by our parsers or an earlier post): never ingest it a second time
        txn = db.scalar(select(Transaction).where(Transaction.user_id == user.id, Transaction.source_id == ev.id)
                        .limit(1))
        return {"status": ev.status, "already_processed": True,
                "transaction_id": str(txn.id) if txn else None, "needs_review": txn.needs_review if txn else None}
    if not ev:
        ev = EmailEvent(user_id=user.id, provider="gmail", message_id=body.message_id, sender=body.sender,
                        subject=body.subject[:200], received_at=_local(body.received_at), message_kind="bank_alert")
        db.add(ev)
        db.flush()
    if not body.is_transaction:
        ev.status, ev.message_kind, ev.parser, ev.error = "ignored", "ignored", "external", None
        db.commit()
        return {"status": "ignored"}
    if body.amount is None or body.direction is None:
        return {"status": "rejected", "error": "amount and direction are required"}
    p = ParsedTransaction(body.institution.lower(), round(body.amount, 2), body.direction,
                          _local(body.transaction_date or body.received_at), body.raw_text.strip()[:1000],
                          body.account_mask, body.reference, body.counterparty_identifier, body.counterparty_name,
                          body.payment_method, status=body.status, account_type=body.account_type,
                          hints=["externally_parsed"] + (["failed"] if body.status == "failed" else []))
    txn, created = ingest_parsed(db, user.id, p, "email", ev.id)
    txn.classification_reason = list(txn.classification_reason) + [
        f"Alert format not recognised by the parsers; fields were extracted by {body.extracted_by[:40]}"]
    ev.status, ev.parser, ev.error = ("parsed" if created else "duplicate"), "external", None
    s = state.get(db, user.id, "gmail_pending")
    s["created"] = s.get("created", 0) + (1 if created else 0)
    state.put(db, user.id, "gmail_pending", s)
    db.commit()
    return {"status": ev.status, "transaction_id": str(txn.id), "needs_review": txn.needs_review}
