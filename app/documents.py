"""Text extraction from uploaded documents. Files are processed in memory only."""
import io

from docx import Document
from pypdf import PdfReader

MAX_BYTES = 5 * 1024 * 1024
MAX_CHARS = 40_000


def extract_text(filename: str, data: bytes) -> tuple[str, bool]:
    """Return (text, truncated)."""
    if len(data) > MAX_BYTES:
        raise ValueError("Files must be 5 MB or smaller.")
    suffix = filename.lower().rsplit(".", 1)[-1]
    try:
        if suffix == "pdf":
            text = "\n".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(data)).pages[:100])
        elif suffix == "docx":
            doc = Document(io.BytesIO(data))
            cells = [c.text for t in doc.tables for r in t.rows for c in r.cells]
            text = "\n".join([p.text for p in doc.paragraphs] + cells)
        elif suffix in ("txt", "md", "csv", "json", "log", "eml"):
            text = data.decode("utf-8", "replace")
        else:
            raise ValueError("Supported files: PDF, DOCX, TXT, MD, CSV, JSON, LOG, EML.")
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError("The file could not be read. It may be damaged or encrypted.") from exc
    text = text.strip()
    if not text:
        raise ValueError("No readable text found. Scanned images are not supported.")
    return text[:MAX_CHARS], len(text) > MAX_CHARS
