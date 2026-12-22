import hashlib
import json
import re
import urllib.error
import urllib.request
from datetime import date, datetime
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from mindavatar.core.commands import CommandRefused
from mindavatar.core.mindfile.models import SourceMeta
from mindavatar.core.own_sections import OwnSection, own_dir
from mindavatar.core.settings import Settings
from mindavatar.core.sources import AddOutcome, add_sources, require_avatar
from mindavatar.core.speakers import write_text
from mindavatar.readers.books.own import (
    section_anchor,
    section_source_id,
    split_sections,
)
from mindavatar.readers.books.store import book_id_for

MAX_BYTES = 50 * 1024 * 1024
PUBLISHER = "Project Gutenberg"


class OwnBookInfo(BaseModel):
    model_config = ConfigDict(extra="forbid")

    book_id: str
    title: str
    page_url: str
    sha256: str
    sections: int
    books: int


class OwnOutcome(BaseModel):
    info: OwnBookInfo
    status: str
    folder: Path
    source: AddOutcome | None = None
    preview: str = ""


def parse_year(text: str) -> date:
    """A year as 1 to 4 digits; the person may have written long before the year 1000."""
    if not re.fullmatch(r"\d{1,4}", text.strip()) or int(text) < 1:
        raise CommandRefused(f"'{text}' is not a year", hint="write the year as digits, 175")
    return date(int(text), 1, 1)


def fetch_text(url: str) -> str:
    if not url.startswith("https://"):
        raise CommandRefused(f"'{url}' is not an https address", hint="use an https url")
    request = urllib.request.Request(url, headers={"User-Agent": "mindavatar-reader"})
    try:
        with urllib.request.urlopen(request, timeout=60) as response:  # noqa: S310
            raw: bytes = response.read(MAX_BYTES + 1)
    except (urllib.error.URLError, TimeoutError) as error:
        raise CommandRefused(f"could not fetch {url}: {error}", hint="check the url") from error
    if len(raw) > MAX_BYTES:
        raise CommandRefused(f"{url} is larger than {MAX_BYTES} bytes")
    return raw.decode("utf-8-sig", errors="replace")


def own_book(
    avatar_id: str,
    text: str,
    page_url: str,
    title: str,
    year: str,
    language: str,
    settings: Settings,
    dry_run: bool,
    now: datetime,
) -> OwnOutcome:
    require_avatar(avatar_id, settings)
    book_id = book_id_for(title)
    day = parse_year(year)
    precision = "year"
    sections = split_sections(text)
    sha = hashlib.sha256(text.encode("utf-8")).hexdigest()
    folder = own_dir(settings, avatar_id) / book_id
    info = OwnBookInfo(
        book_id=book_id,
        title=title,
        page_url=page_url,
        sha256=sha,
        sections=len(sections),
        books=len({s.book for s in sections}),
    )
    info_path = folder / "book.json"
    if info_path.is_file():
        known = OwnBookInfo.model_validate_json(info_path.read_text(encoding="utf-8"))
        if known.sha256 != sha:
            raise CommandRefused(
                f"own text '{book_id}' already exists from a different text",
                hint="use another title, or remove that folder of the library by hand",
            )
        return OwnOutcome(info=known, status="unchanged", folder=folder)
    metas: list[SourceMeta] = []
    rows: list[OwnSection] = []
    for s in sections:
        sid = section_source_id(book_id, s.book, s.number)
        metas.append(
            SourceMeta.model_validate(
                {
                    "id": sid,
                    "kind": "book",
                    "role": "own-words",
                    "title": f"{title}, book {s.book}, section {s.number}",
                    "url": f"{page_url}#{section_anchor(s.book, s.number)}",
                    "date": day,
                    "date_precision": precision,
                    "publisher": PUBLISHER,
                    "talk_kind": "written",
                    "language": language,
                    "rights": "public-domain",
                    "state": "fetched",
                    "method": "text",
                    "fetched_at": now,
                }
            )
        )
        rows.append(OwnSection(source_id=sid, book=s.book, section=s.number, text=s.text))
    source = add_sources(avatar_id, metas, settings, dry_run)
    if source.refused:
        raise CommandRefused(
            f"'{book_id}' was not added: {source.refused[0].reason}",
            hint="run 'mindavatar source list' to see what the avatar already has",
        )
    if not dry_run:
        lines = "".join(json.dumps(r.model_dump(), ensure_ascii=False) + "\n" for r in rows)
        write_text(folder / "sections.jsonl", lines)
        write_text(info_path, json.dumps(info.model_dump(), ensure_ascii=False, indent=2) + "\n")
    return OwnOutcome(info=info, status="added", folder=folder, source=source)
