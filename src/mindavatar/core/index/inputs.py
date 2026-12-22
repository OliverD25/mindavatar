import json
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from mindavatar.core.commands import CommandRefused
from mindavatar.core.holdout import held_out_ids
from mindavatar.core.mindfile import Source
from mindavatar.core.settings import Settings


class StatementRow(BaseModel):
    id: str
    source_id: str
    date: str
    start_s: float | None
    text: str
    # The talk kind the statement itself carries, if the builder wrote one.
    talk_kind: str | None


class PassageRow(BaseModel):
    id: str
    book_id: str
    chapter: str
    position: int
    text: str
    book_title: str
    author: str
    date: str


def index_path(settings: Settings, avatar_id: str) -> Path:
    return settings.library_dir / avatar_id / "index.sqlite"


def _lines(path: Path) -> Iterator[tuple[int, dict[str, Any]]]:
    with path.open(encoding="utf-8") as handle:
        for number, line in enumerate(handle, start=1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except ValueError as error:
                raise CommandRefused(f"{path}:{number}: not valid JSON ({error})") from error
            if not isinstance(row, dict):
                raise CommandRefused(f"{path}:{number}: not a JSON object")
            yield number, row


def _iso(value: object, where: str) -> str:
    try:
        return date.fromisoformat(str(value)).isoformat()
    except ValueError as error:
        raise CommandRefused(f"{where}: '{value}' is not a date (YYYY-MM-DD)") from error


def held_out_source_ids(settings: Settings, avatar_id: str) -> set[str]:
    """Sources the avatar must never be built or tested from. No file means none."""
    return held_out_ids(avatar_id, settings)


def read_avatar_sources(settings: Settings, avatar_id: str) -> dict[str, Source]:
    path = settings.avatars_dir / avatar_id / "sources.jsonl"
    sources: dict[str, Source] = {}
    if path.is_file():
        for number, row in _lines(path):
            try:
                source = Source.model_validate(row)
            except ValueError as error:
                raise CommandRefused(f"{path}:{number}: not a source ({error})") from error
            sources[source.id] = source
    return sources


def read_statements(settings: Settings, avatar_id: str) -> list[StatementRow]:
    path = settings.library_dir / avatar_id / "statements.jsonl"
    if not path.is_file():
        return []
    rows: list[StatementRow] = []
    for number, row in _lines(path):
        where = f"{path}:{number}"
        try:
            rows.append(
                StatementRow(
                    id=row["id"],
                    source_id=row["source_id"],
                    date=_iso(row["date"], where),
                    start_s=row.get("start_s"),
                    text=row["text"],
                    talk_kind=row.get("talk_kind"),
                )
            )
        except (KeyError, ValueError) as error:
            raise CommandRefused(f"{where}: not a statement ({error})") from error
    return rows


def read_passages(settings: Settings, avatar_id: str) -> list[PassageRow]:
    root = settings.library_dir / avatar_id / "books"
    rows: list[PassageRow] = []
    if not root.is_dir():
        return rows
    for folder in sorted(p for p in root.iterdir() if p.is_dir()):
        info_path, passages_path = folder / "book.json", folder / "passages.jsonl"
        if not info_path.is_file() or not passages_path.is_file():
            continue
        try:
            info = json.loads(info_path.read_text(encoding="utf-8"))
            title, author, when = info["title"], info["author"], _iso(info["date"], str(info_path))
        except (ValueError, KeyError) as error:
            raise CommandRefused(f"{info_path}: cannot be read as a book ({error})") from error
        for number, row in _lines(passages_path):
            try:
                rows.append(
                    PassageRow(
                        id=row["id"],
                        book_id=row["book_id"],
                        chapter=str(row["chapter"]),
                        position=row["position"],
                        text=row["text"],
                        book_title=title,
                        author=author,
                        date=when,
                    )
                )
            except (KeyError, ValueError) as error:
                where = f"{passages_path}:{number}"
                raise CommandRefused(f"{where}: not a passage ({error})") from error
    return rows
