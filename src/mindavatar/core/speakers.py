import hashlib
import json
import os
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel, ValidationError

from mindavatar.core.commands import CommandRefused
from mindavatar.core.mindfile import MindFileError, TranscriptPiece, read_jsonl
from mindavatar.core.settings import Settings
from mindavatar.core.sources import read_library_sources

MAX_PIECES = 80
MAX_WORDS = 2200
CONTEXT_PIECES = 6
UNSURE_SHARE_LIMIT = 0.3
SPEAKERS_FILE = "speakers.json"
TRANSCRIPT_FILE = "transcript.jsonl"
MARKS = ("person", "other", "unsure")


@dataclass(frozen=True)
class Chunk:
    no: int  # starts at 1
    lo: int  # index of the first piece
    hi: int  # index after the last piece
    words: int
    context_lo: int  # the context_before pieces are lo - context_lo long


class SourceState(BaseModel):
    sha256: str
    chunks: int
    words: int


class SpeakersState(BaseModel):
    limit: int | None = None
    batch_id: str | None = None
    sources: dict[str, SourceState] = {}
    problems: dict[str, str] = {}
    last_step: str | None = None
    finished: bool = False


class SpeakersFile(BaseModel):
    source_id: str
    batch_id: str
    transcript_sha256_before: str
    transcript_sha256_after: str
    pieces: int
    chunks: int
    chunk_problems: dict[str, str]
    seconds: dict[str, float]
    share: dict[str, float]
    marked_at: str


def word_count(text: str) -> int:
    return len(text.split())


def make_chunks(pieces: Sequence[TranscriptPiece]) -> list[Chunk]:
    spans: list[tuple[int, int, int]] = []
    lo = words = 0
    for index, piece in enumerate(pieces):
        size = word_count(piece.text)
        if index > lo and (index - lo >= MAX_PIECES or words + size > MAX_WORDS):
            spans.append((lo, index, words))
            lo, words = index, 0
        words += size
    if pieces:
        spans.append((lo, len(pieces), words))
    chunks: list[Chunk] = []
    for number, (start, end, count) in enumerate(spans, start=1):
        before = spans[number - 2][0] if number > 1 else start
        chunks.append(Chunk(number, start, end, count, max(before, start - CONTEXT_PIECES)))
    return chunks


def speakers_dir(settings: Settings, avatar_id: str) -> Path:
    return settings.library_dir / avatar_id / "speakers"


def source_folder(settings: Settings, avatar_id: str, source_id: str) -> Path:
    return settings.library_dir / avatar_id / "sources" / source_id


def sha256_of(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    with temp.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
    os.replace(temp, path)


def read_pieces(path: Path) -> list[TranscriptPiece]:
    try:
        return read_jsonl(path, TranscriptPiece)
    except MindFileError as error:
        raise CommandRefused(str(error), hint="run 'mindavatar avatar verify'") from error


def read_speakers_file(folder: Path) -> SpeakersFile | None:
    try:
        return SpeakersFile.model_validate_json(
            (folder / SPEAKERS_FILE).read_text(encoding="utf-8")
        )
    except (OSError, ValidationError):
        return None


def is_marked(folder: Path, sha256: str) -> bool:
    """True when the transcript is the one a finished marking wrote."""
    saved = read_speakers_file(folder)
    return saved is not None and saved.transcript_sha256_after == sha256


def marked_transcript_text(rows: list[dict[str, object]]) -> str:
    return "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows)


def person_pieces(
    avatar_id: str, source_id: str, settings: Settings, *, min_confidence: float = 0.0
) -> list[TranscriptPiece]:
    """The pieces marked as the person's own words, with a confidence of at least min_confidence."""
    if source_id not in read_library_sources(avatar_id, settings):
        raise CommandRefused(
            f"no source '{source_id}' in the library of '{avatar_id}'",
            hint="run 'mindavatar source list' to see the sources",
        )
    path = source_folder(settings, avatar_id, source_id) / TRANSCRIPT_FILE
    if not path.is_file():
        raise CommandRefused(
            f"source '{source_id}' has no transcript", hint="fetch its transcript first"
        )
    return [
        p
        for p in read_pieces(path)
        if p.speaker == "person" and (p.speaker_confidence or 0.0) >= min_confidence
    ]
