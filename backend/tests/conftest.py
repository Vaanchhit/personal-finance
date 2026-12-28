import json
import os
import sys

from cryptography.fernet import Fernet

# Tests never use backend/.env values for anything that talks to the outside world.
os.environ.update({
    "DATABASE_URL": "sqlite:///./test_finance.db",
    "AUTH_MODE": "dev", "LLM_PROVIDER": "none", "SUPABASE_JWT_SECRET": "test-jwt-secret-at-least-32-bytes-long!!",
    "SUPABASE_URL": "", "ALLOWED_EMAILS": "", "OPEN_SIGNUP": "true", "CRON_SECRET": "test-cron-secret",
    "TOKEN_ENCRYPTION_KEY": Fernet.generate_key().decode(),
    "GOOGLE_CLIENT_ID": "test-client", "GOOGLE_CLIENT_SECRET": "test-secret", "GOOGLE_REDIRECT_URI": "",
    "GMAIL_PUBSUB_TOPIC": "", "GMAIL_PUSH_TOKEN": "test-push-token",
    "BACKEND_PUBLIC_URL": "https://api.example.test", "FRONTEND_URL": "https://app.example.test",
    "TWILIO_ACCOUNT_SID": "", "TWILIO_AUTH_TOKEN": "", "TWILIO_WHATSAPP_FROM": "", "TWILIO_CHECKIN_CONTENT_SID": "",
    "TWILIO_WEBHOOK_URL": "", "TWILIO_MODE": "webhook", "WHATSAPP_USER_NUMBER": "", "WHATSAPP_TOKEN": "",
    "WHATSAPP_PHONE_NUMBER_ID": "", "GEMINI_API_KEY": "", "ANTHROPIC_API_KEY": "", "INBOUND_EMAIL_DOMAIN": "",
})
os.environ.pop("VERCEL", None)
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import pytest  # noqa: E402

from app.db import Base, SessionLocal, engine  # noqa: E402
from app.llm import providers  # noqa: E402
from app.llm.providers import LLMResponse, Provider  # noqa: E402
from app.models import Account, User  # noqa: E402
from app.seed_merchants import ensure_merchants  # noqa: E402


@pytest.fixture
def db():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    s = SessionLocal()
    ensure_merchants(s)
    s.commit()
    yield s
    s.close()


@pytest.fixture
def user(db):
    u = User(display_name="Test", ingest_token="testingesttoken0001")
    db.add(u)
    db.flush()
    db.add_all([Account(user_id=u.id, name="HDFC", institution="hdfc", account_type="savings", mask="4821",
                        identifiers=["me@okhdfcbank"]),
                Account(user_id=u.id, name="ICICI", institution="icici", account_type="savings", mask="937",
                        identifiers=["me.savings@okicici"])])
    db.commit()
    return u


@pytest.fixture
def client(db):
    from fastapi.testclient import TestClient

    from app.main import app
    return TestClient(app)


class FakeProvider(Provider):
    """Scripted LLM: returns the queued replies in order (the last one repeats)."""
    name, model = "fake", "fake-1"

    def __init__(self, replies):
        self.replies = list(replies)
        self.calls: list[dict] = []

    @property
    def enabled(self) -> bool:
        return True

    def complete_json(self, system, prompt, max_tokens=800):
        self.calls.append({"system": system, "prompt": prompt})
        reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        return LLMResponse(reply if isinstance(reply, str) else json.dumps(reply), 120, 40)


@pytest.fixture
def fake_llm(monkeypatch):
    def install(*replies):
        p = FakeProvider(replies)
        monkeypatch.setattr(providers, "get_provider", lambda: p)
        return p
    return install
