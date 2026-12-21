"""WhatsApp Business Cloud API (Meta) transport — an optional alternative to
Twilio. Not configured → nothing is sent."""
import httpx

from .. import budget
from ..config import get_settings


def configured() -> bool:
    s = get_settings()
    return bool(s.whatsapp_token and s.whatsapp_phone_number_id)


def send_text(text: str, to: str) -> bool:
    s = get_settings()
    if not configured() or not to:
        return False
    try:
        budget.check("a WhatsApp send")
        resp = httpx.post(
            f"https://graph.facebook.com/v21.0/{s.whatsapp_phone_number_id}/messages",
            headers={"Authorization": f"Bearer {s.whatsapp_token}"},
            json={"messaging_product": "whatsapp", "to": to.lstrip("+"), "type": "text", "text": {"body": text}},
            timeout=budget.timeout(15))
    except (budget.BudgetExceeded, httpx.HTTPError):
        return False
    return resp.status_code < 300
