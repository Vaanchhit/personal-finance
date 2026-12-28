"""Provider-neutral inbound email: for people who will not grant Gmail access.
They auto-forward bank / shop mail to a secret address; an email-to-webhook
service (Cloudflare Email Workers, SendGrid Inbound Parse, Postmark inbound)
POSTs it to /api/inbound/email/{ingest_token}.

Accepted shapes (keys are matched case-insensitively):
  ours / Cloudflare worker   {from, subject, text, html, date, message_id}
  Postmark                   {From, Subject, TextBody, HtmlBody, Date, MessageID}
  SendGrid (multipart form)  from, subject, text, html, headers
Manually forwarded mail ('Fwd: …') is unwrapped to the original sender."""
import hashlib
import re
from datetime import datetime
from email.utils import parseaddr, parsedate_to_datetime

from ..config import get_settings
from .parsers.base import EmailMessage
from ..clock import now_local

MAX_BODY = 200_000
FORWARD_MARKER = re.compile(r"(?<!-)-{2,}\s*Forwarded message\s*-{2,}|Begin forwarded message:|-----Original Message-----",
                            re.I)
FWD_FROM = re.compile(r"^\s*From:\s*(.+)$", re.I | re.M)
FWD_SUBJECT = re.compile(r"^\s*Subject:\s*(.+)$", re.I | re.M)


def _pick(payload: dict, *names: str) -> str:
    lower = {k.lower(): v for k, v in payload.items()}
    for n in names:
        v = lower.get(n.lower())
        if v:
            return v if isinstance(v, str) else str(v)
    return ""


def _when(value: str) -> datetime:
    tz = get_settings().tz
    if value:
        try:
            dt = parsedate_to_datetime(value)
        except (TypeError, ValueError):
            try:
                dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
            except ValueError:
                dt = None
        if dt is not None:
            return dt.astimezone(tz).replace(tzinfo=None) if dt.tzinfo else dt
    return now_local().replace(microsecond=0)


def _header(headers: str, name: str) -> str:
    m = re.search(rf"^{name}:\s*(.+)$", headers or "", re.I | re.M)
    return m.group(1).strip() if m else ""


def unwrap_forward(sender: str, subject: str, body: str) -> tuple[str, str, str]:
    """'Fwd: …' from the user → the original sender, subject and body."""
    if not re.match(r"^\s*(fwd?|fw):", subject, re.I):
        return sender, subject, body
    marker = FORWARD_MARKER.search(body)
    if not marker:
        return sender, subject, body
    rest = body[marker.end():]
    head = rest[:1500]
    f = FWD_FROM.search(head)
    if not f:
        return sender, subject, body
    original = parseaddr(f.group(1))[1] or sender
    s = FWD_SUBJECT.search(head)
    return original.lower(), (s.group(1).strip() if s else re.sub(r"^\s*(fwd?|fw):\s*", "", subject, flags=re.I)), rest


def to_message(payload: dict) -> EmailMessage:
    headers = _pick(payload, "headers")
    sender = parseaddr(_pick(payload, "from", "sender", "From"))[1].lower()
    subject = _pick(payload, "subject", "Subject")
    html = _pick(payload, "html", "HtmlBody", "body-html")
    text = _pick(payload, "text", "TextBody", "plain", "body-plain")
    body = (html or text)[:MAX_BODY]
    date = _pick(payload, "date", "Date") or _header(headers, "Date")
    message_id = _pick(payload, "message_id", "MessageID", "Message-Id", "message-id") or _header(headers, "Message-ID")
    sender, subject, body = unwrap_forward(sender, subject, body)
    if not message_id:
        message_id = "in-" + hashlib.sha256(f"{sender}|{subject}|{date}|{body[:5000]}".encode()).hexdigest()[:32]
    return EmailMessage(message_id.strip("<> ")[:200], sender, subject, body, _when(date))
