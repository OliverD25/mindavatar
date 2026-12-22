"""The sources of a recipe that are read from text: earnings calls, written pieces and
public-domain books by the person. YouTube is in rebuild.py.

A page is read again from its address with the reader of its kind. A public-domain book is
fetched once and split into the same sections. A book about the person is copyrighted and
is never fetched: its owner needs his own copy.
"""

import json
import re
import time
import urllib.error
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime

from mindavatar.core.commands import CommandRefused
from mindavatar.core.mindfile import SourceMeta, TranscriptPiece
from mindavatar.core.own_sections import OwnSection, own_dir
from mindavatar.core.recipe import Mark, speaker_at
from mindavatar.core.settings import Settings
from mindavatar.core.sources import read_library_sources, sort_key
from mindavatar.core.speakers import sha256_text, source_folder, write_text
from mindavatar.readers.books.own import section_source_id, split_sections
from mindavatar.readers.books.own_store import OwnBookInfo
from mindavatar.readers.calls.call_commands import person_name_of
from mindavatar.readers.calls.store import read_call, write_text_source
from mindavatar.readers.written.store import read_written

Range = tuple[float, float, Mark]
Fetch = Callable[[str], str]
RECIPE_BATCH = "recipe"  # the batch_id of marks that came from speakers.jsonl, not a worker
_SECTION_ID = re.compile(r"^(?P<book>.+)-b\d+s\d+$")
_GUTENBERG_PAGE = re.compile(r"^https://www\.gutenberg\.org/ebooks/(\d+)$")


@dataclass
class TextOutcome:
    calls: int = 0
    written: int = 0
    book_sections: int = 0
    needs_own_copy: list[str] = field(default_factory=list)
    not_read: dict[str, str] = field(default_factory=dict)
    stopped: bool = False


def _with_ranges(pieces: list[TranscriptPiece], ranges: list[Range]) -> list[TranscriptPiece]:
    """The recipe's marks win over the reader's: they came from the original build."""
    return [
        p.model_copy(
            update={
                "speaker": speaker_at(ranges, (p.start_s + p.end_s) / 2),
                "speaker_confidence": None,
            }
        )
        for p in pieces
    ]


def _mark_fetched(avatar_id: str, meta: SourceMeta, settings: Settings, now: datetime) -> None:
    changed = SourceMeta.model_validate(
        meta.model_dump() | {"state": "fetched", "method": "text", "fetched_at": now}
    )
    text = json.dumps(changed.model_dump(mode="json", exclude_none=True), ensure_ascii=False)
    write_text(source_folder(settings, avatar_id, meta.id) / "meta.json", text + "\n")


def gutenberg_text_url(page_url: str) -> str | None:
    match = _GUTENBERG_PAGE.match(page_url)
    if match is None:
        return None
    number = match.group(1)
    return f"https://www.gutenberg.org/cache/epub/{number}/pg{number}.txt"


def _read_page(
    meta: SourceMeta, raw: str, person: str, ranges: dict[str, list[Range]]
) -> list[TranscriptPiece] | str:
    if meta.kind == "earnings-call":
        read = read_call(raw, meta.url, person, ())
        pieces = read if isinstance(read, str) else read[2]
    else:
        found = read_written(raw, meta.url, person, ())
        pieces = found if isinstance(found, str) else found[2]
    if isinstance(pieces, str):
        return pieces
    if not pieces:
        return "the page gave no text"
    return _with_ranges(pieces, ranges[meta.id]) if meta.id in ranges else pieces


def _own_book(
    avatar_id: str,
    page_url: str,
    metas: list[SourceMeta],
    settings: Settings,
    fetch: Fetch,
    now: datetime,
    out: TextOutcome,
) -> None:
    match = _SECTION_ID.match(metas[0].id)
    text_url = gutenberg_text_url(page_url)
    if match is None or text_url is None:
        for m in metas:
            out.not_read[m.id] = "not a Project Gutenberg book in sections"
        return
    book_id = match.group("book")
    text = fetch(text_url).lstrip("\ufeff")
    wanted = {m.id: m for m in metas}
    rows: list[OwnSection] = []
    for s in split_sections(text):
        sid = section_source_id(book_id, s.book, s.number)
        if sid in wanted:
            rows.append(OwnSection(source_id=sid, book=s.book, section=s.number, text=s.text))
    folder = own_dir(settings, avatar_id) / book_id
    lines = "".join(json.dumps(r.model_dump(), ensure_ascii=False) + "\n" for r in rows)
    write_text(folder / "sections.jsonl", lines)
    title = metas[0].title.split(", book ")[0]
    info = OwnBookInfo(
        book_id=book_id,
        title=title,
        page_url=page_url,
        sha256=sha256_text(text),
        sections=len(rows),
        books=len({r.book for r in rows}),
    )
    write_text(folder / "book.json", json.dumps(info.model_dump(), indent=2) + "\n")
    found = {r.source_id for r in rows}
    for sid, meta in wanted.items():
        if sid in found:
            _mark_fetched(avatar_id, meta, settings, now)
        else:
            out.not_read[sid] = "section not found in the fetched text"
    out.book_sections += len(rows)


def fetch_text_sources(
    avatar_id: str,
    settings: Settings,
    ranges: dict[str, list[Range]],
    fetch: Fetch,
    *,
    pause_s: float,
    now: datetime,
) -> TextOutcome:
    out = TextOutcome()
    metas = sorted(read_library_sources(avatar_id, settings).values(), key=sort_key)
    waiting = [m for m in metas if m.kind != "youtube" and m.state == "accepted"]
    books: dict[str, list[SourceMeta]] = {}
    pages: list[SourceMeta] = []
    for meta in waiting:
        if meta.kind == "book" and meta.role == "own-words" and meta.rights == "public-domain":
            books.setdefault(meta.url.split("#")[0], []).append(meta)
        elif meta.kind in ("earnings-call", "article"):
            pages.append(meta)
        else:
            out.needs_own_copy.append(meta.id)
    person = person_name_of(avatar_id, None, settings) if pages else ""
    first = True
    for meta in pages:
        if not first and pause_s > 0:
            time.sleep(pause_s)
        first = False
        try:
            raw = fetch(meta.url)
        except urllib.error.HTTPError as error:
            out.not_read[meta.id] = f"not read: {error}"
            if error.code == 429:
                out.stopped = True  # the site asks us to slow down: stop, do not hammer it
                break
            continue
        except (OSError, ValueError, CommandRefused) as error:
            out.not_read[meta.id] = f"not read: {error}"
            continue
        pieces = _read_page(meta, raw, person, ranges)
        if isinstance(pieces, str):
            out.not_read[meta.id] = pieces
            continue
        batch = RECIPE_BATCH if meta.id in ranges else "by-speaker-name"
        write_text_source(settings, avatar_id, meta.id, raw, pieces, now, batch)
        _mark_fetched(avatar_id, meta, settings, now)
        if meta.kind == "earnings-call":
            out.calls += 1
        else:
            out.written += 1
    for page_url, group in sorted(books.items()):
        try:
            _own_book(avatar_id, page_url, group, settings, fetch, now, out)
        except (OSError, ValueError, CommandRefused, urllib.error.URLError) as error:
            for m in group:
                out.not_read[m.id] = f"not read: {error}"
    return out
