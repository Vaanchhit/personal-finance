"""Ingestion pipeline: one email in → at most one ledger record out.

Steps: record the source event (idempotent on message id) → classify the
message kind (OTPs and unrelated mail are dropped without parsing) → parse
with the bank / receipt / order parser → hand to processing. Only a body
hash is kept, never the full body.

Bank alerts no parser understands go, in order, to: learned templates (free),
the LLM fallback (if configured, cached, capped), then the generic parser
whose results always land in the review queue.

Failed mail (e.g. the LLM was briefly unavailable) is retried on a later
delivery, up to MAX_ATTEMPTS. The same email arriving twice — from Gmail and
from the inbound webhook — is recognised by its content hash.

Receipt and order matching scans the user's waiting items, so batch callers
(Gmail sync) pass defer_jobs=True and call run_post_ingest_jobs once."""
import hashlib
import logging
import re

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..cash import muse
from ..llm import extract as llm
from ..matching.orders import match_order, run_order_matching
from ..matching.receipts import match_receipt, run_matching
from ..models import EmailEvent, Mandate, Receipt
from ..processing.ledger import ingest_parsed
from ..purchases.service import record_order
from ..subscriptions.detector import link_mandate_merchant
from .parsers import BANK_PARSERS, SKIP_OTP, cash_log, classify, generic, mandates, orders, receipts
from .parsers.base import EmailMessage
from .parsers.orders.base import html_to_text
from .senders import is_bank

log = logging.getLogger(__name__)

MAX_ATTEMPTS = 3

LLM_NOTE = {
    "learned_template": "Alert format learned from an earlier LLM reading; parsed by that template",
    "ok": "Alert format not recognised by the parsers; fields were extracted by the LLM fallback",
    "cached": "Alert format not recognised by the parsers; fields were extracted by the LLM fallback",
}


def _parse_bank_alert(db: Session, user_id, msg: EmailMessage):
    for name, parser in BANK_PARSERS:
        if parser.matches(msg) and (result := parser.parse(msg)):
            return name, result, None
    parsed, how = llm.bank_alert(db, user_id, msg)
    if parsed:
        return ("learned" if how == "learned_template" else "llm"), parsed, LLM_NOTE.get(how)
    result = generic.parse(msg)
    return ("generic", result, None) if result else (None, None, how)


def _ingest_order(db: Session, user_id, msg: EmailMessage, ev: EmailEvent, result: dict) -> None:
    po = orders.parse(msg)
    known_shop = orders.spec_for(msg) is not None
    if known_shop and (po is None or (not po.items and orders.spec_for(msg).expects_items)):
        llm_po, how = llm.order(db, user_id, msg, po)
        po = llm_po or po
        result["llm"] = how
    if not po:
        ev.status, ev.error = "failed", "order format not recognised"
        return
    order, created = record_order(db, user_id, po, ev.id)
    ev.parser, ev.status = po.parser, "parsed" if created else "duplicate"
    result.update(order_id=str(order.id), items=len(order.items), match_status=match_order(db, order))


def _ingest_cash_log(db: Session, user_id, msg: EmailMessage, ev: EmailEvent, result: dict) -> None:
    if msg.sender.strip().lower() != muse.address(db, user_id):
        ev.status, ev.error = "ignored", muse.NOT_YOURS_YET
        return
    try:
        log_ = cash_log.parse(msg)
    except cash_log.BadLog as exc:
        ev.status, ev.error, ev.attempts = "failed", str(exc), MAX_ATTEMPTS    # reading it again would not help
        return
    changed, why = muse.apply(db, user_id, log_, msg.received_at)
    ev.parser, ev.status, ev.error = "cash_log", "parsed" if changed else "duplicate", why
    result["created"] = changed and bool(log_.items)


def run_post_ingest_jobs(db: Session, user_id) -> None:
    """A new debit may complete a waiting receipt or order."""
    run_matching(db, user_id)
    run_order_matching(db, user_id)


def content_hash(body: str) -> str:
    """Hash of the email's text as a reader sees it: HTML reduced to text and
    whitespace collapsed, so Gmail's text/plain part and a forwarded HTML body
    of the same email hash alike."""
    text = html_to_text(body) if re.search(r"<(html|body|div|p|br|table|td)\b", body or "", re.I) else (body or "")
    return hashlib.sha256(re.sub(r"\s+", " ", text).strip().lower().encode()).hexdigest()


def _event(db: Session, user_id, provider: str, message_id: str) -> EmailEvent | None:
    return db.scalar(select(EmailEvent).where(
        EmailEvent.user_id == user_id, EmailEvent.provider == provider, EmailEvent.message_id == message_id))


def _record_failure(db: Session, user_id, provider: str, msg: EmailMessage, kind: str, body_sha: str,
                    attempts: int, error: str) -> None:
    """After a rollback: mark the email failed, reusing its row if one exists
    (a retry), so a repeated failure never collides with the unique key."""
    try:
        ev = _event(db, user_id, provider, msg.message_id)
        if not ev:
            ev = EmailEvent(user_id=user_id, provider=provider, message_id=msg.message_id, sender=msg.sender,
                            received_at=msg.received_at)
            db.add(ev)
        ev.message_kind, ev.status, ev.error = kind, "failed", error[:500]
        ev.body_sha256, ev.attempts, ev.parser = body_sha, attempts, None
        db.commit()
    except Exception:   # recording the failure must never break the caller
        db.rollback()
        log.exception("could not record failed email %s", msg.message_id)


def ingest_email(db: Session, user_id, msg: EmailMessage, provider: str = "gmail", defer_jobs: bool = False) -> dict:
    attempts = 1
    ev = _event(db, user_id, provider, msg.message_id)
    if ev:
        if ev.status != "failed" or (ev.attempts or 1) >= MAX_ATTEMPTS:
            return {"message_id": msg.message_id, "status": "duplicate", "event_id": str(ev.id)}
        attempts = (ev.attempts or 1) + 1     # retry a failed email, in its existing row

    body_sha = content_hash(msg.body)
    twin = db.scalar(select(EmailEvent).where(
        EmailEvent.user_id == user_id, EmailEvent.body_sha256 == body_sha, EmailEvent.sender == msg.sender,
        EmailEvent.status.in_(("parsed", "duplicate"))).limit(1))
    kind, skipped = classify(msg)
    if not ev:
        ev = EmailEvent(user_id=user_id, provider=provider, message_id=msg.message_id)
        db.add(ev)
    ev.sender, ev.received_at, ev.message_kind = msg.sender, msg.received_at, kind
    # skipped mail: keep the subject only for banks, so you can see what was left out; never of a one-time code
    keep_subject = kind != "ignored" or (is_bank(msg.sender) and skipped != SKIP_OTP)
    ev.subject = msg.subject[:200] if keep_subject else None
    ev.body_sha256, ev.attempts, ev.status, ev.error, ev.parser = body_sha, attempts, "received", None, None
    if twin and kind != "cash_log":   # the same email already arrived through another route (Gmail and forwarding)
        ev.status, ev.parser = "duplicate", twin.parser
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
        return {"message_id": msg.message_id, "kind": kind, "status": "duplicate", "event_id": str(twin.id)}
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        return {"message_id": msg.message_id, "status": "duplicate"}

    result: dict = {"message_id": msg.message_id, "kind": kind}
    try:
        if kind == "ignored":
            ev.status, ev.error = "ignored", skipped
        elif msg.doubt:         # reads like a payment, but the sender is not proven: show it, don't book it
            ev.status, ev.error, ev.attempts = "failed", msg.doubt, MAX_ATTEMPTS
        elif kind == "cash_log":
            _ingest_cash_log(db, user_id, msg, ev, result)
        elif kind == "receipt":
            r = receipts.parse(msg)
            if not r:
                ev.status, ev.error = "failed", "receipt format not recognised"
            elif db.scalar(select(Receipt.id).where(Receipt.user_id == user_id, Receipt.provider == r.provider,
                                                   Receipt.fare == r.fare, Receipt.receipt_time == r.receipt_time)):
                ev.parser, ev.status = f"receipt:{r.provider}", "duplicate"
            else:
                rec = Receipt(user_id=user_id, source_id=ev.id, provider=r.provider, fare=r.fare,
                              receipt_time=r.receipt_time, details=r.details)
                db.add(rec)
                db.flush()
                ev.parser, ev.status = f"receipt:{r.provider}", "parsed"
                result["match_status"] = match_receipt(db, rec)
        elif kind == "order":
            _ingest_order(db, user_id, msg, ev, result)
        elif kind == "mandate":
            m = mandates.parse(msg)
            same = db.scalar(select(Mandate).where(Mandate.user_id == user_id, Mandate.umrn == m.umrn)) \
                if m.umrn else None
            if same:   # a status update (or a second copy) of a mandate we already know
                same.status = m.status or same.status
                ev.parser, ev.status = "mandate", "duplicate"
                result["status"] = ev.status
                db.commit()
                return result
            md = Mandate(user_id=user_id, source_id=ev.id, payee=m.payee, umrn=m.umrn, max_amount=m.max_amount,
                         frequency=m.frequency, start_date=m.start_date.date() if m.start_date else None,
                         status=m.status)
            link_mandate_merchant(db, md)
            db.add(md)
            ev.parser, ev.status = "mandate", "parsed"
        else:
            parser_name, parsed, note = _parse_bank_alert(db, user_id, msg)
            if not parsed:
                ev.status = "failed"
                ev.error = "no parser recognised this alert" + (f" (LLM fallback: {note})" if note else "")
            else:
                txn, created = ingest_parsed(db, user_id, parsed, "email", ev.id)
                if created and note:
                    txn.classification_reason = list(txn.classification_reason) + [note]
                ev.parser = parser_name
                ev.status = "parsed" if created else "duplicate"
                result.update(transaction_id=str(txn.id), created=created, needs_review=txn.needs_review)
                if created and txn.direction == "debit" and not defer_jobs:
                    run_post_ingest_jobs(db, user_id)
        result["status"] = ev.status
        db.commit()
    except Exception as exc:  # keep the event so the failure is visible, never lose the ledger
        db.rollback()
        log.warning("ingest of %s failed (attempt %s): %s", msg.message_id, attempts, exc)
        _record_failure(db, user_id, provider, msg, kind, body_sha, attempts, str(exc))
        result["status"] = "failed"
        result["error"] = str(exc)
    return result
