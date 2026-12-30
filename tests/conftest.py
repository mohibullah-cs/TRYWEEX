import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.update({
    "ADMIN_TOKEN": "test-token", "LLM_API_KEY": "", "ALLOWED_HOSTS": "testserver",
    "DATABASE_PATH": str(Path(tempfile.mkdtemp()) / "test.db"),
    "SMTP_HOST": "", "SLACK_WEBHOOK_URL": "", "DISCORD_WEBHOOK_URL": "", "PUBLIC_BASE_URL": "",
})
