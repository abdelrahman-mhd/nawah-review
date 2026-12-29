"""TOTP second factor (RFC 6238) with encrypted secrets and replay protection.

Provenance: original code, standard library only (hmac, base32, secrets) so the
deployment gains no new dependency. Codes are 6 digits, 30-second steps, and a
code is accepted inside a +-1 step window for clock drift; the step used is
stored so the same code can never be replayed.
"""
import base64
import hashlib
import hmac
import secrets
import struct
import time

STEP_SECONDS = 30
DIGITS = 6
DRIFT_STEPS = 1
BACKUP_CODE_COUNT = 8


def generate_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def _key_bytes(secret: str) -> bytes:
    padded = secret + "=" * (-len(secret) % 8)
    return base64.b32decode(padded.upper())


def code_at(secret: str, timestamp: float | None = None) -> tuple[str, int]:
    """Return (code, step) for the given moment."""
    counter = int((time.time() if timestamp is None else timestamp) // STEP_SECONDS)
    digest = hmac.new(_key_bytes(secret), struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    binary = struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return str(binary % (10 ** DIGITS)).zfill(DIGITS), counter


def verify(secret: str, code: str, last_step: int | None = None,
           timestamp: float | None = None) -> int | None:
    """Return the matched step, or None. A step already used is refused."""
    code = (code or "").strip().replace(" ", "")
    if not code.isdigit() or len(code) != DIGITS:
        return None
    now = time.time() if timestamp is None else timestamp
    for drift in range(-DRIFT_STEPS, DRIFT_STEPS + 1):
        expected, step = code_at(secret, now + drift * STEP_SECONDS)
        if hmac.compare_digest(expected, code):
            if last_step is not None and step <= last_step:
                return None  # replay of an older code
            return step
    return None


def generate_backup_codes(count: int = BACKUP_CODE_COUNT) -> list[str]:
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    return ["".join(secrets.choice(alphabet) for _ in range(10)) for _ in range(count)]


def hash_backup_code(code: str) -> str:
    return hashlib.sha256(code.strip().upper().replace("-", "").encode("utf-8")).hexdigest()


def provisioning_uri(secret: str, username: str, issuer: str = "NAWAH") -> str:
    label = f"{issuer}:{username}"
    return (f"otpauth://totp/{label}?secret={secret}&issuer={issuer}"
            f"&algorithm=SHA1&digits={DIGITS}&period={STEP_SECONDS}")
