"""Cash logs from the user's Muse assistant → cash entries.

Anyone can own a Muse address, so nothing is saved until the user has said
once which address is theirs. Each email is the whole list for its day: a
later one replaces the earlier one, keeping entries that did not change (and
whatever the user did with them in Ledger)."""
import json
from collections import defaultdict
from datetime import date, datetime, timedelta

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from .. import flat
from ..clock import today_local
from ..ingestion.parsers.cash_log import CATEGORIES, SENDER, CashItem, CashLog
from ..models import CashEntry, EmailEvent, Integration, Reimbursement, SyncState, Transaction, TransactionMatch
from ..processing.ledger import add_manual
from ..sync import state

KEY, DAY = "muse", "cash_log:"
SOURCE = "cash_log"                     # classification_source while an item waits in review
REMOVED = "superseded"                  # transaction status after "No, remove it"
NOT_YOURS_YET = "Waiting for you to confirm this Muse address"
SHOWN_DAYS = 14


def address(db: Session, user_id) -> str | None:
    return state.get(db, user_id, KEY).get("address")


def waiting(db: Session, user_id) -> list[str]:
    """Muse addresses that sent a cash log nobody has confirmed yet."""
    return sorted(set(db.scalars(select(EmailEvent.sender).where(
        EmailEvent.user_id == user_id, EmailEvent.message_kind == "cash_log", EmailEvent.status == "ignored",
        EmailEvent.error == NOT_YOURS_YET))))


def link(db: Session, user_id, sender: str) -> None:
    sender = sender.strip().lower()
    if not SENDER.match(sender):
        raise ValueError("That isn’t a Muse address")
    state.put(db, user_id, KEY, {"address": sender, "reread": True})


def unlink(db: Session, user_id) -> None:
    state.put(db, user_id, KEY, {})


def take_rereads(db: Session, user_id) -> list[str]:
    """Message ids that waited for the address, once, after it was confirmed."""
    s = state.get(db, user_id, KEY)
    if not s.pop("reread", None):
        return []
    state.put(db, user_id, KEY, s)
    return list(db.scalars(select(EmailEvent.message_id).where(
        EmailEvent.user_id == user_id, EmailEvent.provider == "gmail", EmailEvent.message_kind == "cash_log",
        EmailEvent.status == "ignored", EmailEvent.sender == s["address"])))


# ------------------------------------------------------------------ entries

def _key(e: CashEntry) -> CashItem | None:
    """What Muse said, or None for an entry that did not come from Muse."""
    try:
        m = json.loads(e.raw_message or "")["muse"]
        return CashItem(m["amount"], m["category"], m["note"])
    except (ValueError, KeyError, TypeError):
        return None


def _entries(db: Session, user_id, day: date) -> dict[CashItem, list[CashEntry]]:
    out = defaultdict(list)
    for e in db.scalars(select(CashEntry).where(CashEntry.user_id == user_id, CashEntry.spent_on == day)
                        .order_by(CashEntry.created_at)):
        if k := _key(e):
            out[k].append(e)
    return out


def _wait(t: Transaction, item: CashItem, doubt: str) -> None:
    t.category, t.subcategory = CATEGORIES[item.code]
    t.transaction_type, t.accounting_treatment, t.fixed_or_variable = "purchase", "expense", "variable"
    t.classification_source, t.confidence = SOURCE, 0.5
    t.needs_review, t.review_prompt = True, doubt


def _add(db: Session, user_id, log: CashLog, item: CashItem, when: datetime) -> None:
    category, subcategory = CATEGORIES[item.code]
    label = item.note or (subcategory if subcategory != "Uncategorised" else None) or category
    t = add_manual(db, user_id, amount=item.amount, direction="debit", when=when, description=f"Cash: {label}",
                   source_type="whatsapp", payment_method="cash", category=category, subcategory=subcategory)
    t.classification_reason = ["You told Muse on WhatsApp"]
    if log.doubt:
        _wait(t, item, log.doubt)
    else:
        flat.auto(db, t)
    said = {"amount": item.amount, "category": item.code, "note": item.note}
    db.add(CashEntry(user_id=user_id, transaction_id=t.id, description=label, amount=item.amount, category=category,
                     spent_on=log.day, channel="whatsapp", raw_message=json.dumps({"muse": said})))


def _in_use(db: Session, t: Transaction) -> bool:
    """Split with friends, or tied to a ride."""
    return bool(
        db.scalar(select(Reimbursement.id).where(or_(Reimbursement.expense_transaction_id == t.id,
                                                     Reimbursement.reimbursement_transaction_id == t.id)).limit(1))
        or db.scalar(select(TransactionMatch.id).where(TransactionMatch.transaction_id == t.id).limit(1)))


def _settle(t: Transaction) -> None:
    t.status, t.classification_source, t.confidence = "success", "manual", 1.0
    t.needs_review, t.review_prompt = False, None


def _remove(db: Session, e: CashEntry) -> None:
    t = db.get(Transaction, e.transaction_id) if e.transaction_id else None
    if t is not None and _in_use(db, t):        # ask rather than undo that
        t.classification_source, t.needs_review = SOURCE, True
        t.review_prompt = "Your corrected cash list no longer has this. Keep it?"
        return
    if t is not None:
        flat.clear(db, t)
    db.delete(e)
    db.flush()
    if t is not None:
        db.delete(t)


def apply(db: Session, user_id, log: CashLog, received_at: datetime) -> tuple[bool, str | None]:
    """(changed anything, why it was left out)."""
    key = f"{DAY}{log.day.isoformat()}"
    was = state.get(db, user_id, key)
    order = [received_at.isoformat(), log.revision]
    if was and order <= was["order"]:
        return False, "A newer cash list for that day was already read"
    if was and log.status == "no_reply" and was["status"] != "no_reply":
        return False, "You had already answered for that day"
    if was.get("status") == "confirmed" and log.status == "none" and log.revision <= was["order"][1]:
        return False, "It says no cash, but that day already has a confirmed list"

    old = _entries(db, user_id, log.day)
    when = received_at if received_at.date() == log.day else datetime.combine(log.day, datetime.min.time()).replace(hour=21)
    for item in log.items:
        if old[item]:                   # unchanged: keep it, with any change made in Ledger
            t = db.get(Transaction, old[item].pop(0).transaction_id)
            if t is not None and not log.doubt and (t.classification_source == SOURCE or t.status == REMOVED):
                _settle(t)
                flat.auto(db, t)
        else:
            _add(db, user_id, log, item, when)
    for entries in old.values():
        for e in entries:
            _remove(db, e)
    state.put(db, user_id, key, {"status": log.status, "order": order,
                                 "total": round(sum(i.amount for i in log.items), 2)})
    return True, None


def answer(db: Session, t: Transaction, keep: bool) -> None:
    """The tap in review: it is right, or it never happened."""
    if not keep and _in_use(db, t):
        raise ValueError("This is split with someone or linked to a ride. Change that first.")
    _settle(t)
    if keep:
        flat.auto(db, t)
    else:
        flat.clear(db, t)
        t.status = REMOVED      # out of every total, and can be undone


def ask_again(db: Session, t: Transaction) -> bool:
    """Undo an answer given in review. False when this is not a Muse entry."""
    e = db.scalar(select(CashEntry).where(CashEntry.transaction_id == t.id))
    item = _key(e) if e else None
    if not item:
        return False
    flat.clear(db, t)
    t.merchant_id = t.person_id = None
    t.status, t.counterparty_type = "success", "unknown"
    _wait(t, item, "Muse noted this. Is it right?")
    return True


# ------------------------------------------------------------------ what the Cash page shows

def overview(db: Session, user_id) -> dict:
    """The linked address and the last days, including days with no email at all."""
    rows = db.scalars(select(SyncState).where(SyncState.user_id == user_id, SyncState.key.like(f"{DAY}%"))).all()
    logs = {r.key.removeprefix(DAY): r.value for r in rows}
    synced = db.scalar(select(Integration.last_sync_at).where(Integration.user_id == user_id,
                                                              Integration.provider == "google"))
    today, days = today_local(), []
    if logs:
        d = max(date.fromisoformat(min(logs)), today - timedelta(days=SHOWN_DAYS - 1))
        while d <= today:
            v = logs.get(d.isoformat())
            # missing only once Gmail was checked well after that evening
            if v or (synced and synced >= datetime.combine(d, datetime.min.time()) + timedelta(hours=36)):
                days.append({"date": d.isoformat(), "status": v["status"] if v else "missing",
                             "total": v["total"] if v else 0})
            d += timedelta(days=1)
    linked = address(db, user_id)
    return {"address": linked, "waiting": [] if linked else waiting(db, user_id), "days": days[::-1]}
