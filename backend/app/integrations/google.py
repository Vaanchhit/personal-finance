"""Gmail over its REST API with httpx (no Google SDK on the serverless backend).

Web OAuth: /api/integrations/google/start → Google consent (gmail.readonly,
offline access) → /callback stores the refresh token Fernet-encrypted in the
integrations table. The client refreshes short-lived access tokens itself."""
import base64
import re
from datetime import datetime
from urllib.parse import urlencode

import httpx

from .. import budget
from ..config import get_settings
from ..ingestion.parsers.base import EmailMessage

SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
API = "https://gmail.googleapis.com/gmail/v1/users/me"


class GoogleError(RuntimeError):
    pass


class HistoryExpired(GoogleError):
    """startHistoryId is too old (Gmail keeps roughly a week): fall back to a query."""


class MessageGone(GoogleError):
    """The message was deleted (or moved out of reach) after it was listed."""


class GoogleTimeout(GoogleError):
    """The call ran out of time (request budget or network timeout): stop this
    tick and resume later; it says nothing about the message being fetched."""


class AuthRevoked(GoogleError):
    """The refresh token no longer works (revoked, or expired in testing mode)."""


def configured() -> bool:
    s = get_settings()
    return bool(s.google_client_id and s.google_client_secret and s.token_encryption_key)


def authorization_url(state: str) -> str:
    s = get_settings()
    return AUTH_URL + "?" + urlencode({
        "client_id": s.google_client_id, "redirect_uri": s.google_redirect, "response_type": "code",
        "scope": SCOPE, "access_type": "offline", "prompt": "consent", "include_granted_scopes": "false",
        "state": state})


def exchange_code(code: str) -> dict:
    s = get_settings()
    r = httpx.post(TOKEN_URL, data={"code": code, "client_id": s.google_client_id,
                                    "client_secret": s.google_client_secret, "redirect_uri": s.google_redirect,
                                    "grant_type": "authorization_code"}, timeout=20)
    if r.status_code >= 300:
        raise GoogleError(f"token exchange failed ({r.status_code}): {r.json().get('error_description', r.text[:200])}")
    return r.json()


def revoke(token: str) -> None:
    try:
        httpx.post(REVOKE_URL, data={"token": token}, timeout=10)
    except httpx.HTTPError:
        pass   # the local copy is deleted either way


class GmailClient:
    def __init__(self, refresh_token: str, http: httpx.Client | None = None):
        self.refresh_token = refresh_token
        self.http = http or httpx.Client(timeout=25)
        self._access: str | None = None

    def _token(self) -> str:
        if self._access:
            return self._access
        s = get_settings()
        r = self._send("POST", TOKEN_URL, data={"client_id": s.google_client_id,
                                                "client_secret": s.google_client_secret,
                                                "refresh_token": self.refresh_token, "grant_type": "refresh_token"})
        if r.status_code in (400, 401):
            raise AuthRevoked("Google refused the stored refresh token; reconnect Gmail in Settings")
        if r.status_code >= 300:
            raise GoogleError(f"token refresh failed ({r.status_code})")
        self._access = r.json()["access_token"]
        return self._access

    def _send(self, method: str, url: str, **kw) -> httpx.Response:
        """One HTTP call inside the request's time budget; network trouble becomes GoogleError."""
        try:
            budget.check("a Gmail call")
            return self.http.request(method, url, timeout=budget.timeout(15), **kw)
        except budget.BudgetExceeded as exc:
            raise GoogleTimeout(str(exc)) from exc
        except httpx.TimeoutException as exc:
            raise GoogleTimeout(f"Gmail request timed out: {exc.__class__.__name__}") from exc
        except httpx.HTTPError as exc:
            raise GoogleError(f"Gmail request failed: {exc.__class__.__name__}") from exc

    def _req(self, method: str, path: str, **kw) -> dict:
        token = self._token()
        r = self._send(method, API + path, headers={"Authorization": f"Bearer {token}"}, **kw)
        if r.status_code == 404 and path.startswith("/history"):
            raise HistoryExpired("history id expired")
        if r.status_code == 404 and path.startswith("/messages/"):
            raise MessageGone(f"message {path.rsplit('/', 1)[-1]} no longer exists")
        if r.status_code == 401:
            raise AuthRevoked("Gmail rejected the access token")
        if r.status_code >= 300:
            raise GoogleError(f"Gmail API {path.split('?')[0]} failed ({r.status_code}): {r.text[:200]}")
        return r.json() if r.content else {}

    def profile(self) -> dict:
        return self._req("GET", "/profile")

    def list_messages(self, q: str, page_token: str | None = None, max_results: int = 100) -> dict:
        params = {"q": q, "maxResults": max_results}
        if page_token:
            params["pageToken"] = page_token
        return self._req("GET", "/messages", params=params)

    def list_history(self, start_history_id: str, page_token: str | None = None) -> dict:
        params = {"startHistoryId": start_history_id, "historyTypes": "messageAdded", "maxResults": 500}
        if page_token:
            params["pageToken"] = page_token
        return self._req("GET", "/history", params=params)

    def get_message(self, message_id: str, fmt: str = "full") -> dict:
        params: dict = {"format": fmt}
        if fmt == "metadata":
            params["metadataHeaders"] = ["From", "Subject"]
        return self._req("GET", f"/messages/{message_id}", params=params)

    def watch(self, topic: str) -> dict:
        return self._req("POST", "/watch", json={"topicName": topic, "labelIds": ["INBOX"],
                                                 "labelFilterBehavior": "include"})


# --------------------------------------------------------------------------- message decoding

def headers_of(m: dict) -> dict:
    return {h["name"].lower(): h["value"] for h in m.get("payload", {}).get("headers", [])}


def sender_address(from_header: str) -> str:
    """The one address in a From header, or "" when it is not clearly one address
    ('<x@evil.com> alerts@bank.in' must never pass for the bank)."""
    s = from_header.strip()
    m = re.fullmatch(r"[^<>]*<\s*([^<>\s]+)\s*>", s)
    address = (m.group(1) if m else s).lower()
    return address if re.fullmatch(r"[^\s<>@,;\"()]+@[a-z0-9.-]+", address) else ""


IN_SPAM = "Gmail marked it as spam, so it wasn’t added"
UNPROVEN = "Gmail couldn’t confirm who sent it, so it wasn’t added"


def doubt_about(m: dict, sender: str) -> str | None:
    """Anyone can type a bank's address into "From". Gmail checks the sender's
    signature and writes the verdict at the top; a forged copy can only sit below it."""
    if "SPAM" in (m.get("labelIds") or []):
        return IN_SPAM
    verdict = next((h["value"].lower() for h in m.get("payload", {}).get("headers", [])
                    if h["name"].lower() == "authentication-results"
                    and h["value"].strip().lower().startswith("mx.google.com")), None)
    if verdict is None:         # not delivered over the internet (or the header was not returned)
        return None
    dmarc = re.search(r"\bdmarc=(\w+)", verdict)
    if dmarc and dmarc.group(1) != "none":
        return None if dmarc.group(1).endswith("pass") else UNPROVEN
    # the domain publishes no policy: accept a valid signature or server that belongs to it
    domain = sender.rpartition("@")[2]
    proven = re.findall(r"\bdkim=pass[^;]*?header\.[id]=@?([a-z0-9.-]+)", verdict) \
        + re.findall(r"\bspf=pass[^;]*?smtp\.mailfrom=(?:[^\s;@]*@)?([a-z0-9.-]+)", verdict)
    return None if any(_related(domain, d) for d in proven) else UNPROVEN


def _related(a: str, b: str) -> bool:
    return bool(a and b) and "." in b and "." in a and (a == b or a.endswith("." + b) or b.endswith("." + a))


MAX_BODY = 400_000       # characters of one email that are read


def _decode(data: str) -> str:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", "ignore")


def body_of(payload: dict, prefer_html: bool = False) -> str:
    if payload.get("body", {}).get("data") and not payload.get("parts"):
        return _decode(payload["body"]["data"])
    found: dict[str, str] = {}

    def walk(p: dict):
        mime = p.get("mimeType", "")
        if mime in ("text/plain", "text/html") and p.get("body", {}).get("data") and mime not in found:
            found[mime] = _decode(p["body"]["data"])
        for child in p.get("parts", []) or []:
            walk(child)
    walk(payload)
    order = ("text/html", "text/plain") if prefer_html else ("text/plain", "text/html")
    return next((found[m] for m in order if m in found), "")


def to_email_message(m: dict, prefer_html: bool = False) -> EmailMessage:
    h = headers_of(m)
    tz = get_settings().tz
    received = datetime.fromtimestamp(int(m.get("internalDate", 0)) / 1000, tz).replace(tzinfo=None)
    sender = sender_address(h.get("from", ""))
    return EmailMessage(m["id"], sender, h.get("subject", ""), body_of(m.get("payload", {}), prefer_html)[:MAX_BODY],
                        received, doubt_about(m, sender))
