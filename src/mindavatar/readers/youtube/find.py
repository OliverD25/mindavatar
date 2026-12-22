import hashlib
import json
import os
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from mindavatar.core.settings import Settings
from mindavatar.core.sources import require_avatar
from mindavatar.readers.youtube.client import (
    ClientError,
    RateLimited,
    SearchHit,
    VideoUnavailable,
    YouTubeClient,
)
from mindavatar.readers.youtube.plan import (
    SearchPlan,
    find_dir,
    load_plan,
    planned_queries,
    sort_dir,
)

DETAILS_SAVE_EVERY = 25
MAX_CONSECUTIVE_ERRORS = 3
STOP_RATE_LIMITED = "rate-limited"
STOP_ERRORS = "errors"
RATE_LIMITED_MESSAGE = (
    "YouTube asked us to slow down. Nothing is lost; run the same command again later."
)


class Candidate(BaseModel):
    video_id: str
    url: str
    title: str | None = None
    channel: str | None = None
    channel_id: str | None = None
    upload_date: str | None = None
    duration_s: float | None = None
    description: str | None = None
    view_count: int | None = None
    language: str | None = None
    manual_subtitle_languages: list[str] | None = None
    auto_caption_languages: list[str] | None = None
    live_status: str | None = None
    availability: str | None = None
    found_by: list[str]
    first_seen: str
    details_fetched_at: str | None = None
    unavailable_reason: str | None = None


Runner = Callable[[YouTubeClient, int, bool], list[SearchHit]]


@dataclass(frozen=True)
class Search:
    key: str
    kind: str
    run: Runner

    @property
    def slug(self) -> str:
        words = re.sub(r"[^a-z0-9]+", "-", self.key.lower()).strip("-")[:50].strip("-")
        digest = hashlib.sha1(self.key.encode("utf-8")).hexdigest()[:8]
        return f"{self.kind}-{words}-{digest}"


@dataclass
class FindOutcome:
    candidates_path: Path
    searches_planned: int = 0
    searches_run: int = 0
    searches_skipped: int = 0
    candidates_total: int = 0
    new_ids: int = 0
    details_fetched: int = 0
    details_skipped_as_rejected: int = 0
    with_details: int = 0
    unavailable: int = 0
    stopped_early: bool = False
    stop_reason: str | None = None
    files_written: list[Path] = field(default_factory=list)
    would_run: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def _query_runner(text: str) -> Runner:
    def run(client: YouTubeClient, limit: int, by_date: bool) -> list[SearchHit]:
        return client.search(text, limit, by_date)

    return run


def _channel_runner(channel: str, name: str) -> Runner:
    def run(client: YouTubeClient, limit: int, by_date: bool) -> list[SearchHit]:
        return client.channel_search(channel, name, limit)

    return run


def _playlist_runner(url: str) -> Runner:
    def run(client: YouTubeClient, limit: int, by_date: bool) -> list[SearchHit]:
        return client.playlist(url, limit)

    return run


def build_searches(plan: SearchPlan) -> list[Search]:
    searches = [Search(text, "q", _query_runner(text)) for text in planned_queries(plan)]
    for channel in plan.channels:
        for name in [plan.name, *plan.aliases]:
            key = f"channel {channel} for {name}"
            searches.append(Search(key, "channel", _channel_runner(channel, name)))
    for url in plan.playlists:
        searches.append(Search(f"playlist {url}", "playlist", _playlist_runner(url)))
    return searches


def _stamp(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    with temp.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
    os.replace(temp, path)


def _dump(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False)


def read_candidates(path: Path) -> dict[str, Candidate]:
    if not path.is_file():
        return {}
    # Not splitlines(): a title may hold U+2028, which json.dumps leaves raw.
    lines = path.read_text(encoding="utf-8").split("\n")
    found = [Candidate.model_validate_json(line) for line in lines if line.strip()]
    return {c.video_id: c for c in found}


def _order(candidate: Candidate) -> tuple[bool, str, str]:
    return (candidate.upload_date is None, candidate.upload_date or "", candidate.video_id)


def _write_candidates(path: Path, candidates: dict[str, Candidate]) -> None:
    ordered = sorted(candidates.values(), key=_order)
    _write(path, "".join(_dump(c.model_dump(mode="json")) + "\n" for c in ordered))


def _count(candidates: dict[str, Candidate], outcome: FindOutcome) -> None:
    outcome.candidates_total = len(candidates)
    outcome.with_details = sum(1 for c in candidates.values() if c.details_fetched_at)
    outcome.unavailable = sum(1 for c in candidates.values() if c.unavailable_reason)


def _merge(
    candidates: dict[str, Candidate],
    hits: list[SearchHit],
    key: str,
    seen_before: set[str],
    new_only: bool,
    now: datetime,
) -> None:
    for hit in hits:
        if new_only and hit.video_id in seen_before:
            continue
        existing = candidates.get(hit.video_id)
        if existing is None:
            candidates[hit.video_id] = Candidate(
                video_id=hit.video_id,
                url=f"https://www.youtube.com/watch?v={hit.video_id}",
                title=hit.title,
                channel=hit.channel,
                duration_s=hit.duration_s,
                found_by=[key],
                first_seen=_stamp(now),
            )
        elif key not in existing.found_by:
            existing.found_by.append(key)


def _log(path: Path, entry: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(_dump(entry) + "\n")


def find_candidates(
    avatar_id: str,
    settings: Settings,
    client: YouTubeClient,
    *,
    limit: int | None,
    new_only: bool,
    with_details: bool,
    dry_run: bool,
    now: datetime,
    run_searches: bool = True,
) -> FindOutcome:
    require_avatar(avatar_id, settings)
    trial = limit is not None
    root = find_dir(settings, avatar_id)
    if trial:
        root = root / f"_trial-{now.strftime('%Y%m%d-%H%M%S')}"
    plan = load_plan(settings, avatar_id, now, create=not trial and not dry_run)
    searches = build_searches(plan)
    if limit is not None:
        searches = searches[:limit]

    prefix = "new-" if new_only else ""
    searches_dir = root / "searches"
    pending = [s for s in searches if not (searches_dir / f"{prefix}{s.slug}.json").is_file()]
    if new_only:
        pending = searches
    if not run_searches:
        # Details only: after a sort round, fetch details for the kept videos
        # without new searches, which would bring new candidates and another round.
        pending = []
    outcome = FindOutcome(
        searches_planned=len(searches),
        searches_skipped=len(searches) - len(pending),
        candidates_path=root / "candidates.jsonl",
    )
    candidates = read_candidates(outcome.candidates_path)
    if dry_run:
        outcome.would_run = [s.key for s in pending]
        _count(candidates, outcome)
        return outcome

    started = now
    seen_before = set(candidates)
    written: set[Path] = set()
    errors = 0

    for search in pending:
        try:
            hits = search.run(client, plan.max_per_query, new_only)
        except RateLimited:
            outcome.stop_reason = STOP_RATE_LIMITED
            break
        except ClientError as err:
            outcome.errors.append(f"{search.key}: {err}")
            errors += 1
            if errors >= MAX_CONSECUTIVE_ERRORS:
                outcome.stop_reason = STOP_ERRORS
                break
            continue
        errors = 0
        _merge(candidates, hits, search.key, seen_before, new_only, now)
        _write_candidates(outcome.candidates_path, candidates)
        record = {
            "search": search.key,
            "kind": search.kind,
            "by_date": new_only,
            "fetched_at": _stamp(now),
            "hits": [h.model_dump(mode="json") for h in hits],
        }
        file = searches_dir / f"{prefix}{search.slug}.json"
        _write(file, _dump(record) + "\n")
        written.update({outcome.candidates_path, file})
        outcome.searches_run += 1
    outcome.new_ids = len(set(candidates) - seen_before)

    if with_details and outcome.stop_reason is None:
        skip = _rejected_by_sort(sort_dir(settings, avatar_id) / "verdicts.jsonl")
        _fetch_details(client, candidates, outcome, limit, now, written, skip)

    _count(candidates, outcome)
    outcome.stopped_early = outcome.stop_reason is not None
    log_path = root / "find-log.jsonl"
    _log(
        log_path,
        {
            "started": _stamp(started),
            "ended": _stamp(datetime.now(UTC)),
            "trial": trial,
            "new_only": new_only,
            "searches_run": outcome.searches_run,
            "new_ids": outcome.new_ids,
            "details_fetched": outcome.details_fetched,
            "stopped": outcome.stop_reason or "finished",
            "errors": outcome.errors,
        },
    )
    written.add(log_path)
    outcome.files_written = sorted(written)
    return outcome


def _rejected_by_sort(path: Path) -> set[str]:
    if not path.is_file():
        return set()
    rows = [
        json.loads(line) for line in path.read_text(encoding="utf-8").split("\n") if line.strip()
    ]
    return {r["video_id"] for r in rows if r.get("verdict") == "rejected"}


def _fetch_details(
    client: YouTubeClient,
    candidates: dict[str, Candidate],
    outcome: FindOutcome,
    limit: int | None,
    now: datetime,
    written: set[Path],
    skip: set[str],
) -> None:
    todo = [
        c
        for c in sorted(candidates.values(), key=_order)
        if c.details_fetched_at is None and c.unavailable_reason is None
    ]
    outcome.details_skipped_as_rejected = sum(1 for c in todo if c.video_id in skip)
    todo = [c for c in todo if c.video_id not in skip]
    if limit is not None:
        todo = todo[:limit]
    handled = 0
    errors = 0
    dirty = False
    for candidate in todo:
        try:
            details = client.details(candidate.video_id)
        except RateLimited:
            outcome.stop_reason = STOP_RATE_LIMITED
            break
        except VideoUnavailable as err:
            candidate.unavailable_reason = str(err)
        except ClientError as err:
            outcome.errors.append(f"details {candidate.video_id}: {err}")
            errors += 1
            if errors >= MAX_CONSECUTIVE_ERRORS:
                outcome.stop_reason = STOP_ERRORS
                break
            continue
        else:
            fields = details.model_dump(mode="json", exclude={"video_id", "url"})
            for name, value in fields.items():
                setattr(candidate, name, value)
            candidate.details_fetched_at = _stamp(now)
            outcome.details_fetched += 1
        errors = 0
        dirty = True
        handled += 1
        if handled % DETAILS_SAVE_EVERY == 0:
            _write_candidates(outcome.candidates_path, candidates)
    if dirty:
        _write_candidates(outcome.candidates_path, candidates)
        written.add(outcome.candidates_path)
