"""Actions that touch the outside world, plus small safe utilities."""
import ast
import asyncio
import ipaddress
import operator
import smtplib
import socket
from email.message import EmailMessage
from urllib.parse import urlsplit, urlunsplit

import httpx

from .config import settings

MAX_RESPONSE_BYTES = 200_000


class ToolError(Exception):
    def __init__(self, message: str, retryable: bool = False):
        super().__init__(message)
        self.retryable = retryable


async def resolve_public(host: str, port: int) -> str:
    """Resolve a host and refuse private, loopback, link-local and reserved addresses."""
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise ToolError(f"Could not resolve host: {host}", True) from exc
    addresses = [ipaddress.ip_address(i[4][0].split("%")[0]) for i in infos]
    if not addresses or not all(a.is_global and not a.is_multicast for a in addresses):
        raise ToolError(f"Blocked: {host} points to a private or reserved network address.")
    return str(addresses[0])


async def safe_request(method: str, url: str, headers: dict | None = None, body: str | None = None) -> dict:
    """HTTP request with SSRF protection. The connection is pinned to the checked IP
    and redirects are not followed."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username:
        raise ToolError("URL must be a plain http(s) address without embedded credentials.")
    try:
        port = parts.port or (443 if parts.scheme == "https" else 80)
    except ValueError as exc:
        raise ToolError("Invalid port in URL.") from exc
    ip = await resolve_public(parts.hostname, port)
    netloc = f"[{ip}]:{port}" if ":" in ip else f"{ip}:{port}"
    pinned = urlunsplit((parts.scheme, netloc, parts.path or "/", parts.query, ""))
    sent = {k: str(v) for k, v in (headers or {}).items() if k.lower() != "host"}
    sent["Host"] = parts.netloc
    try:
        async with httpx.AsyncClient(timeout=20, follow_redirects=False, trust_env=False) as client:
            request = client.build_request(method, pinned, headers=sent,
                                           content=body.encode() if body else None)
            request.extensions["sni_hostname"] = parts.hostname
            response = await client.send(request, stream=True)
            data = bytearray()
            try:
                async for chunk in response.aiter_bytes():
                    data.extend(chunk)
                    if len(data) >= MAX_RESPONSE_BYTES:
                        break
            finally:
                await response.aclose()
    except httpx.HTTPError as exc:
        raise ToolError(f"Request failed: {type(exc).__name__}", True) from exc
    text = bytes(data[:MAX_RESPONSE_BYTES]).decode("utf-8", "replace")
    if response.status_code >= 300:
        retry = response.status_code == 429 or response.status_code >= 500
        raise ToolError(f"Server returned HTTP {response.status_code}.", retry)
    return {"status": response.status_code, "body": text}


def _send_email_sync(to: str, subject: str, body: str) -> None:
    message = EmailMessage()
    message["From"], message["To"], message["Subject"] = settings.smtp_from, to, subject
    message.set_content(body)
    cls = smtplib.SMTP_SSL if settings.smtp_port == 465 else smtplib.SMTP
    with cls(settings.smtp_host, settings.smtp_port, timeout=25) as server:
        if settings.smtp_port != 465:
            server.starttls()
        if settings.smtp_username:
            server.login(settings.smtp_username, settings.smtp_password)
        server.send_message(message)


async def send_email(to: str, subject: str, body: str) -> dict:
    if not settings.email_ready:
        raise ToolError("Email is not configured. Set SMTP_HOST and SMTP_FROM on the server.")
    if "@" not in to or any(c in to + subject for c in "\r\n"):
        raise ToolError("Invalid recipient or subject.")
    try:
        await asyncio.to_thread(_send_email_sync, to, subject, body)
    except (smtplib.SMTPException, OSError) as exc:
        raise ToolError(f"Email could not be sent: {type(exc).__name__}") from exc
    return {"sent_to": to, "subject": subject}


async def send_chat(service: str, text: str) -> dict:
    url = settings.slack_webhook_url if service == "slack" else settings.discord_webhook_url
    if not url:
        raise ToolError(f"{service.title()} is not configured. Set {service.upper()}_WEBHOOK_URL.")
    key = "text" if service == "slack" else "content"
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            response = await client.post(url, json={key: text[:1900]})
    except httpx.HTTPError as exc:
        raise ToolError(f"{service.title()} request failed: {type(exc).__name__}") from exc
    if response.status_code >= 300:
        raise ToolError(f"{service.title()} returned HTTP {response.status_code}.")
    return {"delivered": True, "service": service}


_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
        ast.Div: operator.truediv, ast.Mod: operator.mod, ast.Pow: operator.pow,
        ast.USub: operator.neg}


def calculate(expression: str) -> float:
    """Arithmetic only, evaluated from the syntax tree."""
    def walk(node):
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            return node.value
        if isinstance(node, ast.UnaryOp) and type(node.op) in _OPS:
            return _OPS[type(node.op)](walk(node.operand))
        if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
            left, right = walk(node.left), walk(node.right)
            if isinstance(node.op, ast.Pow) and (abs(right) > 100 or abs(left) > 1e6):
                raise ToolError("Number too large.")
            result = _OPS[type(node.op)](left, right)
            if abs(result) > 1e100:
                raise ToolError("Number too large.")
            return result
        raise ToolError("Only arithmetic is allowed.")

    if len(expression) > 200:
        raise ToolError("Expression too long.")
    try:
        return walk(ast.parse(expression, mode="eval").body)
    except (SyntaxError, ZeroDivisionError, OverflowError, TypeError) as exc:
        raise ToolError(f"Invalid expression: {type(exc).__name__}") from exc
