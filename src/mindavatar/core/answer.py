import re
from collections.abc import Iterable, Mapping
from typing import Any
from urllib.parse import parse_qs, urlparse

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from mindavatar.core.label import LABEL

NO_SOURCE_LINE = "I have no source on this."
SAID_HEADING = "What they said"
READING_HEADING = "My reading of what they would say (a guess, not their words)"

_MIN_QUOTE_WORDS = 3
_QUOTED_RE = re.compile(r'"([^"]*)"|\u201c([^\u201d]*)\u201d')
_YOUTUBE_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com"}


class _Record(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SourceRef(_Record):
    source_id: str
    url: str
    title: str
    date: str
    seconds: int | None = None

    def link(self) -> str:
        if self.seconds is None or not _is_youtube(self.url):
            return self.url
        base, _, fragment = self.url.partition("#")
        joiner = "&" if "?" in base else "?"
        link = f"{base}{joiner}t={self.seconds}s"
        return f"{link}#{fragment}" if fragment else link


def _is_youtube(url: str) -> bool:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if host == "youtu.be":
        return bool(parsed.path.strip("/"))
    if host in _YOUTUBE_HOSTS:
        return parsed.path == "/watch" and "v" in parse_qs(parsed.query)
    return False


class SaidPoint(_Record):
    text: str
    quotes: list[str] = []
    refs: list[SourceRef] = Field(min_length=1)


class Reading(_Record):
    text: str
    basis: list[SaidPoint] = []


class Answer(_Record):
    avatar_id: str
    avatar_name: str
    question: str
    as_of: int | None = None
    said: list[SaidPoint] = []
    reading: Reading | None = None
    no_source: bool = False
    label: str = LABEL

    @field_validator("label")
    @classmethod
    def _label_is_fixed(cls, value: str) -> str:
        if value != LABEL:
            raise ValueError(f"label must be exactly: {LABEL}")
        return value

    @model_validator(mode="after")
    def _said_matches_no_source(self) -> "Answer":
        if not self.said and not self.no_source:
            raise ValueError("an answer with nothing said must have no_source true")
        if self.said and self.no_source:
            raise ValueError("an answer with points said must have no_source false")
        return self


class UnbackedQuoteError(ValueError):
    def __init__(self, pieces: list[str]) -> None:
        self.pieces = pieces
        listed = "; ".join(repr(p) for p in pieces)
        super().__init__(f"quoted text is not the person's exact words: {listed}")


def _collapse(text: str) -> str:
    return " ".join(text.split())


def _all_points(answer: Answer) -> list[SaidPoint]:
    points = list(answer.said)
    if answer.reading is not None:
        points.extend(answer.reading.basis)
    return points


def find_unbacked_quotes(answer: Answer, known_texts: Iterable[str]) -> list[str]:
    known = [_collapse(t) for t in known_texts]

    def backed(piece: str) -> bool:
        needle = _collapse(piece)
        return any(needle in text for text in known)

    candidates: list[str] = []
    texts: list[str] = []
    for point in _all_points(answer):
        candidates.extend(point.quotes)
        texts.append(point.text)
    if answer.reading is not None:
        texts.append(answer.reading.text)
    for text in texts:
        for match in _QUOTED_RE.finditer(text):
            piece = match.group(1) if match.group(1) is not None else match.group(2)
            if len(piece.split()) >= _MIN_QUOTE_WORDS:
                candidates.append(piece)
    return [piece for piece in candidates if not backed(piece)]


def require_backed_quotes(answer: Answer, known_texts: Iterable[str]) -> None:
    bad = find_unbacked_quotes(answer, known_texts)
    if bad:
        raise UnbackedQuoteError(bad)


class AboutSourceError(ValueError):
    def __init__(self, source_ids: list[str]) -> None:
        self.source_ids = source_ids
        super().__init__(
            "points under 'What they said' cite sources that are not the person's own words "
            f"(role 'about', for example a book written by someone else): {', '.join(source_ids)}"
        )


def find_about_sources(answer: Answer, roles: Mapping[str, str]) -> list[str]:
    """Source ids cited by a said point (or a reading's basis) whose role is not own-words.

    An id missing from roles counts as not own-words: unknown never passes.
    """
    bad: list[str] = []
    for point in _all_points(answer):
        for ref in point.refs:
            if roles.get(ref.source_id) != "own-words" and ref.source_id not in bad:
                bad.append(ref.source_id)
    return bad


def require_own_words_sources(answer: Answer, roles: Mapping[str, str]) -> None:
    bad = find_about_sources(answer, roles)
    if bad:
        raise AboutSourceError(bad)


def to_json_dict(answer: Answer) -> dict[str, Any]:
    data = answer.model_dump(mode="json")
    data["label"] = LABEL
    return data


def _render_point(point: SaidPoint) -> list[str]:
    lines = [f"- {point.text}"]
    lines.extend(f'  "{quote}"' for quote in point.quotes)
    lines.extend(f"  Source: {ref.title} ({ref.date}) {ref.link()}" for ref in point.refs)
    return lines


def render_text(answer: Answer) -> str:
    # The constant, not answer.label: model_copy(update=...) skips validation.
    lines = [LABEL, "", f"Question: {answer.question}"]
    if answer.as_of is not None:
        lines.append(f"As of {answer.as_of}.")
    lines.extend(["", SAID_HEADING])
    if answer.said:
        for point in answer.said:
            lines.extend(_render_point(point))
    else:
        lines.append(NO_SOURCE_LINE)
    if answer.reading is not None:
        lines.extend(["", READING_HEADING, answer.reading.text])
        for point in answer.reading.basis:
            lines.extend(_render_point(point))
    lines.extend(["", LABEL])
    return "\n".join(lines)
