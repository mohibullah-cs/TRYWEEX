"""Knowledge base retrieval (RAG) using SQLite FTS5 keyword ranking (BM25).
No embedding model is used, so matching is lexical rather than semantic."""
import re

from . import db, llm

STOP = set("a an and are as at be by can do does for from how i in is it my of on or our the their this to was we what when where which who why will with you your".split())


def split(text: str, size: int = 900, overlap: int = 150) -> list[str]:
    text = re.sub(r"[ \t]+", " ", text).strip()
    chunks, start = [], 0
    while start < len(text):
        end = min(len(text), start + size)
        if end < len(text):
            cut = max(text.rfind("\n", start + size // 2, end), text.rfind(". ", start + size // 2, end))
            end = cut + 1 if cut > 0 else end
        chunks.append(text[start:end].strip())
        start = end if end >= len(text) else max(end - overlap, start + 1)
    return [c for c in chunks if c]


def add(title: str, content: str) -> dict:
    title, content = title.strip()[:200], content.strip()[:200_000]
    if not title or not content:
        raise ValueError("A title and some text are required.")
    doc_id = db.new_id()
    db.insert("documents", {"id": doc_id, "title": title, "content": content, "created_at": db.now()})
    for position, text in enumerate(split(content)):
        db.insert("chunks", {"doc_id": doc_id, "position": position, "text": f"{title}\n{text}"})
    return {"id": doc_id, "title": title}


def remove(doc_id: str) -> None:
    db.execute("DELETE FROM chunks WHERE doc_id=?", (doc_id,))
    db.execute("DELETE FROM documents WHERE id=?", (doc_id,))


def terms(word: str) -> list[str]:
    """The word itself, plus its stem so "deliveries" also finds "delivery"."""
    found = [f'"{word}"']
    if len(word) > 3 and word.isascii() and word.isalpha():
        for suffix in ("ies", "ing", "es", "ed", "s", "y"):
            stem = word[:-len(suffix)]
            if word.endswith(suffix) and len(stem) >= 3:
                found.append(f'"{stem}"*' if len(stem) >= 4 else f'"{stem}"')
                break
    return found


def search(query: str, limit: int = 5) -> list[dict]:
    words = [w for w in re.findall(r"\w+", query.lower()) if len(w) > 1 and w not in STOP][:20]
    if not words:
        return []
    match = " OR ".join(t for w in words for t in terms(w))
    return db.query("SELECT c.doc_id, d.title, c.text FROM chunks c JOIN documents d ON d.id=c.doc_id "
                    "WHERE chunks MATCH ? ORDER BY bm25(chunks) LIMIT ?", (match, limit))


def context(hits: list[dict]) -> str:
    return "\n\n".join(f"[{i}] {h['title']}\n<data>\n{h['text']}\n</data>" for i, h in enumerate(hits, 1))


async def answer(question: str) -> dict:
    hits = search(question)
    if not hits:
        return {"text": "Nothing in the knowledge base matches that question.", "sources": []}
    text = await llm.complete(
        "Answer only from the numbered sources and cite them like [1]. If they do not contain the answer, "
        f"say so. {llm.UNTRUSTED}", f"{context(hits)}\n\nQuestion: {question}")
    return {"text": text, "sources": [{"n": i, "id": h["doc_id"], "title": h["title"], "excerpt": h["text"][:240]}
                                      for i, h in enumerate(hits, 1)]}
