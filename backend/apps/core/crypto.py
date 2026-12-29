"""Field-level encryption and blind indexes for personal data (V3.2 §6.4).

AES-256-GCM for the value, HMAC-SHA256 for a searchable blind index, and a
separate key for each purpose. Keys come from the environment (a secrets
manager in production); they are never stored in the database or the repo.
"""
import base64
import hashlib
import hmac
import os

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

VERSION = "v1"


class PIIKeyMissing(RuntimeError):
    pass


def _key(name: str) -> bytes:
    raw = os.environ.get(name, "")
    if not raw:
        raise PIIKeyMissing(f"{name} غير مضبوط؛ لا يمكن تشفير أو قراءة البيانات الشخصية.")
    key = base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4))
    if len(key) != 32:
        raise PIIKeyMissing(f"{name} يجب أن يكون ٣٢ بايت (base64).")
    return key


def encrypt(value: str) -> str:
    if value in (None, ""):
        return ""
    nonce = os.urandom(12)
    blob = AESGCM(_key("NAWAH_PII_KEY")).encrypt(nonce, str(value).encode("utf-8"), VERSION.encode())
    return f"{VERSION}:" + base64.urlsafe_b64encode(nonce + blob).decode()


def decrypt(token: str) -> str:
    if not token:
        return ""
    version, _, payload = token.partition(":")
    if version != VERSION or not payload:
        raise ValueError("صيغة غير معروفة للنص المشفر.")
    raw = base64.urlsafe_b64decode(payload)
    plain = AESGCM(_key("NAWAH_PII_KEY")).decrypt(raw[:12], raw[12:], VERSION.encode())
    return plain.decode("utf-8")


def blind_index(value: str) -> str:
    """Deterministic HMAC for exact-match search without decrypting anything."""
    if value in (None, ""):
        return ""
    normalised = "".join(str(value).split()).lower()
    return hmac.new(_key("NAWAH_PII_INDEX_KEY"), normalised.encode("utf-8"), hashlib.sha256).hexdigest()


def mask(value: str) -> str:
    """Show enough to recognise, never the whole value."""
    if not value:
        return ""
    text = str(value)
    if len(text) <= 4:
        return "*" * len(text)
    return text[:3] + "*" * (len(text) - 6) + text[-3:]
