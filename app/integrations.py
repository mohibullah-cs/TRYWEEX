"""Google OAuth (Gmail, Calendar) and verified connection status for every integration.

A service is reported "connected" only after a real request to it succeeded."""
import base64
import hashlib
import json
import logging
import secrets
import time
from datetime import datetime, timedelta
from email.message import EmailMessage
from urllib.parse import quote, urlencode, urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx
from cryptography.fernet import Fernet, InvalidToken

from . import db, tools
from .config import settings

logger = logging.getLogger("tryweex.google")
SCOPES = ["openid", "email", "https://www.googleapis.com/auth/gmail.readonly",
          "https://www.googleapis.com/auth/gmail.send", "https://www.googleapis.com/auth/calendar.events"]
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
CALLBACK_PATH = "/oauth/google/callback"
# The permissions Gmail and Calendar cannot work without. Google lets a user untick each one.
REQUIRED = {SCOPES[2]: "read Gmail", SCOPES[3]: "send Gmail", SCOPES[4]: "Calendar events"}
LOOPBACK = ("127.0.0.1", "localhost")
GMAIL = "https://gmail.googleapis.com/gmail/v1/users/me"
CALENDAR = "https://www.googleapis.com/calendar/v3/calendars/primary/events"


def _cipher() -> Fernet:
    secret = settings.encryption_key or settings.admin_token
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(secret.encode()).digest()))


def _setting(key: str) -> str | None:
    row = db.one("SELECT value FROM settings WHERE key=?", (key,))
    return row["value"] if row else None


def _set(key: str, value: str) -> None:
    db.execute("INSERT INTO settings VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))


def google_configured() -> bool:
    return bool(settings.google_client_id and settings.google_client_secret)


def redirect_uri(request_base: str) -> str:
    """The one place that builds the callback address.

    On this computer it is always http://127.0.0.1:<the port in use>, so opening the app as
    "localhost", or an old PUBLIC_BASE_URL with another port, cannot change it.
    Elsewhere PUBLIC_BASE_URL wins, because a proxy can hide the real scheme and host."""
    seen = urlsplit(request_base)
    public = urlsplit(settings.public_base_url)
    if seen.hostname in LOOPBACK and (not public.netloc or public.hostname in LOOPBACK):
        port = f":{seen.port}" if seen.port else ""
        return f"{seen.scheme}://127.0.0.1{port}{CALLBACK_PATH}"
    base = public if public.netloc else seen
    return f"{base.scheme}://{base.netloc}{CALLBACK_PATH}"


def authorize_url(uri: str) -> str:
    if not google_configured():
        raise tools.ToolError("Set GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET on the server first.")
    state = secrets.token_urlsafe(24)
    db.execute("DELETE FROM settings WHERE key LIKE 'oauth:%' AND CAST(value AS INTEGER) < ?", (int(time.time()),))
    # The address is saved with the state so the token exchange sends exactly the same one.
    _set(f"oauth:{state}", f"{int(time.time()) + 600}|{uri}")
    logger.info("Google sign-in started. Authorized redirect URI must be: %s", uri)
    return AUTH_URL + "?" + urlencode({
        "client_id": settings.google_client_id, "redirect_uri": uri, "response_type": "code",
        "scope": " ".join(SCOPES), "access_type": "offline", "prompt": "consent", "state": state})


async def _token_request(data: dict) -> dict:
    data = {**data, "client_id": settings.google_client_id, "client_secret": settings.google_client_secret}
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            res = await client.post(TOKEN_URL, data=data)
    except httpx.HTTPError as exc:
        raise tools.ToolError("Could not reach Google.", True) from exc
    if res.status_code != 200:
        try:
            code = str(res.json().get("error", ""))[:60]
        except (ValueError, AttributeError):
            code = ""
        hint = {"invalid_client": "Check GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET, then restart.",
                "redirect_uri_mismatch": "The redirect URI is not registered in Google Cloud.",
                "invalid_grant": "The sign-in expired or was revoked. Disconnect and connect Google again."
                }.get(code, "Disconnect and connect Google again.")
        raise tools.ToolError(f"Google refused the authorization ({code or res.status_code}). {hint}")
    return res.json()


def _store(tokens: dict, account: str) -> None:
    blob = _cipher().encrypt(json.dumps(tokens).encode()).decode()
    db.execute("INSERT OR REPLACE INTO oauth_tokens VALUES ('google',?,?,?)", (blob, account, db.now()))


def _consume_state(state: str) -> str:
    """Check a state value, use it up, and return the redirect URI it was issued with."""
    saved = _setting(f"oauth:{state}")
    expires, _, uri = (saved or "").partition("|")
    used = db.execute("DELETE FROM settings WHERE key=?", (f"oauth:{state}",))
    if not uri or not used or int(expires) < time.time():
        raise tools.ToolError("This sign-in link expired. Start again from Integrations.")
    return uri


async def finish_oauth(code: str, state: str, error: str = "") -> None:
    uri = _consume_state(state)
    if error or not code:
        raise tools.ToolError("Google sign-in was cancelled or blocked"
                              f"{f' ({error[:60]})' if error else ''}.")
    data = await _token_request({"code": code, "grant_type": "authorization_code", "redirect_uri": uri})
    missing = [label for scope, label in REQUIRED.items() if scope not in data.get("scope", "").split()]
    if missing:
        await _revoke(data.get("refresh_token") or data.get("access_token"))
        _forget_google()
        raise tools.ToolError(f"Google did not grant: {', '.join(missing)}. "
                              "Connect again and tick every permission box.")
    account = "Google account"
    try:  # the id_token came directly from Google over TLS; it is only used for display
        part = data["id_token"].split(".")[1]
        account = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))["email"]
    except (KeyError, ValueError, IndexError):
        pass
    _store({"refresh_token": data.get("refresh_token"), "access_token": data["access_token"],
            "expires_at": time.time() + data.get("expires_in", 3600) - 60}, account)
    _forget_checks()


def google_row() -> dict | None:
    return db.one("SELECT * FROM oauth_tokens WHERE provider='google'")


def _forget_checks() -> None:
    db.execute("DELETE FROM settings WHERE key IN "
               "('verify:google','verify:gmail','verify:calendar','google_error')")


def _forget_google() -> None:
    db.execute("DELETE FROM oauth_tokens WHERE provider='google'")
    db.execute("DELETE FROM settings WHERE key LIKE 'oauth:%'")
    _forget_checks()


async def _revoke(token: str | None) -> None:
    """Ask Google to cancel the grant. Best effort: local removal happens regardless."""
    if not token:
        return
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            res = await client.post(REVOKE_URL, data={"token": token})
        if res.status_code != 200:
            logger.warning("Google did not confirm revocation (HTTP %s).", res.status_code)
    except httpx.HTTPError:
        logger.warning("Could not reach Google to revoke access.")


async def disconnect_google() -> None:
    row, token = google_row(), None
    if row:
        try:
            tokens = json.loads(_cipher().decrypt(row["data"].encode()))
            token = tokens.get("refresh_token") or tokens.get("access_token")
        except (InvalidToken, ValueError):
            pass
    _forget_google()
    await _revoke(token)


def set_google_error(message: str) -> None:
    _set("google_error", message)


def google_error() -> str:
    return _setting("google_error") or ""


async def _access_token() -> str:
    row = google_row()
    if not row:
        raise tools.ToolError("Google is not connected. Connect it on the Integrations page.")
    try:
        tokens = json.loads(_cipher().decrypt(row["data"].encode()))
    except InvalidToken as exc:
        raise tools.ToolError("Stored Google tokens cannot be decrypted. Reconnect the account.") from exc
    if tokens["expires_at"] < time.time():
        if not tokens.get("refresh_token"):
            raise tools.ToolError("Google access expired. Reconnect the account.")
        fresh = await _token_request({"refresh_token": tokens["refresh_token"], "grant_type": "refresh_token"})
        if fresh.get("refresh_token"):
            tokens["refresh_token"] = fresh["refresh_token"]
        tokens.update(access_token=fresh["access_token"], expires_at=time.time() + fresh.get("expires_in", 3600) - 60)
        _store(tokens, row["account"])
    return tokens["access_token"]


def _explain(res) -> str:
    """Turn Google's error reply into something a person can act on."""
    try:
        message = str(res.json()["error"]["message"])[:300]
    except (ValueError, KeyError, TypeError):
        message = ""
    text = f"Google returned HTTP {res.status_code}. {message}".strip()
    low = message.lower()
    if res.status_code == 403 and "insufficient" in low:
        text += " Disconnect Google, connect again and tick every permission box."
    elif res.status_code == 403 and ("has not been used" in low or "is disabled" in low):
        text += " Enable this API in the same Google Cloud project as your OAuth client."
    elif res.status_code == 401:
        text += " Disconnect Google and connect again."
    return text


async def _google(method: str, url: str, **kwargs) -> dict:
    token = await _access_token()
    try:
        async with httpx.AsyncClient(timeout=25) as client:
            res = await client.request(method, url, headers={"Authorization": f"Bearer {token}"}, **kwargs)
    except httpx.HTTPError as exc:
        raise tools.ToolError("Could not reach Google.", True) from exc
    if res.status_code >= 300:
        raise tools.ToolError(_explain(res), res.status_code in (429, 500, 502, 503))
    return {} if res.status_code == 204 else res.json()  # deleting returns no body


async def gmail_search(query: str = "", limit: int = 8) -> list[dict]:
    found = await _google("GET", f"{GMAIL}/messages", params={"q": query, "maxResults": min(limit, 20)})
    results = []
    for item in found.get("messages", []):
        msg = await _google("GET", f"{GMAIL}/messages/{quote(item['id'], safe='')}", params={"format": "metadata"})
        headers = {h["name"].lower(): h["value"] for h in msg.get("payload", {}).get("headers", [])}
        results.append({"id": item["id"], "from": headers.get("from"), "subject": headers.get("subject"),
                        "date": headers.get("date"), "snippet": msg.get("snippet")})
    return results


def _body(payload: dict) -> str:
    data = payload.get("body", {}).get("data")
    if data and payload.get("mimeType", "").startswith("text/plain"):
        return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", "replace")
    return "\n".join(filter(None, (_body(p) for p in payload.get("parts", []))))


async def gmail_read(message_id: str) -> dict:
    msg = await _google("GET", f"{GMAIL}/messages/{quote(message_id, safe='')}", params={"format": "full"})
    headers = {h["name"].lower(): h["value"] for h in msg.get("payload", {}).get("headers", [])}
    return {"from": headers.get("from"), "subject": headers.get("subject"),
            "body": (_body(msg.get("payload", {})) or msg.get("snippet", ""))[:8000]}


async def gmail_send(to: str, subject: str, body: str) -> dict:
    if "@" not in to or any(c in to + subject for c in "\r\n"):
        raise tools.ToolError("Invalid recipient or subject.")
    message = EmailMessage()
    message["To"], message["Subject"] = to, subject
    message.set_content(body)
    raw = base64.urlsafe_b64encode(message.as_bytes()).decode()
    sent = await _google("POST", f"{GMAIL}/messages/send", json={"raw": raw})
    return {"sent_to": to, "id": sent.get("id")}


async def calendar_list(limit: int = 10) -> list[dict]:
    data = await _google("GET", CALENDAR, params={"timeMin": db.now(), "maxResults": limit,
                                                  "singleEvents": "true", "orderBy": "startTime"})
    return [{"title": e.get("summary"), "start": e.get("start"), "end": e.get("end")} for e in data.get("items", [])]


def _moment(value: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise tools.ToolError(f"'{value}' is not an ISO 8601 date and time.") from exc
    if parsed.tzinfo is None:
        raise tools.ToolError(f"Give a UTC offset with the time, for example {value}+05:00.")
    return parsed


def _range(start: str, end: str) -> tuple[datetime, datetime]:
    first, last = _moment(start), _moment(end)
    if last <= first:
        raise tools.ToolError("The end must be after the start.")
    return first, last


def _guests(emails: list[str]) -> list[dict]:
    if any("@" not in e or any(c.isspace() for c in e) for e in emails):
        raise tools.ToolError("Every guest needs a valid email address.")
    return [{"email": e} for e in emails]


def _event(e: dict) -> dict:
    return {"id": e.get("id"), "title": e.get("summary"), "start": e.get("start"), "end": e.get("end"),
            "location": e.get("location"), "guests": [a.get("email") for a in e.get("attendees", [])],
            "repeating": bool(e.get("recurringEventId"))}


async def _events(start: str, end: str = "", query: str = "") -> tuple[list[dict], str, bool]:
    """Raw events overlapping the range, the calendar's time zone, and whether the list was cut off."""
    params = {"timeMin": start, "singleEvents": "true", "orderBy": "startTime", "maxResults": 250}
    params.update({k: v for k, v in (("timeMax", end), ("q", query)) if v})
    items, zone, page = [], "", ""
    for _ in range(4):
        data = await _google("GET", CALENDAR, params={**params, **({"pageToken": page} if page else {})})
        items += data.get("items", [])
        zone, page = data.get("timeZone", zone), data.get("nextPageToken", "")
        if not page:
            break
    return items, zone, bool(page)


async def calendar_events(start: str = "", end: str = "", query: str = "", limit: int = 25) -> dict:
    if start:
        _moment(start)
    if end:
        _range(start or db.now(), end)
    items, zone, cut = await _events(start or db.now(), end, query)
    return {"time_zone": zone, "events": [_event(e) for e in items[:limit]], "more": cut or len(items) > limit}


async def calendar_availability(start: str, end: str, minutes: int = 30) -> dict:
    """Busy and free times in a window, worked out from the events (needs no extra OAuth scope)."""
    first, last = _range(start, end)
    if last - first > timedelta(days=31):
        raise tools.ToolError("Check at most 31 days at a time.")
    items, zone, cut = await _events(start, end)
    if cut:
        raise tools.ToolError("Too many events to check reliably. Use a shorter range.")
    try:
        local = ZoneInfo(zone)
    except (ZoneInfoNotFoundError, ValueError):
        local = first.tzinfo
    busy = []
    for e in items:
        declined = any(a.get("self") and a.get("responseStatus") == "declined" for a in e.get("attendees", []))
        if e.get("status") == "cancelled" or e.get("transparency") == "transparent" or declined:
            continue
        span = []
        for edge in ("start", "end"):
            value = e[edge]
            span.append(_moment(value["dateTime"]) if "dateTime" in value
                        else datetime.fromisoformat(value["date"]).replace(tzinfo=local))  # all-day
        if span[1] > first and span[0] < last:
            busy.append((max(span[0], first), min(span[1], last), e.get("summary")))
    free, cursor = [], first
    for begin, finish, _ in sorted(busy, key=lambda b: b[0]):
        if begin - cursor >= timedelta(minutes=minutes):
            free.append((cursor, begin))
        cursor = max(cursor, finish)
    if last - cursor >= timedelta(minutes=minutes):
        free.append((cursor, last))

    def shown(moment):
        return moment.astimezone(first.tzinfo).isoformat()

    return {"time_zone": zone, "available": not busy,
            "busy": [{"start": shown(b), "end": shown(f), "title": t} for b, f, t in busy],
            "free": [{"start": shown(b), "end": shown(f)} for b, f in free]}


async def calendar_get(event_id: str) -> dict:
    return _event(await _google("GET", f"{CALENDAR}/{quote(event_id, safe='')}"))


async def calendar_create(title: str, start: str, end: str, description: str = "",
                          guests: list[str] | None = None, location: str = "") -> dict:
    body = {"summary": title, "description": description,
            "start": {"dateTime": start}, "end": {"dateTime": end}}
    if location:
        body["location"] = location
    options = {}
    if guests:
        _range(start, end)
        body["attendees"] = _guests(guests)
        options["params"] = {"sendUpdates": "all"}  # Google emails the invitations
    event = await _google("POST", CALENDAR, json=body, **options)
    return {"id": event.get("id"), "link": event.get("htmlLink")}


async def calendar_update(event_id: str, changes: dict, notify: bool = True) -> dict:
    """Change only the given fields. A new guest list replaces the old one."""
    body = {}
    if changes.get("start") and changes.get("end"):
        _range(changes["start"], changes["end"])
    for edge in ("start", "end"):
        if changes.get(edge):
            _moment(changes[edge])
            body[edge] = {"dateTime": changes[edge], "date": None}  # None clears an all-day date
    for ours, theirs in (("title", "summary"), ("description", "description"), ("location", "location")):
        if changes.get(ours) is not None:
            body[theirs] = changes[ours]
    if changes.get("guests") is not None:
        body["attendees"] = _guests(changes["guests"])
    if not body:
        raise tools.ToolError("Nothing to change.")
    event = await _google("PATCH", f"{CALENDAR}/{quote(event_id, safe='')}", json=body,
                          params={"sendUpdates": "all" if notify else "none"})
    return {"id": event.get("id"), "link": event.get("htmlLink")}


async def calendar_delete(event_id: str, notify: bool = True) -> dict:
    await _google("DELETE", f"{CALENDAR}/{quote(event_id, safe='')}",
                  params={"sendUpdates": "all" if notify else "none"})
    return {"deleted": event_id}


async def deliver_email(to: str, subject: str, body: str) -> dict:
    """Use the connected Gmail account, otherwise SMTP."""
    if google_row():
        return await gmail_send(to, subject, body)
    return await tools.send_email(to, subject, body)


# ---- verified status -----------------------------------------------------
NODES = {"gmail": "gmail_send", "calendar": "calendar_event", "email": "send_email",
         "slack": "slack_message", "discord": "discord_message", "http": "http_request", "webhook": None}


def _verification(key: str) -> dict:
    return json.loads(_setting(f"verify:{key}") or "{}")


def record_verification(key: str, ok: bool, detail: str) -> None:
    _set(f"verify:{key}", json.dumps({"ok": ok, "detail": detail, "at": db.now()}))


def overview() -> list[dict]:
    google = google_row()

    def item(key, name, about, configured, env):
        check = _verification(key)
        state = "not_configured" if not configured else (
            "configured" if not check else "connected" if check["ok"] else "error")
        return {"id": key, "name": name, "description": about, "state": state, "env": env,
                "detail": check.get("detail") if configured else None, "checked_at": check.get("at"),
                "node": NODES[key], "oauth": key in ("gmail", "calendar"),
                "account": google["account"] if google and key in ("gmail", "calendar") else None,
                "configured": configured}

    google_env = ["GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET"]
    return [
        item("gmail", "Gmail", "Read, search and send mail through your Google account.", bool(google), google_env),
        item("calendar", "Google Calendar", "List and create events.", bool(google), google_env),
        item("slack", "Slack", "Post to a channel through an incoming webhook.", bool(settings.slack_webhook_url), ["SLACK_WEBHOOK_URL"]),
        item("discord", "Discord", "Post to a channel through a webhook.", bool(settings.discord_webhook_url), ["DISCORD_WEBHOOK_URL"]),
        item("email", "Email (SMTP)", "Send mail through any SMTP server.", settings.email_ready, ["SMTP_HOST", "SMTP_FROM"]),
        {**item("http", "HTTP API", "Call public REST APIs. Private addresses are blocked.", True, []), "state": "built_in"},
        {**item("webhook", "Inbound webhooks", "Start workflows with signed requests.", True, []), "state": "built_in"},
    ]


async def verify(key: str) -> None:
    """Make a real request and remember whether it worked."""
    try:
        if key in ("gmail", "calendar"):
            await (calendar_list(1) if key == "calendar" else _google("GET", f"{GMAIL}/profile"))
            detail = "Gmail answered." if key == "gmail" else "Google Calendar answered."
        elif key == "discord":
            if not settings.discord_webhook_url:
                raise tools.ToolError("DISCORD_WEBHOOK_URL is not set.")
            async with httpx.AsyncClient(timeout=15) as client:
                if (await client.get(settings.discord_webhook_url)).status_code != 200:
                    raise tools.ToolError("Discord rejected the webhook URL.")
            detail = "Discord recognised the webhook."
        elif key == "slack":  # Slack has no read-only check, so a visible test message is sent
            await tools.send_chat("slack", "TRYWEEX connection test")
            detail = "Test message delivered."
        elif key == "email":
            import asyncio
            await asyncio.to_thread(_smtp_login)
            detail = "SMTP server accepted the login."
        else:
            raise LookupError("Nothing to test for this integration.")
    except LookupError:
        raise
    except Exception as exc:
        detail = str(exc) if isinstance(exc, tools.ToolError) else f"Check failed: {type(exc).__name__}"
        record_verification(key, False, detail)
        return
    record_verification(key, True, detail)


def _smtp_login() -> None:
    import smtplib
    if not settings.email_ready:
        raise tools.ToolError("SMTP is not configured.")
    cls = smtplib.SMTP_SSL if settings.smtp_port == 465 else smtplib.SMTP
    with cls(settings.smtp_host, settings.smtp_port, timeout=20) as server:
        if settings.smtp_port != 465:
            server.starttls()
        if settings.smtp_username:
            server.login(settings.smtp_username, settings.smtp_password)
