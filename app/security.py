"""Users, sessions, roles and webhook signatures."""
import hashlib
import hmac
import secrets
import time

from fastapi import HTTPException, Request

from . import db, totp
from .config import settings

TOLERANCE_SECONDS = 300
SESSION_SECONDS = 12 * 3600
ROLES = ("viewer", "member", "admin")
_failures: dict[str, list[float]] = {}


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)
    return f"{salt.hex()}${digest.hex()}"


def check_password(password: str, stored: str) -> bool:
    """Verify a stored scrypt hash without allowing corrupt rows to cause a 500."""
    if not isinstance(password, str) or not isinstance(stored, str):
        return False
    try:
        salt, separator, digest = stored.partition("$")
        if not separator or len(bytes.fromhex(salt)) != 16 or len(bytes.fromhex(digest)) != 64:
            return False
        test = hashlib.scrypt(password.encode("utf-8"), salt=bytes.fromhex(salt), n=2**14, r=8, p=1)
        return hmac.compare_digest(test, bytes.fromhex(digest))
    except (ValueError, TypeError, UnicodeError):
        return False


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def seal(text: str) -> str:
    from .integrations import _cipher
    return _cipher().encrypt(text.encode()).decode()


def unseal(text: str) -> str:
    from .integrations import _cipher
    return _cipher().decrypt(text.encode()).decode()


def use_code(user: dict, code: str, column: str = "totp_secret") -> bool:
    step = totp.match(unseal(user[column]), code, user["totp_step"])
    if step is None:
        return False
    # Conditional update so two simultaneous requests cannot spend the same code.
    return bool(db.execute("UPDATE users SET totp_step=? WHERE id=? AND totp_step<?", (step, user["id"], step)))


def login(email: str, password: str, code: str = "") -> dict:
    # Keyed by account: behind a hosting proxy every visitor can share one address.
    client = email.lower().strip()
    recent = [t for t in _failures.get(client, []) if time.time() - t < 300]
    if len(recent) >= 8:
        raise HTTPException(429, "Too many failed sign-ins. Wait five minutes.")
    user = db.one("SELECT * FROM users WHERE email=? AND active=1", (email.lower().strip(),))
    if not user or not check_password(password, user["password_hash"]):
        _failures[client] = [*recent, time.time()]
        raise HTTPException(401, "Wrong email or password.")
    if user["totp_secret"]:
        if not code.strip():
            raise HTTPException(401, "Enter the 6-digit code from your authenticator app.")
        if not use_code(user, code):
            _failures[client] = [*recent, time.time()]
            raise HTTPException(401, "That code is wrong or already used. Wait for the next one.")
    # A successful sign-in resets the account's consecutive-failure window.
    _failures.pop(client, None)
    token = secrets.token_urlsafe(32)
    db.execute("DELETE FROM sessions WHERE expires_at < ?", (int(time.time()),))
    db.insert("sessions", {"token_hash": _hash(token), "user_id": user["id"],
                           "expires_at": int(time.time()) + SESSION_SECONDS})
    return {"token": token, "name": user["name"], "role": user["role"]}


def logout(token: str) -> None:
    db.execute("DELETE FROM sessions WHERE token_hash=?", (_hash(token),))


def bearer(request: Request) -> str:
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    return token if scheme.lower() == "bearer" else ""


def require_user(request: Request) -> None:
    """Accept the server's ADMIN_TOKEN (owner) or a signed-in user's session."""
    if not settings.admin_token:
        raise HTTPException(503, "Set ADMIN_TOKEN on the server, then restart, to unlock the app.")
    token = bearer(request)
    if token and hmac.compare_digest(token.encode(), settings.admin_token.encode()):
        user = {"id": "owner", "name": "Owner", "role": "admin"}
    else:
        user = token and db.one(
            "SELECT u.id, u.name, u.role, u.totp_secret IS NOT NULL AS two_factor FROM sessions s JOIN users u ON u.id=s.user_id "
            "WHERE s.token_hash=? AND s.expires_at>? AND u.active=1", (_hash(token), int(time.time())))
    if not user:
        raise HTTPException(401, "Sign in to continue.")
    if user["role"] == "viewer" and request.method != "GET" and request.url.path != "/api/auth/logout" \
            and not request.url.path.startswith("/api/account/"):
        raise HTTPException(403, "Your role is read-only.")
    request.state.user = user


def require_role(request: Request, role: str = "admin") -> dict:
    user = request.state.user
    if ROLES.index(user["role"]) < ROLES.index(role):
        raise HTTPException(403, "An administrator has to do this.")
    return user


def sign(secret: str, timestamp: str, body: bytes) -> str:
    return hmac.new(secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256).hexdigest()


def verify_webhook(workflow_id: str, secret: str, timestamp: str, signature: str, body: bytes) -> None:
    """HMAC over timestamp and body, a 5 minute window, and no replays."""
    signature = signature.removeprefix("sha256=")
    try:
        sent_at = int(timestamp)
    except ValueError as exc:
        raise HTTPException(401, "Missing or invalid timestamp.") from exc
    if abs(time.time() - sent_at) > TOLERANCE_SECONDS:
        raise HTTPException(401, "Timestamp is outside the allowed window.")
    if not hmac.compare_digest(sign(secret, timestamp, body).encode(), signature.encode()):
        raise HTTPException(401, "Invalid signature.")
    db.execute("DELETE FROM webhook_deliveries WHERE received_at < ?", (int(time.time()) - 3600,))
    added = db.execute("INSERT OR IGNORE INTO webhook_deliveries VALUES (?,?,?)",
                       (f"{workflow_id}:{signature}", workflow_id, int(time.time())))
    if not added:
        raise HTTPException(409, "This delivery was already received.")
