import json
import time
import urllib.error
import urllib.request
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urlparse

from pydantic import BaseModel

from mindavatar.core.audit import format_time
from mindavatar.core.commands import CommandRefused
from mindavatar.core.mindfile import SourceMeta, TranscriptPiece
from mindavatar.core.settings import Settings
from mindavatar.core.sources import add_sources, read_library_sources, require_avatar, url_key
from mindavatar.core.speakers import SpeakersFile, sha256_text, source_folder, write_text
from mindavatar.core.transcript_quality import check_quality
from mindavatar.readers.calls.page import find_call_date, read_page
from mindavatar.readers.calls.turns import split_turns, turns_to_pieces

USER_AGENT = "mindavatar-reader/0.1 (a research tool reading public transcripts; polite pace)"
MAX_BYTES = 5_000_000
TIMEOUT_S = 30
DEFAULT_PAUSE_S = 2.0
BATCH_ID = "calls-by-speaker-name"
MAX_TITLE = 200


class CallResult(BaseModel):
    input: str
    status: str  # added | unchanged | skipped
    reason: str | None = None
    source_id: str | None = None
    date: str | None = None
    date_from: str | None = None
    pieces: int = 0
    person_pieces: int = 0
    person_words: int = 0


def fetch_text(url: str) -> str:
    """A plain GET: no login, no cookies, no key."""
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})  # noqa: S310
    with urllib.request.urlopen(request, timeout=TIMEOUT_S) as response:  # noqa: S310
        body: bytes = response.read(MAX_BYTES + 1)
        charset = response.headers.get_content_charset() or "utf-8"
    if len(body) > MAX_BYTES:
        raise ValueError("the page is larger than 5 MB")
    return body.decode(charset, errors="replace")


def read_inputs(urls: list[str], list_file: str | None) -> list[str]:
    items = [u.strip() for u in urls if u.strip()]
    if list_file:
        path = Path(list_file)
        if not path.is_file():
            raise CommandRefused(f"no list file at {path}", hint="give a text file, one per line")
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                items.append(line)
    unique = list(dict.fromkeys(items))
    if not unique:
        raise CommandRefused(
            "no transcript pages or files were given", hint="use --url or --list FILE"
        )
    return unique


def is_web(item: str) -> bool:
    return urlparse(item).scheme in ("http", "https")


def load_item(item: str) -> str:
    if is_web(item):
        return fetch_text(item)
    path = Path(item)
    if not path.is_file():
        raise FileNotFoundError(f"no file at {path}")
    return path.read_text(encoding="utf-8", errors="replace")


def split_item(item: str) -> tuple[str, str | None]:
    """(where to read, the public address of the page). A local file is written 'path|address'."""
    if is_web(item):
        return item, item
    where, _, address = item.partition("|")
    address = address.strip()
    return where.strip(), address if is_web(address) else None


def _title(page_title: str, person: str, when: date) -> str:
    head = page_title.split("|")[0].strip()
    return (head or f"{person} earnings call, {when.isoformat()}")[:MAX_TITLE]


def free_id(base: str, taken: set[str]) -> str:
    candidate, n = base, 1
    while candidate in taken:
        n += 1
        candidate = f"{base}-{n}"
    return candidate


def speakers_file(
    source_id: str,
    pieces: list[TranscriptPiece],
    text: str,
    now: datetime,
    batch_id: str = BATCH_ID,
) -> str:
    words: dict[str, float] = {"person": 0.0, "other": 0.0, "unsure": 0.0}
    for p in pieces:
        words[p.speaker] += len(p.text.split())
    total = sum(words.values()) or 1.0
    saved = SpeakersFile(
        source_id=source_id,
        batch_id=batch_id,
        transcript_sha256_before=sha256_text(text),
        transcript_sha256_after=sha256_text(text),
        pieces=len(pieces),
        chunks=1,
        chunk_problems={},
        seconds=words,  # words, not seconds: a written transcript has no times
        share={k: round(v / total, 4) for k, v in words.items()},
        marked_at=format_time(now),
    )
    return json.dumps(saved.model_dump(mode="json"), ensure_ascii=False, indent=2) + "\n"


def read_call(
    raw: str, url: str, person_name: str, aliases: tuple[str, ...]
) -> tuple[date, str, list[TranscriptPiece], str] | str:
    """(date, where the date came from, pieces, page title), or why the page gives nothing."""
    page = read_page(raw)
    found = find_call_date(page, url)
    if found is None:
        return "no call date found on the page"
    when, date_from = found
    pieces = turns_to_pieces(split_turns(page.text, person_name, aliases), person_name, aliases)
    return when, date_from, pieces, page.title


def write_text_source(
    settings: Settings,
    avatar_id: str,
    source_id: str,
    raw: str,
    pieces: list[TranscriptPiece],
    now: datetime,
    batch_id: str = BATCH_ID,
) -> None:
    """The page, its transcript and the speaker record of a source read from text."""
    folder = source_folder(settings, avatar_id, source_id)
    text = "".join(json.dumps(p.model_dump(), ensure_ascii=False) + "\n" for p in pieces)
    write_text(folder / "page.raw", raw)
    write_text(folder / "transcript.jsonl", text)
    record = speakers_file(source_id, pieces, text, now, batch_id)
    write_text(folder / "speakers.json", record)


def add_calls(
    avatar_id: str,
    items: list[str],
    person_name: str,
    aliases: tuple[str, ...],
    language: str,
    settings: Settings,
    *,
    dry_run: bool,
    pause_s: float,
    now: datetime,
) -> list[CallResult]:
    require_avatar(avatar_id, settings)
    metas = read_library_sources(avatar_id, settings)
    by_url = {url_key(m.url): m.id for m in metas.values()}
    taken = set(metas)
    results: list[CallResult] = []
    stopped = False
    for number, item in enumerate(items):
        if number and is_web(item.partition("|")[0].strip()) and pause_s > 0:
            time.sleep(pause_s)
        where, url = split_item(item)
        if url is None:
            results.append(
                CallResult(
                    input=item,
                    status="skipped",
                    reason="a local file needs the address of its page: write path|https://...",
                )
            )
            continue
        owner = by_url.get(url_key(url))
        if owner is not None:
            results.append(
                CallResult(input=item, status="unchanged", source_id=owner, reason="already added")
            )
            continue
        try:
            raw = load_item(where)
        except (OSError, ValueError, urllib.error.URLError) as error:
            results.append(CallResult(input=item, status="skipped", reason=f"not read: {error}"))
            if isinstance(error, urllib.error.HTTPError) and error.code == 429:
                stopped = True  # the site asks us to slow down: stop, do not hammer it
                break
            continue
        read = read_call(raw, url, person_name, aliases)
        if isinstance(read, str):
            results.append(CallResult(input=item, status="skipped", reason=read))
            continue
        when, date_from, pieces, page_title = read
        mine = [p for p in pieces if p.speaker == "person"]
        if not mine:
            results.append(
                CallResult(
                    input=item,
                    status="skipped",
                    reason=f"no turns of {person_name} found",
                    date=when.isoformat(),
                    pieces=len(pieces),
                )
            )
            continue
        source_id = free_id(f"call-{when.isoformat()}", taken)
        result = CallResult(
            input=item,
            status="added",
            source_id=source_id,
            date=when.isoformat(),
            date_from=date_from,
            pieces=len(pieces),
            person_pieces=len(mine),
            person_words=sum(len(p.text.split()) for p in mine),
        )
        taken.add(source_id)
        by_url[url_key(url)] = source_id
        results.append(result)
        if dry_run:
            continue
        meta = SourceMeta.model_validate(
            {
                "id": source_id,
                "kind": "earnings-call",
                "role": "own-words",
                "title": _title(page_title, person_name, when),
                "url": url,
                "date": when,
                "date_precision": "day",
                "publisher": urlparse(url).hostname,
                "talk_kind": "call",
                "language": language,
                "rights": "copyrighted",
                "state": "fetched",
                "method": "text",
                "fetched_at": now,
            }
        )
        outcome = add_sources(avatar_id, [meta], settings, dry_run=False)
        if outcome.refused:
            result.status, result.reason = "skipped", outcome.refused[0].reason
            continue
        write_text_source(settings, avatar_id, source_id, raw, pieces, now)
        check_quality(avatar_id, settings, source_id=source_id, dry_run=False, now=now)
    if stopped:
        done = {r.input for r in results}
        results += [
            CallResult(
                input=i, status="skipped", reason="not tried: the site said too many requests"
            )
            for i in items
            if i not in done
        ]
    return results
