from ..models import Mandate, Person, Subscription, Transaction
from ..subscriptions.detector import monthly_equivalent


def iso(d):
    return d.isoformat() if d else None


def txn(t: Transaction, detail: bool = False) -> dict:
    out = {
        "id": str(t.id), "date": iso(t.transaction_date), "amount": t.amount, "direction": t.direction,
        "counterparty": (t.merchant.name if t.merchant else t.person.name if t.person else
                         ((t.counterparty_name or t.counterparty_identifier or "").strip(" .,-") or t.raw_description[:40])),
        "counterparty_type": t.counterparty_type, "category": t.category, "subcategory": t.subcategory,
        "transaction_type": t.transaction_type, "accounting_treatment": t.accounting_treatment,
        "payment_method": t.payment_method, "classification_source": t.classification_source,
        "confidence": round(t.confidence or 0, 2), "needs_review": t.needs_review, "review_prompt": t.review_prompt,
        "status": t.status, "account": t.account.name if t.account else None, "source_type": t.source_type,
        "person_id": str(t.person_id) if t.person_id else None,
    }
    if detail:
        out.update({
            "raw_description": t.raw_description, "counterparty_identifier": t.counterparty_identifier,
            "counterparty_name": t.counterparty_name, "bank_reference": t.bank_reference,
            "classification_reason": t.classification_reason, "source_id": str(t.source_id) if t.source_id else None,
            "related_transaction_id": str(t.related_transaction_id) if t.related_transaction_id else None,
            "merchant_id": str(t.merchant_id) if t.merchant_id else None, "notes": t.notes,
            "fixed_or_variable": t.fixed_or_variable,
        })
    return out


def person(p: Person) -> dict:
    return {"id": str(p.id), "name": p.name, "notes": p.notes, "source": p.source,
            "identifiers": [{"id": str(i.id), "kind": i.kind, "value": i.value} for i in p.identifiers]}


def subscription(s: Subscription) -> dict:
    return {"id": str(s.id), "name": s.name, "cadence": s.cadence, "amount": s.amount,
            "monthly_equivalent": monthly_equivalent(s), "annual_equivalent": round(monthly_equivalent(s) * 12, 2),
            "previous_amount": s.previous_amount, "last_charged_at": iso(s.last_charged_at),
            "next_expected_at": iso(s.next_expected_at), "status": s.status, "detection_source": s.detection_source,
            "confidence": s.confidence, "failed_attempts": s.failed_attempts, "user_marked_unused": s.user_marked_unused,
            "category": s.merchant.subcategory if s.merchant else None,
            "mandate_id": str(s.mandate_id) if s.mandate_id else None,
            "evidence_transaction_ids": s.evidence_transaction_ids}


def mandate(m: Mandate) -> dict:
    return {"id": str(m.id), "payee": m.payee, "umrn": m.umrn, "max_amount": m.max_amount, "frequency": m.frequency,
            "start_date": iso(m.start_date), "status": m.status,
            "merchant_id": str(m.merchant_id) if m.merchant_id else None}
