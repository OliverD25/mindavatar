import hashlib
import json
import re
import unicodedata
from datetime import date, datetime
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from mindavatar.core.commands import CommandRefused
from mindavatar.core.mindfile.models import DatePrecision, SourceMeta
from mindavatar.core.settings import Settings
from mindavatar.core.sources import AddOutcome, add_sources, require_avatar
from mindavatar.readers.books.epub import EpubError, read_epub
from mindavatar.readers.books.passages import Passage, cut_passages

MAX_SLUG = 60
_DATE = re.compile(r"^(\d{4})(?:-(\d{2})(?:-(\d{2}))?)?$")


class BookInfo(BaseModel):
    model_config = ConfigDict(extra="forbid")

    book_id: str
    title: str
    author: str
    date: str
    path: str
    sha256: str
    passage_count: int


class BookOutcome(BaseModel):
    info: BookInfo
    status: str
    folder: Path
    source: AddOutcome | None = None


def book_id_for(title: str) -> str:
    ascii_title = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_title.lower()).strip("-")[:MAX_SLUG].strip("-")
    if not slug:
        raise CommandRefused(
            f"the title '{title}' has no letters or digits for a book id",
            hint="give a title with Latin letters or digits",
        )
    return f"book-{slug}"


def parse_book_date(text: str) -> tuple[date, DatePrecision]:
    match = _DATE.match(text.strip())
    if not match:
        raise CommandRefused(f"'{text}' is not a date", hint="use YYYY-MM-DD, YYYY-MM or YYYY")
    year, month, day = match.groups()
    precision: DatePrecision = "day" if day else "month" if month else "year"
    try:
        return date(int(year), int(month or 1), int(day or 1)), precision
    except ValueError as error:
        raise CommandRefused(f"'{text}' is not a real date", hint=str(error)) from error


def books_dir(settings: Settings, avatar_id: str) -> Path:
    return settings.library_dir / avatar_id / "books"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def add_book(
    avatar_id: str,
    path: Path,
    title: str,
    author: str,
    when: str,
    language: str,
    settings: Settings,
    dry_run: bool,
    now: datetime,
) -> BookOutcome:
    require_avatar(avatar_id, settings)
    if not path.is_file():
        raise CommandRefused(f"no file at {path}", hint="give the path of an .epub file")
    book_id = book_id_for(title)
    day, precision = parse_book_date(when)
    sha = _sha256(path)
    folder = books_dir(settings, avatar_id) / book_id
    info_path = folder / "book.json"
    if info_path.is_file():
        known = BookInfo.model_validate_json(info_path.read_text(encoding="utf-8"))
        if known.sha256 != sha:
            raise CommandRefused(
                f"book '{book_id}' already exists from a different file",
                hint="use another title, or remove that book folder by hand",
            )
        return BookOutcome(info=known, status="unchanged", folder=folder)
    try:
        chapters = read_epub(str(path))
    except EpubError as error:
        raise CommandRefused(str(error), hint=error.hint) from error
    passages: list[Passage] = cut_passages(book_id, chapters)
    info = BookInfo(
        book_id=book_id,
        title=title,
        author=author,
        date=day.isoformat(),
        path=str(path.resolve()),
        sha256=sha,
        passage_count=len(passages),
    )
    # file name only: a local path must never reach the shared sources.jsonl
    meta = SourceMeta.model_validate(
        {
            "id": book_id,
            "kind": "book",
            "role": "about",
            "title": title,
            "url": f"file:{path.name}",
            "date": day,
            "date_precision": precision,
            "talk_kind": "written",
            "language": language,
            "rights": "copyrighted",
            "state": "fetched",
            "method": "text",
            "fetched_at": now,
        }
    )
    source = add_sources(avatar_id, [meta], settings, dry_run)
    if source.refused:
        raise CommandRefused(
            f"book '{book_id}' was not added: {source.refused[0].reason}",
            hint="run 'mindavatar source list' to see what the avatar already has",
        )
    if not dry_run:
        lines = [json.dumps(p.model_dump(), ensure_ascii=False) + "\n" for p in passages]
        _write(folder / "passages.jsonl", "".join(lines))
        _write(info_path, json.dumps(info.model_dump(), ensure_ascii=False, indent=2) + "\n")
    return BookOutcome(info=info, status="added", folder=folder, source=source)


def list_books(avatar_id: str, settings: Settings) -> list[BookInfo]:
    require_avatar(avatar_id, settings)
    root = books_dir(settings, avatar_id)
    if not root.is_dir():
        return []
    books: list[BookInfo] = []
    for child in sorted(p for p in root.iterdir() if p.is_dir()):
        path = child / "book.json"
        try:
            books.append(BookInfo.model_validate_json(path.read_text(encoding="utf-8")))
        except (OSError, ValueError) as error:
            raise CommandRefused(
                f"{path}: cannot be read as a book ({error})", hint="fix or remove that folder"
            ) from error
    return books
