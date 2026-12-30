"""Environment-based configuration. Secrets are only ever read here."""
import os
from pathlib import Path
from urllib.parse import urlparse

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def _env(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


def _csv(name: str) -> list[str]:
    return [p.strip() for p in _env(name).split(",") if p.strip()]


class Settings:
    def __init__(self) -> None:
        self.reload()

    def reload(self) -> None:
        self.admin_token = _env("ADMIN_TOKEN")
        self.rate_limit = int(_env("RATE_LIMIT_PER_MINUTE") or 600)
        self.llm_api_key = _env("LLM_API_KEY")
        self.llm_base_url = _env("LLM_BASE_URL", "https://openrouter.ai/api/v1").rstrip("/")
        self.llm_model = _env("LLM_MODEL", "openai/gpt-oss-20b")
        self.llm_timeout = float(_env("LLM_TIMEOUT_SECONDS", "60"))
        self.database_path = _env("DATABASE_PATH") or str(BASE_DIR / "data" / "tryweex.db")
        self.timezone = _env("SCHEDULER_TIMEZONE", "UTC")
        self.allowed_origins = _csv("ALLOWED_ORIGINS")
        render_host = _env("RENDER_EXTERNAL_HOSTNAME")
        self.allowed_hosts = _csv("ALLOWED_HOSTS") or (
            [] if render_host else ["localhost", "127.0.0.1"]
        )
        # Render's own address is always allowed, even when ALLOWED_HOSTS is set.
        if render_host and render_host not in self.allowed_hosts:
            self.allowed_hosts.append(render_host)
        self.public_base_url = (_env("PUBLIC_BASE_URL") or _env("RENDER_EXTERNAL_URL")).rstrip("/")
        self.agent_allowed_hosts = [h.lower() for h in _csv("AGENT_ALLOWED_HOSTS")]
        self.smtp_host = _env("SMTP_HOST")
        self.smtp_port = int(_env("SMTP_PORT", "587"))
        self.smtp_username = _env("SMTP_USERNAME")
        self.smtp_password = _env("SMTP_PASSWORD")
        self.smtp_from = _env("SMTP_FROM") or self.smtp_username
        self.google_client_id = _env("GOOGLE_CLIENT_ID")
        self.google_client_secret = _env("GOOGLE_CLIENT_SECRET")
        self.encryption_key = _env("ENCRYPTION_KEY")
        self.slack_webhook_url = _env("SLACK_WEBHOOK_URL")
        self.discord_webhook_url = _env("DISCORD_WEBHOOK_URL")

    @property
    def llm_host(self) -> str:
        return urlparse(self.llm_base_url).hostname or "unknown"

    @property
    def email_ready(self) -> bool:
        return bool(self.smtp_host and self.smtp_from)


settings = Settings()
