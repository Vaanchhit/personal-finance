"""Secrets at rest (Fernet, TOKEN_ENCRYPTION_KEY) and short-lived signed
values (OAuth state) derived from the same key."""
import base64
import hashlib
import hmac
import json
import time

from .config import get_settings


class CryptoNotConfigured(RuntimeError):
    pass


def _key() -> str:
    key = get_settings().token_encryption_key
    if not key:
        raise CryptoNotConfigured(
            "TOKEN_ENCRYPTION_KEY is not set. Generate one with: python -c 'from cryptography.fernet import "
            "Fernet; print(Fernet.generate_key().decode())'")
    return key


def encrypt(plaintext: str) -> str:
    from cryptography.fernet import Fernet
    return Fernet(_key().encode()).encrypt(plaintext.encode()).decode()


def decrypt(token: str) -> str:
    from cryptography.fernet import Fernet
    return Fernet(_key().encode()).decrypt(token.encode()).decode()


def _mac(payload: bytes) -> str:
    k = hashlib.sha256(b"oauth-state|" + _key().encode()).digest()
    return base64.urlsafe_b64encode(hmac.new(k, payload, hashlib.sha256).digest()).decode().rstrip("=")


def sign_state(data: dict, ttl_seconds: int = 900) -> str:
    payload = base64.urlsafe_b64encode(json.dumps({**data, "exp": int(time.time()) + ttl_seconds}).encode()) \
        .decode().rstrip("=")
    return f"{payload}.{_mac(payload.encode())}"


def verify_state(state: str) -> dict | None:
    try:
        payload, mac = state.rsplit(".", 1)
        if not hmac.compare_digest(mac, _mac(payload.encode())):
            return None
        data = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    except (ValueError, TypeError):
        return None
    return data if data.get("exp", 0) >= time.time() else None
