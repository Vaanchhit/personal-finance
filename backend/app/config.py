"""All configuration comes from environment variables (or backend/.env locally).
Every variable is listed, with comments, in backend/.env.example."""
import os
from functools import lru_cache
from zoneinfo import ZoneInfo

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # ---------------------------------------------------------------- core
    database_url: str = "sqlite:///./finance.db"
    timezone: str = "Asia/Kolkata"
    frontend_url: str = "http://localhost:3000"       # where OAuth flows send the browser back to
    backend_public_url: str = "http://localhost:8000"  # public base URL of this API (webhooks, OAuth redirect)
    cors_origins: str = "http://localhost:3000"        # comma separated; the frontend normally proxies /api

    # ---------------------------------------------------------------- auth
    # supabase: verify Supabase JWTs (the default). dev: no sign-in, the first
    # user is the owner; only for a local SQLite database, set it explicitly.
    auth_mode: str = "supabase"
    supabase_url: str = ""                 # https://<ref>.supabase.co (JWKS for asymmetric keys)
    supabase_jwt_secret: str = ""          # legacy HS256 secret (Project settings → API → JWT secret)
    supabase_jwt_audience: str = "authenticated"
    # Expected JWT "iss". Default {SUPABASE_URL}/auth/v1; set it when Supabase Auth is on a custom domain
    # (e.g. https://auth.example.com/auth/v1).
    supabase_jwt_issuer: str = ""
    allowed_emails: str = ""               # comma separated allow-list of who may sign in
    # With no allow-list, only the first person to sign in gets a ledger; true lets anyone create one.
    open_signup: bool = False
    cron_secret: str = ""                  # bearer secret for POST /api/cron/tick

    # ---------------------------------------------------------------- classification & matching
    review_confidence_threshold: float = 0.8
    receipt_amount_tolerance: float = 5.0
    receipt_time_window_minutes: int = 30
    receipt_retry_hours: int = 72
    order_amount_tolerance: float = 5.0          # ₹ difference allowed between an order total and the debit
    order_wallet_tolerance_pct: float = 15.0     # bank may pay less than the total (wallet / coupon), up to this %
    order_retry_hours: int = 72
    contact_match_threshold: float = 0.88        # fuzzy payee-name → contact match

    # ---------------------------------------------------------------- Gmail (web OAuth, per user)
    google_client_id: str = ""
    google_client_secret: str = ""
    google_redirect_uri: str = ""          # default: {frontend_url}/integrations/google
    token_encryption_key: str = ""         # Fernet key; encrypts refresh tokens in the database
    gmail_backfill_days: int = 30
    gmail_max_messages_per_sync: int = 200
    gmail_pubsub_topic: str = ""           # optional push: projects/<project>/topics/<topic>
    gmail_push_token: str = ""             # shared secret in the Pub/Sub push URL (?token=)

    # ---------------------------------------------------------------- inbound email (no Gmail access)
    inbound_email_domain: str = ""         # e.g. in.example.com when a Cloudflare Email Worker forwards here

    # ---------------------------------------------------------------- WhatsApp via Twilio
    twilio_account_sid: str = ""
    twilio_auth_token: str = ""
    twilio_whatsapp_from: str = ""         # whatsapp:+14155238886 (sandbox) or your approved sender
    twilio_checkin_content_sid: str = ""   # approved Content template for check-ins outside the 24h window
    twilio_mode: str = "webhook"           # webhook (recommended) | poll (fallback: cron reads the message log)
    twilio_webhook_url: str = ""           # exact URL configured in Twilio, if it differs from backend_public_url
    twilio_validate_signature: bool = True

    # WhatsApp Business Cloud API (Meta) — optional alternative transport
    whatsapp_token: str = ""
    whatsapp_phone_number_id: str = ""
    whatsapp_verify_token: str = ""
    whatsapp_app_secret: str = ""
    whatsapp_user_number: str = ""         # legacy single-user setting; copied to the owner's profile once

    # ---------------------------------------------------------------- LLM fallback (optional)
    llm_provider: str = "none"             # none | open | gemini | anthropic
    llm_daily_call_limit: int = 50         # per user, per local day
    llm_timeout_seconds: float = 25.0
    # any open model behind an OpenAI-style API: Groq, OpenRouter, Ollama Cloud, or Ollama on your own computer
    open_model_url: str = "https://api.groq.com/openai/v1"
    open_model: str = "openai/gpt-oss-120b"
    open_model_key: str = ""
    gemini_api_key: str = ""
    gemini_model: str = "gemini-flash-latest"
    anthropic_api_key: str = ""
    anthropic_model: str = "claude-haiku-5-5"

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)

    @property
    def allowed_email_set(self) -> set[str]:
        return {e.strip().lower() for e in self.allowed_emails.split(",") if e.strip()}

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def google_redirect(self) -> str:
        return self.google_redirect_uri or f"{self.frontend_url.rstrip('/')}/integrations/google"

    @property
    def is_serverless(self) -> bool:
        return bool(os.environ.get("VERCEL"))

    @property
    def dev_auth_refusal(self) -> str | None:
        """Why AUTH_MODE=dev may not be used here, or None when it may."""
        if self.is_serverless:
            return "AUTH_MODE=dev is not allowed on a deployed backend; set AUTH_MODE=supabase"
        if not self.database_url.startswith("sqlite"):
            return "AUTH_MODE=dev only works with a local SQLite database; set AUTH_MODE=supabase"
        return None


@lru_cache
def get_settings() -> Settings:
    return Settings()
