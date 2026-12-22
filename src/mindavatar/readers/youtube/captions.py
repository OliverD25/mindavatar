import json
import os
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import NamedTuple

from mindavatar.core.commands import CommandRefused
from mindavatar.core.mindfile import SourceMeta, TranscriptPiece
from mindavatar.core.settings import Settings
from mindavatar.core.sources import (
    read_library_sources,
    record_fetch,
    require_avatar,
    sort_key,
    youtube_video_id,
)
from mindavatar.readers.youtube.client import (
    CaptionChoice,
    CaptionTrack,
    ClientError,
    NoCaptions,
    RateLimited,
    VideoUnavailable,
    YouTubeClient,
    track_from_json3,
)

PAUSE_S = 1.0
SENTENCE_MIN_S = 8.0
PIECE_MAX_S = 30.0
MAX_CONSECUTIVE_ERRORS = 3
STOP_RATE_LIMITED = "rate-limited"
STOP_ERRORS = "errors"
RATE_LIMITED_MESSAGE = (
    "YouTube asked us to slow down. Nothing is lost; run the same command again later."
)
_TAGS = re.compile(r"\[[^\]]*\]|>>+|♪+")
_SENTENCE_END = re.compile(r"[.!?…][\"')\]]*$")
_OVERLAP_WINDOW = 60


class TimedWord(NamedTuple):
    start: float
    end: float
    text: str


def clean_text(text: str) -> str:
    return " ".join(_TAGS.sub(" ", text).split())


def _guess_end(start: float, text: str, next_start: float | None) -> float:
    end = start + 0.4 + 0.05 * len(text)
    return min(end, next_start) if next_start is not None else end


def _from_words(track: CaptionTrack) -> list[TimedWord]:
    seen: set[tuple[float, str]] = set()
    raw: list[tuple[float, float | None, str]] = []
    for word in sorted(track.words, key=lambda w: w.start_s):
        text = clean_text(word.text)
        if text and (word.start_s, text) not in seen:
            seen.add((word.start_s, text))
            raw.append((word.start_s, word.end_s, text))
    timed: list[TimedWord] = []
    for i, (start, end, text) in enumerate(raw):
        if timed and start <= timed[-1].start:
            start = timed[-1].start + 0.001
        following = raw[i + 1][0] if i + 1 < len(raw) else None
        stop = end if end is not None and end > start else _guess_end(start, text, following)
        timed.append(TimedWord(start, max(stop, start + 0.001), text))
    return timed


def _overlap(tail: list[str], new: list[str]) -> int:
    for size in range(min(len(tail), len(new)), 0, -1):
        if tail[-size:] == new[:size]:
            return size
    return 0


def _from_lines(track: CaptionTrack) -> list[TimedWord]:
    timed: list[TimedWord] = []
    tail: list[str] = []
    last_end = 0.0
    for line in sorted(track.lines, key=lambda x: x.start_s):
        tokens = clean_text(line.text).split()
        fresh = tokens[_overlap(tail, tokens) if track.origin == "auto" else 0 :]
        if not fresh:
            continue
        begin = max(line.start_s, last_end)
        end = max(line.end_s, begin + 0.05 * len(fresh))
        step = (end - begin) / len(fresh)
        timed.extend(
            TimedWord(begin + i * step, begin + (i + 1) * step, t) for i, t in enumerate(fresh)
        )
        tail = (tail + fresh)[-_OVERLAP_WINDOW:]
        last_end = end
    return timed


def pieces_from_track(track: CaptionTrack) -> list[TranscriptPiece]:
    return pieces_from_timed(_from_words(track) if track.words else _from_lines(track))


def pieces_from_timed(words: list[TimedWord]) -> list[TranscriptPiece]:
    pieces: list[TranscriptPiece] = []
    current: list[TimedWord] = []

    def flush() -> None:
        text = clean_text(" ".join(w.text for w in current))
        if text:
            start, end = current[0].start, current[-1].end
            if pieces and start < pieces[-1].end_s:
                start = pieces[-1].end_s
            if end > start:
                pieces.append(
                    TranscriptPiece(start_s=start, end_s=end, text=text, speaker="unsure")
                )
        current.clear()

    for word in words:
        if current and (
            word.start - current[-1].end >= PAUSE_S or word.end - current[0].start > PIECE_MAX_S
        ):
            flush()
        current.append(word)
        if word.end - current[0].start >= SENTENCE_MIN_S and _SENTENCE_END.search(word.text):
            flush()
    if current:
        flush()
    return pieces


@dataclass
class FetchOutcome:
    selected: int = 0
    fetched: int = 0
    no_captions: int = 0
    unavailable: int = 0
    waiting: int = 0
    manual: int = 0
    auto: int = 0
    pieces: int = 0
    seconds: float = 0.0
    stopped_early: bool = False
    stop_reason: str | None = None
    trial_dir: Path | None = None
    would_fetch: list[str] = field(default_factory=list)
    unavailable_reasons: dict[str, str] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)
    state_changes: list[tuple[str, str]] = field(default_factory=list)
    files_written: list[Path] = field(default_factory=list)


def write_text_file(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    with temp.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
    os.replace(temp, path)


def transcript_text(pieces: list[TranscriptPiece]) -> str:
    rows = (
        json.dumps(p.model_dump(mode="json", exclude_none=True), ensure_ascii=False) for p in pieces
    )
    return "".join(row + "\n" for row in rows)


def _select(
    avatar_id: str, settings: Settings, source_id: str | None
) -> tuple[list[SourceMeta], dict[str, SourceMeta]]:
    metas = read_library_sources(avatar_id, settings)
    if source_id is not None:
        meta = metas.get(source_id)
        if meta is None:
            raise CommandRefused(
                f"avatar '{avatar_id}' has no source '{source_id}'",
                hint="run 'mindavatar source list' to see the sources",
            )
        if meta.state != "accepted" or meta.kind != "youtube":
            raise CommandRefused(
                f"source '{source_id}' is '{meta.state}'; only accepted YouTube sources "
                "are fetched",
                hint="a fetched source is not fetched twice",
            )
    chosen = [
        m
        for m in sorted(metas.values(), key=sort_key)
        if m.kind == "youtube" and m.state == "accepted" and source_id in (None, m.id)
    ]
    return chosen, metas


def fetch_captions(
    avatar_id: str,
    settings: Settings,
    client: YouTubeClient,
    *,
    limit: int | None,
    source_id: str | None,
    dry_run: bool,
    now: datetime,
) -> FetchOutcome:
    require_avatar(avatar_id, settings)
    chosen, _ = _select(avatar_id, settings, source_id)
    outcome = FetchOutcome(selected=len(chosen))
    todo = chosen[:limit] if limit is not None else chosen
    if dry_run:
        outcome.would_fetch = [m.id for m in todo]
        outcome.waiting = len(chosen)
        return outcome
    trial = limit is not None
    if trial:
        outcome.trial_dir = (
            settings.library_dir / avatar_id / f"_fetch-trial-{now.strftime('%Y%m%d-%H%M%S')}"
        )
    in_a_row = 0
    for meta in todo:
        video_id = youtube_video_id(meta.url)
        if video_id is None:
            outcome.errors.append(f"{meta.id}: the url is not a YouTube video address")
            continue
        try:
            track = client.captions(video_id)
        except RateLimited:
            outcome.stopped_early, outcome.stop_reason = True, STOP_RATE_LIMITED
            break
        except NoCaptions:
            in_a_row = 0
            outcome.no_captions += 1
            if not trial:
                record_fetch(avatar_id, meta.id, "no-captions", None, None, settings)
                outcome.state_changes.append((meta.id, "no-captions"))
            continue
        except VideoUnavailable as err:
            in_a_row = 0
            outcome.unavailable += 1
            outcome.unavailable_reasons[meta.id] = str(err)
            if not trial:
                record_fetch(avatar_id, meta.id, "rejected", None, None, settings)
                outcome.state_changes.append((meta.id, "rejected"))
            continue
        except ClientError as err:
            in_a_row += 1
            outcome.errors.append(f"{meta.id}: {err}")
            if in_a_row >= MAX_CONSECUTIVE_ERRORS:
                outcome.stopped_early, outcome.stop_reason = True, STOP_ERRORS
                break
            continue
        in_a_row = 0
        pieces = pieces_from_track(track)
        folder = (
            outcome.trial_dir / meta.id
            if outcome.trial_dir is not None
            else settings.library_dir / avatar_id / "sources" / meta.id
        )
        write_text_file(folder / "captions.raw.json", track.raw)
        write_text_file(folder / "transcript.jsonl", transcript_text(pieces))
        outcome.files_written += [folder / "captions.raw.json", folder / "transcript.jsonl"]
        if not trial:
            record_fetch(avatar_id, meta.id, "fetched", "captions", now, settings)
            outcome.state_changes.append((meta.id, "fetched"))
        outcome.fetched += 1
        outcome.manual += track.origin == "manual"
        outcome.auto += track.origin == "auto"
        outcome.pieces += len(pieces)
        outcome.seconds += sum(p.end_s - p.start_s for p in pieces)
    outcome.waiting = len(chosen) - len(outcome.state_changes)
    return outcome


@dataclass
class RebuildOutcome:
    looked_at: int = 0
    unchanged: int = 0
    rebuilt: list[str] = field(default_factory=list)
    skipped_no_word_times: int = 0
    skipped_speakers_marked: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def rebuild_transcripts(
    avatar_id: str, settings: Settings, *, source_id: str | None, dry_run: bool
) -> RebuildOutcome:
    """Make the transcripts again from the saved caption files, after the reader changed."""
    require_avatar(avatar_id, settings)
    metas = read_library_sources(avatar_id, settings)
    if source_id is not None and source_id not in metas:
        raise CommandRefused(
            f"avatar '{avatar_id}' has no source '{source_id}'",
            hint="run 'mindavatar source list' to see the sources",
        )
    outcome = RebuildOutcome()
    for meta in sorted(metas.values(), key=sort_key):
        folder = settings.library_dir / avatar_id / "sources" / meta.id
        raw_path = folder / "captions.raw.json"
        if (
            source_id not in (None, meta.id)
            or meta.state != "fetched"
            or meta.method != "captions"
            or not raw_path.exists()
        ):
            continue
        outcome.looked_at += 1
        try:
            raw = raw_path.read_text(encoding="utf-8")
            track = track_from_json3(
                meta.id, CaptionChoice(meta.language or "en", "manual", ""), raw
            )
        except (OSError, ClientError) as err:
            outcome.errors.append(f"{meta.id}: {err}")
            continue
        if not track.words:
            # Captions without word times are read by lines, and that depends on manual or
            # automatic, which the record does not keep. The word reader does not touch them.
            outcome.skipped_no_word_times += 1
            continue
        text = transcript_text(pieces_from_track(track))
        path = folder / "transcript.jsonl"
        if path.exists() and path.read_text(encoding="utf-8") == text:
            outcome.unchanged += 1
        elif (folder / "speakers.json").exists():
            # The speaker marks point at the old pieces; a new text would make them wrong.
            outcome.skipped_speakers_marked.append(meta.id)
        else:
            outcome.rebuilt.append(meta.id)
            if not dry_run:
                write_text_file(path, text)
    return outcome
