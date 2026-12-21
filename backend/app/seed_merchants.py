from sqlalchemy import select
from sqlalchemy.orm import Session

from .classification.catalogue import MERCHANTS
from .models import Merchant


def ensure_merchants(db: Session) -> None:
    """Insert or refresh the global merchant master (user_id is null)."""
    existing = {m.name: m for m in db.scalars(select(Merchant).where(Merchant.user_id.is_(None))).all()}
    for name, cat, sub, patterns, ttype, treatment, is_sub in MERCHANTS:
        m = existing.get(name) or Merchant(name=name)
        m.category, m.subcategory, m.patterns = cat, sub, patterns
        m.default_transaction_type, m.default_accounting_treatment = ttype, treatment
        m.is_subscription_merchant = is_sub
        db.add(m)
    db.flush()
