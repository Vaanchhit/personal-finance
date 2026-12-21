"""Twilio WhatsApp transport.

Inbound: Twilio POSTs each message to /webhooks/twilio/whatsapp (form-encoded)
signed with X-Twilio-Signature, which is verified here. Polling the Messages
API (TWILIO_MODE=poll) remains as a fallback for setups without a public URL.

Outbound: WhatsApp allows free-form business messages only within 24 hours
of the user's last message; outside that, check-ins use an approved Content
template (TWILIO_CHECKIN_CONTENT_SID)."""
import base64
import hashlib
import hmac
from datetime import datetime, timedelta, timezone
from xml.sax.saxutils import escape

import httpx

from .. import budget
from ..config import get_settings

API = "https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json"


def wa(number: str) -> str:
    return number if number.startswith("whatsapp:") else f"whatsapp:{number}"


def configured() -> bool:
    s = get_settings()
    return bool(s.twilio_account_sid and s.twilio_auth_token and s.twilio_whatsapp_from)


# --------------------------------------------------------------------------- webhook security

def expected_signature(auth_token: str, url: str, params: dict[str, str]) -> str:
    """Twilio's algorithm: HMAC-SHA1 over the full URL followed by every POST
    parameter name and value, sorted by name, then base64."""
    payload = url + "".join(f"{k}{params[k]}" for k in sorted(params))
    digest = hmac.new(auth_token.encode(), payload.encode("utf-8"), hashlib.sha1).digest()
    return base64.b64encode(digest).decode()


def valid_signature(url: str, params: dict[str, str], signature: str | None, auth_token: str | None = None) -> bool:
    token = auth_token if auth_token is not None else get_settings().twilio_auth_token
    if not token or not signature:
        return False
    candidates = {url}
    # Twilio signs the URL exactly as configured; tolerate the default-port variant some proxies add or strip
    if url.startswith("https://") and ":443" in url:
        candidates.add(url.replace(":443", "", 1))
    return any(hmac.compare_digest(expected_signature(token, u, params), signature) for u in candidates)


def twiml(text: str | None) -> str:
    if not text:
        return '<?xml version="1.0" encoding="UTF-8"?><Response></Response>'
    return f'<?xml version="1.0" encoding="UTF-8"?><Response><Message>{escape(text)}</Message></Response>'


# --------------------------------------------------------------------------- REST

def _client() -> httpx.Client:
    s = get_settings()
    return httpx.Client(auth=(s.twilio_account_sid, s.twilio_auth_token), timeout=budget.timeout(15))


def send(to: str, text: str | None = None, content_sid: str | None = None) -> dict:
    s = get_settings()
    if not configured():
        return {"ok": False, "error": "Twilio is not configured"}
    data = {"From": wa(s.twilio_whatsapp_from), "To": wa(to)}
    if content_sid:
        data["ContentSid"] = content_sid
    else:
        data["Body"] = text or ""
    try:
        budget.check("a Twilio send")
        with _client() as c:
            r = c.post(API.format(sid=s.twilio_account_sid), data=data)
    except budget.BudgetExceeded as exc:
        return {"ok": False, "error": str(exc)}
    except httpx.HTTPError as exc:
        return {"ok": False, "error": f"request failed: {exc.__class__.__name__}"}
    body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
    if r.status_code >= 300:
        return {"ok": False, "status": r.status_code, "error": body.get("message", r.text[:200]),
                "code": body.get("code")}
    return {"ok": True, "sid": body.get("sid")}


def inbound_since(user_number: str, since: datetime) -> list[dict]:
    """Polling fallback: messages this user sent to our WhatsApp number since
    `since` (Twilio filters by UTC date; filtered precisely here), oldest first."""
    s = get_settings()
    params = {"From": wa(user_number), "To": wa(s.twilio_whatsapp_from),
              "DateSent>": (since - timedelta(days=1)).strftime("%Y-%m-%d"), "PageSize": 100}
    budget.check("a Twilio poll")
    with _client() as c:
        r = c.get(API.format(sid=s.twilio_account_sid), params=params)
    r.raise_for_status()
    out = []
    for m in r.json().get("messages", []):
        if m.get("direction") != "inbound":
            continue
        sent = datetime.strptime(m["date_sent"], "%a, %d %b %Y %H:%M:%S %z")
        out.append({"sid": m["sid"], "body": m.get("body") or "", "sent_at": sent})
    since_utc = since.replace(tzinfo=timezone.utc) if since.tzinfo is None else since
    return sorted([m for m in out if m["sent_at"] >= since_utc - timedelta(minutes=1)], key=lambda m: m["sent_at"])
