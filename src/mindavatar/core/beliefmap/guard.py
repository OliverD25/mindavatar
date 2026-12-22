import re
from collections.abc import Iterable

from mindavatar.core.mindfile import extract_citations

MAX_QUOTED_WORDS = 3
_QUOTED = re.compile(r'"([^"]*)"|\u201c([^\u201d]*)\u201d|\u00ab([^\u00bb]*)\u00bb')
_TOKEN_LIKE = re.compile(r"\[src:[^\]]*\]")


def has_long_quote(text: str) -> bool:
    """True when quotation marks hold more than three words: that looks like his words."""
    return any(
        len(" ".join(m.groups("")).split()) > MAX_QUOTED_WORDS for m in _QUOTED.finditer(text)
    )


def line_problem(line: str, allowed_sources: Iterable[str]) -> str | None:
    """Why a map line must be dropped, or None when it may stay."""
    if has_long_quote(line):
        return "quotation marks around more than 3 words"
    tokens = extract_citations(line)
    if not tokens:
        return "no valid citation token"
    if len(_TOKEN_LIKE.findall(line)) != len(tokens):
        return "a malformed citation token"
    allowed = set(allowed_sources)
    if any(t.source_id not in allowed for t in tokens):
        return "a citation to a source that is unknown, a book or an about source"
    return None


def clean_line(raw: str) -> str | None:
    """One bullet line, or None for a blank line or a heading, which are not claims."""
    text = raw.strip()
    if not text or text.startswith("#"):
        return None
    text = text.lstrip("-*\u2022").strip()
    return f"- {text}" if text else None
