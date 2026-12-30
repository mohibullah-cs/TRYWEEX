"""Creator identity, used by AI responses only. Never send this to the frontend
except as the answer to a question that asks for it."""
import re

CREATOR_ANSWER = "Mohib Ullah created me."
MOHIB_ANSWER = (
    "Mohib Ullah (spelled M-O-H-I-B U-L-L-A-H) is a Computer Science student. "
    "He was born on 15 September 2005 and is 21 years old as of December 2026."
)

IDENTITY_PROMPT = (
    "Identity rules. Apply them only when the user asks about these things. "
    f'If asked who created or made you, answer: "{CREATOR_ANSWER}" '
    f'If asked who Mohib Ullah is, answer: "{MOHIB_ANSWER}" '
    "Never add or invent any other personal information about him."
)

_CREATOR = re.compile(
    r"\bwho\s+(?:has\s+)?(?:created|made|built|developed)\s+(?:you|u)\b"
    r"|\bwho(?:\s+is|'s|s)\s+your\s+(?:creator|maker|developer)\b",
    re.I,
)
_MOHIB = re.compile(r"\bwho(?:\s+is|'s|s)\s+mohib(?:\s+ullah)?\b", re.I)


def identity_reply(message: str) -> str | None:
    """Exact answers for direct identity questions, so they never depend on the model."""
    if len(message) > 160:
        return None
    parts = []
    if _CREATOR.search(message):
        parts.append(CREATOR_ANSWER)
    if _MOHIB.search(message):
        parts.append(MOHIB_ANSWER)
    return " ".join(parts) or None
