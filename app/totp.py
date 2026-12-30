"""Time-based one-time passwords (RFC 6238), as used by authenticator apps."""
import base64
import hashlib
import hmac
import secrets
import struct
import time
from urllib.parse import quote

STEP = 30


def new_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode()


def code_at(secret: str, step: int) -> str:
    digest = hmac.new(base64.b32decode(secret), struct.pack(">Q", step), hashlib.sha1).digest()
    offset = digest[-1] & 15
    number = struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return f"{number % 1_000_000:06d}"


def match(secret: str, code: str, used_step: int = 0) -> int | None:
    """Return the matching time step, allowing 30 seconds of clock drift. A used step never matches again."""
    code = code.replace(" ", "")
    now = int(time.time()) // STEP
    for step in (now - 1, now, now + 1):
        if step > used_step and hmac.compare_digest(code_at(secret, step).encode(), code.encode()):
            return step
    return None


def uri(secret: str, email: str) -> str:
    return f"otpauth://totp/TRYWEEX:{quote(email)}?secret={secret}&issuer=TRYWEEX"
