import time
import urllib.error
from datetime import date, datetime
from urllib.parse import urlparse

from mindavatar.core.mindfile import SourceMeta, TranscriptPiece
from mindavatar.core.settings import Settings
from mindavatar.core.sources import add_sources, read_library_sources, require_avatar, url_key
from mindavatar.core.transcript_quality import check_quality
from mindavatar.readers.calls.store import (
    MAX_TITLE,
    CallResult,
    free_id,
    is_web,
    load_item,
    split_item,
    write_text_source,
)
from mindavatar.readers.calls.turns import Turn, turns_to_pieces
from mindavatar.readers.written.extract import (
    MIN_BODY_WORDS,
    find_written_date,
    read_article,
    split_marked_answers,
)

WrittenResult = CallResult  # the same record: input, status, source id, date, piece counts


def read_written(
    raw: str, url: str, person_name: str, aliases: tuple[str, ...]
) -> tuple[date, str, list[TranscriptPiece], str, list[Turn] | None] | str:
    """(date, where it came from, pieces, title, marked answers or None), or why not."""
    article = read_article(raw)
    found = find_written_date(article, url)
    if found is None:
        return "no date found on the page"
    when, date_from = found
    answers = split_marked_answers(article.paragraphs, person_name, aliases)
    turns = answers if answers is not None else [Turn(person_name, article.paragraphs)]
    return when, date_from, turns_to_pieces(turns, person_name, aliases), article.title, answers


def add_written(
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
) -> list[WrittenResult]:
    require_avatar(avatar_id, settings)
    metas = read_library_sources(avatar_id, settings)
    by_url = {url_key(m.url): m.id for m in metas.values()}
    taken = set(metas)
    results: list[WrittenResult] = []
    stopped = False
    for number, item in enumerate(items):
        if number and is_web(item.partition("|")[0].strip()) and pause_s > 0:
            time.sleep(pause_s)
        where, url = split_item(item)
        if url is None:
            results.append(
                WrittenResult(
                    input=item,
                    status="skipped",
                    reason="a local file needs the address of its page: write path|https://...",
                )
            )
            continue
        owner = by_url.get(url_key(url))
        if owner is not None:
            results.append(
                WrittenResult(
                    input=item, status="unchanged", source_id=owner, reason="already added"
                )
            )
            continue
        try:
            raw = load_item(where)
        except (OSError, ValueError, urllib.error.URLError) as error:
            results.append(WrittenResult(input=item, status="skipped", reason=f"not read: {error}"))
            if isinstance(error, urllib.error.HTTPError) and error.code == 429:
                stopped = True  # the site asks us to slow down: stop, do not hammer it
                break
            continue
        read = read_written(raw, url, person_name, aliases)
        if isinstance(read, str):
            results.append(WrittenResult(input=item, status="skipped", reason=read))
            continue
        when, date_from, pieces, title, answers = read
        mine = [p for p in pieces if p.speaker == "person"]
        words = sum(len(p.text.split()) for p in mine)
        if not mine or words < MIN_BODY_WORDS:
            what = "answers" if answers is not None else "text"
            results.append(
                WrittenResult(
                    input=item,
                    status="skipped",
                    reason=f"no {what} of {person_name} found (or under {MIN_BODY_WORDS} words)",
                    date=when.isoformat(),
                    pieces=len(pieces),
                )
            )
            continue
        source_id = free_id(f"written-{when.isoformat()}", taken)
        result = WrittenResult(
            input=item,
            status="added",
            source_id=source_id,
            date=when.isoformat(),
            date_from=date_from,
            pieces=len(pieces),
            person_pieces=len(mine),
            person_words=words,
        )
        taken.add(source_id)
        by_url[url_key(url)] = source_id
        results.append(result)
        if dry_run:
            continue
        head = title.split("|")[0].strip()
        meta = SourceMeta.model_validate(
            {
                "id": source_id,
                "kind": "article",
                "role": "own-words",
                "title": (head or f"{person_name}, written piece, {when.isoformat()}")[:MAX_TITLE],
                "url": url,
                "date": when,
                "date_precision": "day",
                "publisher": urlparse(url).hostname,
                "talk_kind": "written",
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
            WrittenResult(
                input=i, status="skipped", reason="not tried: the site said too many requests"
            )
            for i in items
            if i not in done
        ]
    return results
