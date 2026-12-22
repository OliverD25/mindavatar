import re
from dataclasses import dataclass, field
from typing import Literal

from mindavatar.core.mindfile import TranscriptPiece

PIECE_WORDS = 80  # a piece is a few sentences, so a statement can be cut near 150 words

_TOKEN = r"[A-Z][A-Za-z.'\u2019-]*"
_NAME = rf"{_TOKEN}(?: {_TOKEN}){{0,4}}"
_DASH = re.compile(rf"^(?P<name>{_NAME}) +(?:--|\u2013|\u2014|-) +(?P<title>[^.]{{0,160}})$")
_COLON = re.compile(rf"^(?P<name>{_NAME})(?:, [^:]{{1,100}})?: *(?P<text>.*)$")
_STAGE = re.compile(r"\[[^\]]*\]")
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")
_HEADINGS = {
    "prepared remarks",
    "question-and-answer session",
    "questions and answers",
    "q&a",
    "call participants",
    "contents",
}
# a line that starts the page's footer: the last turn stops before it
_STOPS = (
    "call participants",
    "more nvda analysis",
    "more nvidia analysis",
    "should you invest",
    "motley fool",
    "stock market today",
    "this article is a transcript",
    "all rights reserved",
    "copyright",
    "disclosure:",
    "terms of use",
)


@dataclass
class Turn:
    speaker: str
    paragraphs: list[str] = field(default_factory=list)


def _norm(name: str) -> list[str]:
    return [t for t in re.sub(r"[^a-z0-9 ]", " ", name.lower()).split() if t]


def is_person(speaker: str, person_name: str, aliases: tuple[str, ...] = ()) -> bool:
    """True when the speaker has every word of the name, or of one of its other spellings."""
    heard = _norm(speaker)
    return any(
        bool(wanted) and all(t in heard for t in wanted)
        for wanted in (_norm(n) for n in (person_name, *aliases))
    )


def _speaker_line(line: str, known: set[str]) -> tuple[str, str] | None:
    """(speaker, rest of the line) when the line opens a turn."""
    if line.lower().rstrip(":") in _HEADINGS:
        return None
    dashed = _DASH.match(line)
    if dashed and len(dashed.group("title").split()) <= 18:
        return dashed.group("name"), ""
    coloned = _COLON.match(line)
    if coloned:
        name = coloned.group("name")
        if len(name.split()) >= 2 or name.lower() == "operator" or name in known:
            return name, coloned.group("text")
    if line in known or line.lower() == "operator":
        return line, ""
    return None


def _known_names(lines: list[str], person_name: str) -> set[str]:
    known: set[str] = set()
    for line in lines:
        dashed = _DASH.match(line)
        if dashed and len(dashed.group("title").split()) <= 18:
            known.add(dashed.group("name"))
    known.add(person_name)
    return known


def split_turns(text: str, person_name: str, aliases: tuple[str, ...] = ()) -> list[Turn]:
    lines = text.split("\n")
    known = _known_names(lines, person_name)
    # a page opens with a summary and a list of participants: start at the first line
    # where the operator or the person speaks
    for index, line in enumerate(lines):
        opened = _speaker_line(line, known)
        if opened is not None and (
            opened[0].lower() == "operator" or is_person(opened[0], person_name, aliases)
        ):
            lines = lines[index:]
            break
    turns: list[Turn] = []
    for line in lines:
        lowered = line.lower()
        if any(lowered.startswith(stop) for stop in _STOPS):
            if turns:
                break
            continue
        opened = _speaker_line(line, known)
        if opened is not None:
            turns.append(Turn(opened[0]))
            if opened[1]:
                turns[-1].paragraphs.append(opened[1])
        elif turns and lowered.rstrip(":") not in _HEADINGS:
            turns[-1].paragraphs.append(line)
    return turns


def _chunks(paragraph: str) -> list[str]:
    sentences = _SENTENCE_END.split(paragraph)
    chunks: list[str] = []
    current: list[str] = []
    size = 0
    for sentence in sentences:
        words = len(sentence.split())
        if current and size + words > PIECE_WORDS:
            chunks.append(" ".join(current))
            current, size = [], 0
        current.append(sentence)
        size += words
    if current:
        chunks.append(" ".join(current))
    return chunks


def turns_to_pieces(
    turns: list[Turn], person_name: str, aliases: tuple[str, ...] = ()
) -> list[TranscriptPiece]:
    """One piece per few sentences. There are no times: start_s and end_s hold the piece number."""
    pieces: list[TranscriptPiece] = []
    for turn in turns:
        mark: Literal["person", "other"] = (
            "person" if is_person(turn.speaker, person_name, aliases) else "other"
        )
        for paragraph in turn.paragraphs:
            text = " ".join(_STAGE.sub(" ", paragraph).split())
            if not any(c.isalnum() for c in text):
                continue
            for chunk in _chunks(text):
                number = float(len(pieces) + 1)
                pieces.append(
                    TranscriptPiece(start_s=number, end_s=number, text=chunk, speaker=mark)
                )
    return pieces
