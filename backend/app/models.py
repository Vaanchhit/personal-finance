"""ORM models. Keep in step with supabase/migrations (0001_init.sql onwards).

Every user-owned table carries user_id; queries always filter on it."""
import uuid
from datetime import date, datetime

from sqlalchemy import (JSON, Boolean, Date, Float, ForeignKey, Integer, String, Text,
                        UniqueConstraint, Uuid)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base, LocalDateTime
from .clock import now_local


def _id() -> uuid.UUID:
    return uuid.uuid4()


def _now() -> datetime:
    return now_local().replace(microsecond=0)


UUIDPK = lambda: mapped_column(Uuid, primary_key=True, default=_id)  # noqa: E731
Money = Float  # numeric(14,2) in Postgres; rounded to 2dp at the edges


class User(Base):
    __tablename__ = "users"
    id: Mapped[uuid.UUID] = UUIDPK()
    auth_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, unique=True)   # Supabase auth.users.id
    email: Mapped[str | None] = mapped_column(String, unique=True)
    display_name: Mapped[str | None] = mapped_column(String)
    whatsapp_number: Mapped[str | None] = mapped_column(String, unique=True)  # E.164; set only once verified
    whatsapp_pending_number: Mapped[str | None] = mapped_column(String)       # awaiting the LINK code
    whatsapp_link_code_hash: Mapped[str | None] = mapped_column(String)
    whatsapp_link_expires_at: Mapped[datetime | None] = mapped_column(LocalDateTime)
    ingest_token: Mapped[str | None] = mapped_column(String, unique=True)     # secret inbound-email address
    currency: Mapped[str] = mapped_column(String, default="INR")
    timezone: Mapped[str] = mapped_column(String, default="Asia/Kolkata")
    preferences: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(LocalDateTime, default=_now)


class Account(Base):
    __tablename__ = "accounts"
    id: Mapped[uuid.UUID] = UUIDPK()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    name: Mapped[str] = mapped_column(String)
    institution: Mapped[str] = mapped_column(String)
    account_type: Mapped[str] = mapped_column(String)
    mask: Mapped[str | None] = mapped_column(String)
    identifiers: Mapped[list] = mapped_column(JSON, default=list)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(LocalDateTime, default=_now)


class EmailEvent(Base):
    __tablename__ = "email_events"
    __table_args__ = (UniqueConstraint("user_id", "provider", "message_id"),)
    id: Mapped[uuid.UUID] = UUIDPK()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    provider: Mapped[str] = mapped_column(String, default="gmail")
    message_id: Mapped[str] = mapped_column(String)
    sender: Mapped[str | None] = mapped_column(String)
    subject: Mapped[str | None] = mapped_column(String)
    received_at: Mapped[datetime | None] = mapped_column(LocalDateTime)
    message_kind: Mapped[str | None] = mapped_column(String)
    parser: Mapped[str | None] = mapped_column(String)
    status: Mapped[str] = mapped_column(String, default="received")
    error: Mapped[str | None] = mapped_column(Text)
    body_sha256: Mapped[str | None] = mapped_column(String)
    attempts: Mapped[int] = mapped_column(Integer, default=1)   # failed mail is retried a few times
    created_at: Mapped[datetime] = mapped_column(LocalDateTime, default=_now)


class Merchant(Base):
    __tablename__ = "merchants"
    id: Mapped[uuid.UUID] = UUIDPK()
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    name: Mapped[str] = mapped_column(String)
    category: Mapped[str] = mapped_column(String)
    subcategory: Mapped[str | None] = mapped_column(String)
    patterns: Mapped[list] = mapped_column(JSON, default=list)
    default_transaction_type: Mapped[str] = mapped_column(String, default="purchase")
    default_accounting_treatment: Mapped[str] = mapped_column(String, default="expense")
    is_subscription_merchant: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(LocalDateTime, default=_now)


class Person(Base):
    __tablename__ = "people"
    id: Mapped[uuid.UUID] = UUIDPK()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    name: Mapped[str] = mapped_column(String)
    notes: Mapped[str | None] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String, default="manual")   # manual | contacts | review
    created_at: Mapped[datetime] = mapped_column(LocalDateTime, default=_now)
    identifiers: Mapped[list["PersonIdentifier"]] = relationship(
        back_populates="person", cascade="all, delete-orphan", lazy="selectin")


class PersonIdentifier(Base):
    __tablename__ = "person_identifiers"
    __table_args__ = (UniqueConstraint("user_id", "kind", "value"),)
    id: Mapped[uuid.UUID] = UUIDPK()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    person_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("people.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String)     # upi | account | alias | phone | email | name
    value: Mapped[str] = mapped_column(String)    # lower-cased; phones in E.164
    created_at: Mapped[datetime] = mapped_column(LocalDateTime, default=_now)
    person: Mapped[Person] = relationship(back_populates="identifiers")


class Transaction(Base):
    __tablename__ = "transactions"
    __table_args__ = (UniqueConstraint("user_id", "fingerprint"),)
    id: Mapped[uuid.UUID] = UUIDPK()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    account_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("accounts.id"))
    source_type: Mapped[str] = mapped_column(String)
    source_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("email_events.id"))
    bank_reference: Mapped[str | None] = mapped_column(String, index=True)
    fingerprint: Mapped[str] = mapped_column(String)
    transaction_date: Mapped[datetime] = mapped_column(LocalDateTime, index=True)
    amount: Mapped[float] = mapped_column(Money)
    currency: Mapped[str] = mapped_column(String, default="INR")
    direction: Mapped[str] = mapped_column(String)
    raw_description: Mapped[str] = mapped_column(Text)
    counterparty_type: Mapped[str] = mapped_column(String, default="unknown")
    counterparty_identifier: Mapped[str | None] = mapped_column(String, index=True)
    counterparty_name: Mapped[str | None] = mapped_column(String)
    merchant_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("merchants.id"))
    person_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("people.id"))
    category: Mapped[str | None] = mapped_column(String)
    subcategory: Mapped[str | None] = mapped_column(String)
    transaction_type: Mapped[str] = mapped_column(String, default="unknown")
    accounting_treatment: Mapped[str] = mapped_column(String, default="unclassified")
    payment_method: Mapped[str | None] = mapped_column(String)
    confidence: Mapped[float] = mapped_column(Float, default=0.0)
    classification_source: Mapped[str | None] = mapped_column(String)
    classification_reason: Mapped[list] = mapped_column(JSON, default=list)
    needs_review: Mapped[bool] = mapped_column(Boolean, default=False)
    review_prompt: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String, default="success")
    related_transaction_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("transactions.id"))
    fixed_or_variable: Mapped[str | None] = mapped_column(String)
    notes: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(LocalDateTime, default=_now)
    updated_at: Mapped[datetime] = mapped_column(LocalDateTime, default=_now, onupdate=_now)

    merchant: Mapped[Merchant | None] = relationship(lazy="joined")
    person: Mapped[Person | None] = relationship(lazy="joined")
    account: Mapped[Account | None] = relationship(lazy="joined")


class ClassificationRule(Base):
    __tablename__ = "classification_rules"
    id: Mapped[uuid.UUID] = UUIDPK()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    match_field: Mapped[str] = mapped_column(String)
    match_value: Mapped[str] = mapped_column(String)
    set_category: Mapped[str | None] = mapped_column(String)
    set_subcategory: Mapped[str | None] = mapped_column(String)
    set_transaction_type: Mapped[str | None] = mapped_column(String)
    set_accounting_treatment: Mapped[str | None] = mapped_column(String)
    set_person_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("people.id", ondelete="CASCADE"))
    set_merchant_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("merchants.id", ondelete="CASCADE"))
    created_from_transaction_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("transactions.id", ondelete="SET NULL"))
    times_applied: Mapped[int] = mapped_column(Integer, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(LocalDateTime, default=_now)


class Receipt(Base):
    __tablename__ = "receipts"
    id: Mapped[uuid.UUID] = UUIDPK()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    source_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("email_events.id"))
    provider: Mapped[str] = mapped_column(String)
    receipt_time: Mapped[datetime] = mapped_column(LocalDateTime)
    fare: Mapped[float] = mapped_column(Money)
    details: Mapped[dict] = mapped_column(JSON, default=dict)
    match_status: Mapped[str] = mapped_column(String, default="unmatched")
    created_at: Mapped[datetime] = mapped_column(LocalDateTime, default=_now)


class TransactionMatch(Base):
    __tablename__ = "transaction_matches"
    id: Mapped[uuid.UUID] = UUIDPK()
    transaction_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("transactions.id", ondelete="CASCADE"))
    receipt_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("receipts.id", ondelete="CASCADE"), unique=True)
    amount_difference: Mapped[float] = mapped_column(Money)
    minutes_apart: Mapped[float] = mapped_column(Float)
    confidence: Mapped[float] = mapped_column(Float)
    status: Mapped[str] = mapped_column(String, default="confirmed")
    created_at: Mapped[datetime] = mapped_column(LocalDateTime, default=_now)
    receipt: Mapped[Receipt] = relationship(lazy="joined")


class Reimbursement(Base):
    __tablename__ = "reimbursements"
    id: Mapped[uuid.UUID] = UUIDPK()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    expense_transaction_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("transactions.id", ondelete="CASCADE"))
    reimbursement_transaction_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("transactions.id", ondelete="SET NULL"))
    person_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("people.id"))
    amount_expected: Mapped[float] = mapped_column(Money)
    amount_received: Mapped[float] = mapped_column(Money, default=0.0)
    status: Mapped[str] = mapped_column(String, default="outstanding")
    created_at: Mapped[datetime] = mapped_column(LocalDateTime, default=_now)
    expense: Mapped["Transaction"] = relationship(foreign_keys=[expense_transaction_id], lazy="selectin")


class Mandate(Base):
    __tablename__ = "mandates"
    id: Mapped[uuid.UUID] = UUIDPK()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    source_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("email_events.id"))
    payee: Mapped[str] = mapped_column(String)
    umrn: Mapped[str | None] = mapped_column(String)
    max_amount: Mapped[float | None] = mapped_column(Money)
    frequency: Mapped[str | None] = mapped_column(String)
    start_date: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String, default="active")
    merchant_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("merchants.id"))
    created_at: Mapped[datetime] = mapped_column(LocalDateTime, default=_now)


class Subscription(Base):
    __tablename__ = "subscriptions"
    id: Mapped[uuid.UUID] = UUIDPK()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    name: Mapped[str] = mapped_column(String)
    merchant_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("merchants.id"))
    mandate_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("mandates.id"))
    cadence: Mapped[str] = mapped_column(String)
    amount: Mapped[float] = mapped_column(Money)
    previous_amount: Mapped[float | None] = mapped_column(Money)
    last_charged_at: Mapped[datetime | None] = mapped_column(LocalDateTime)
    next_expected_at: Mapped[datetime | None] = mapped_column(LocalDateTime)
    status: Mapped[str] = mapped_column(String, default="active")
    detection_source: Mapped[str] = mapped_column(String)
    confidence: Mapped[float] = mapped_column(Float, default=0.0)
    evidence_transaction_ids: Mapped[list] = mapped_column(JSON, default=list)
    failed_attempts: Mapped[int] = mapped_column(Integer, default=0)
    user_marked_unused: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(LocalDateTime, default=_now)
    updated_at: Mapped[datetime] = mapped_column(LocalDateTime, default=_now, onupdate=_now)
    merchant: Mapped[Merchant | None] = relationship(lazy="joined")


class CashEntry(Base):
    __tablename__ = "cash_entries"
    id: Mapped[uuid.UUID] = UUIDPK()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    transaction_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("transactions.id", ondelete="CASCADE"))
    description: Mapped[str] = mapped_column(String)
    amount: Mapped[float] = mapped_column(Money)
    category: Mapped[str | None] = mapped_column(String)
    spent_on: Mapped[date] = mapped_column(Date)
    channel: Mapped[str] = mapped_column(String)
    raw_message: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(LocalDateTime, default=_now)


class ReminderHistory(Base):
    __tablename__ = "reminder_history"
    id: Mapped[uuid.UUID] = UUIDPK()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    sent_at: Mapped[datetime] = mapped_column(LocalDateTime)
    responded_at: Mapped[datetime | None] = mapped_column(LocalDateTime)
    status: Mapped[str] = mapped_column(String, default="sent")
    interval_days_used: Mapped[float] = mapped_column(Float)
    entries_recorded: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(LocalDateTime, default=_now)


class Insight(Base):
    __tablename__ = "insights"
    id: Mapped[uuid.UUID] = UUIDPK()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    kind: Mapped[str] = mapped_column(String)
    message: Mapped[str] = mapped_column(Text)
    severity: Mapped[str] = mapped_column(String, default="info")
    evidence: Mapped[dict] = mapped_column(JSON, default=dict)
    period: Mapped[str | None] = mapped_column(String)
    generated_at: Mapped[datetime] = mapped_column(LocalDateTime, default=_now)
    dismissed: Mapped[bool] = mapped_column(Boolean, default=False)


class SyncState(Base):
    """Small key/value store for sync bookkeeping (Gmail cadence, Twilio cursor)."""
    __tablename__ = "sync_state"
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), primary_key=True)
    key: Mapped[str] = mapped_column(String, primary_key=True)
    value: Mapped[dict] = mapped_column(JSON, default=dict)
    updated_at: Mapped[datetime] = mapped_column(LocalDateTime, default=_now, onupdate=_now)


# --------------------------------------------------------------------------- access & integrations

class ApiToken(Base):
    """Personal access tokens (pat_…) for scripts and external clients.
    Only a SHA-256 hash is stored; the token is shown once at creation."""
    __tablename__ = "api_tokens"
    id: Mapped[uuid.UUID] = UUIDPK()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String)
    token_prefix: Mapped[str] = mapped_column(String)
    token_hash: Mapped[str] = mapped_column(String, unique=True)
    last_used_at: Mapped[datetime | None] = mapped_column(LocalDateTime)
    revoked_at: Mapped[datetime | None] = mapped_column(LocalDateTime)
    created_at: Mapped[datetime] = mapped_column(LocalDateTime, default=_now)


class Integration(Base):
    """A connected external account (Gmail today). Secrets are Fernet-encrypted."""
    __tablename__ = "integrations"
    __table_args__ = (UniqueConstraint("user_id", "provider"),)
    id: Mapped[uuid.UUID] = UUIDPK()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    provider: Mapped[str] = mapped_column(String)                 # google
    account_email: Mapped[str | None] = mapped_column(String, index=True)
    encrypted_refresh_token: Mapped[str | None] = mapped_column(Text)
    scopes: Mapped[str | None] = mapped_column(String)
    history_id: Mapped[str | None] = mapped_column(String)       # Gmail incremental-sync cursor
    status: Mapped[str] = mapped_column(String, default="connected")   # connected | error | revoked
    last_error: Mapped[str | None] = mapped_column(Text)
    last_sync_at: Mapped[datetime | None] = mapped_column(LocalDateTime)
    watch_expires_at: Mapped[datetime | None] = mapped_column(LocalDateTime)
    created_at: Mapped[datetime] = mapped_column(LocalDateTime, default=_now)
    updated_at: Mapped[datetime] = mapped_column(LocalDateTime, default=_now, onupdate=_now)


# --------------------------------------------------------------------------- LLM fallback bookkeeping

class LlmCall(Base):
    """One row per provider call: the audit trail and the daily cap's counter."""
    __tablename__ = "llm_calls"
    id: Mapped[uuid.UUID] = UUIDPK()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    provider: Mapped[str] = mapped_column(String)
    model: Mapped[str | None] = mapped_column(String)
    purpose: Mapped[str] = mapped_column(String)                  # bank_alert | order | whatsapp | assistant
    status: Mapped[str] = mapped_column(String)                   # ok | invalid | error
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    cache_key: Mapped[str | None] = mapped_column(String)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(LocalDateTime, default=_now, index=True)


class LlmCache(Base):
    """Result per (purpose, template key) so a format is sent to the LLM at most once."""
    __tablename__ = "llm_cache"
    __table_args__ = (UniqueConstraint("user_id", "purpose", "cache_key"),)
    id: Mapped[uuid.UUID] = UUIDPK()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    purpose: Mapped[str] = mapped_column(String)
    cache_key: Mapped[str] = mapped_column(String)
    status: Mapped[str] = mapped_column(String)                   # ok | invalid | negative
    result: Mapped[dict | None] = mapped_column(JSON)
    hits: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(LocalDateTime, default=_now)


class LearnedTemplate(Base):
    """A regex learned from a successful LLM extraction, so the next alert in
    the same format is parsed deterministically."""
    __tablename__ = "learned_templates"
    id: Mapped[uuid.UUID] = UUIDPK()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    purpose: Mapped[str] = mapped_column(String, default="bank_alert")
    sender: Mapped[str] = mapped_column(String)
    pattern: Mapped[str] = mapped_column(Text)
    constants: Mapped[dict] = mapped_column(JSON, default=dict)   # direction, payment_method, institution …
    hits: Mapped[int] = mapped_column(Integer, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(LocalDateTime, default=_now)
    last_used_at: Mapped[datetime | None] = mapped_column(LocalDateTime)


# --------------------------------------------------------------------------- purchase journal

class Order(Base):
    __tablename__ = "orders"
    __table_args__ = (UniqueConstraint("user_id", "merchant", "order_ref"),)
    id: Mapped[uuid.UUID] = UUIDPK()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    merchant: Mapped[str] = mapped_column(String)                 # display name: Nykaa, Swiggy Instamart …
    order_ref: Mapped[str] = mapped_column(String)                # merchant order id (or a content hash)
    order_time: Mapped[datetime] = mapped_column(LocalDateTime, index=True)
    total: Mapped[float | None] = mapped_column(Money)
    currency: Mapped[str] = mapped_column(String, default="INR")
    status: Mapped[str] = mapped_column(String, default="placed")  # placed | delivered | cancelled
    source_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("email_events.id", ondelete="SET NULL"))
    parser: Mapped[str | None] = mapped_column(String)
    confidence: Mapped[float] = mapped_column(Float, default=0.0)
    details: Mapped[dict] = mapped_column(JSON, default=dict)      # fees, discounts, payment hints
    transaction_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("transactions.id", ondelete="SET NULL"), unique=True)
    match_status: Mapped[str] = mapped_column(String, default="unmatched")  # unmatched|matched|proposed|ambiguous|expired
    match_confidence: Mapped[float | None] = mapped_column(Float)
    match_reason: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(LocalDateTime, default=_now)
    items: Mapped[list["OrderItem"]] = relationship(
        back_populates="order", cascade="all, delete-orphan", lazy="selectin", order_by="OrderItem.position")


class OrderItem(Base):
    __tablename__ = "order_items"
    id: Mapped[uuid.UUID] = UUIDPK()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    order_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"), index=True)
    position: Mapped[int] = mapped_column(Integer, default=0)
    name: Mapped[str] = mapped_column(String)
    normalized_name: Mapped[str] = mapped_column(String, index=True)   # for repeat-purchase grouping
    quantity: Mapped[float] = mapped_column(Float, default=1)
    unit_price: Mapped[float | None] = mapped_column(Money)
    total_price: Mapped[float | None] = mapped_column(Money)
    brand: Mapped[str | None] = mapped_column(String)
    category: Mapped[str | None] = mapped_column(String)
    subcategory: Mapped[str | None] = mapped_column(String)
    created_at: Mapped[datetime] = mapped_column(LocalDateTime, default=_now)
    order: Mapped[Order] = relationship(back_populates="items")
