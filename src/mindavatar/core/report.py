import hashlib
import json
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ValidationError

from mindavatar.core.audit import format_time
from mindavatar.core.settings import Settings
from mindavatar.core.sources import read_library_sources, require_avatar
from mindavatar.core.speakers import MARKS, TRANSCRIPT_FILE, UNSURE_SHARE_LIMIT, is_marked
from mindavatar.core.transcript_quality import QUALITY_FILE, QualityFile

KEPT_STATES = ("accepted", "fetched", "no-captions", "transcribed")
LIST_CUT = 50


class MissingList(BaseModel):
    count: int
    ids: list[str]


class SourcesPart(BaseModel):
    total: int
    by_state: dict[str, int]
    by_talk_kind: dict[str, int]
    by_year: dict[str, int]


class TranscriptsPart(BaseModel):
    with_transcript: int
    by_method: dict[str, int]
    share_of_kept: float
    video_hours: float
    transcript_hours: float
    transcript_hours_by_year: dict[str, float]
    words: int
    quality: dict[str, int]
    unreadable_lines: int


class SpeakersPart(BaseModel):
    marked: int
    not_marked: int
    seconds: dict[str, float]
    words: dict[str, int]
    unsure_share: float
    over_unsure_limit: int


class FinderPart(BaseModel):
    candidates: int
    with_details: int
    unavailable: int
    verdicts: dict[str, int] | None
    last_run_at: str | None
    last_run_new_videos: int | None
    runs: int


class MissingPart(BaseModel):
    accepted_not_fetched: MissingList
    no_transcript: MissingList
    poor_not_speech_to_text: MissingList
    not_marked: MissingList
    unsure_over_limit: MissingList


class LibraryReport(BaseModel):
    avatar_id: str
    made_at: str
    sources: SourcesPart
    transcripts: TranscriptsPart
    speakers: SpeakersPart
    person_words_by_year: dict[str, int]
    person_hours: float
    finder: FinderPart | None
    missing: MissingPart


@dataclass
class _Scan:
    digest: str = ""
    seconds: float = 0.0
    words: int = 0
    bad_lines: int = 0
    speaker_seconds: dict[str, float] = field(default_factory=dict)
    speaker_words: dict[str, int] = field(default_factory=dict)


def _scan(path: Path) -> _Scan:
    """One streaming pass: the hash, the totals and the totals per speaker mark."""
    scan = _Scan(speaker_seconds=dict.fromkeys(MARKS, 0.0), speaker_words=dict.fromkeys(MARKS, 0))
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for raw in handle:
            digest.update(raw)
            if not raw.strip():
                continue
            try:
                row = json.loads(raw)
                seconds = max(float(row["end_s"]) - float(row["start_s"]), 0.0)
                words = len(str(row["text"]).split())
                mark = row["speaker"]
            except (ValueError, KeyError, TypeError):
                scan.bad_lines += 1
                continue
            scan.seconds += seconds
            scan.words += words
            if mark in scan.speaker_seconds:
                scan.speaker_seconds[mark] += seconds
                scan.speaker_words[mark] += words
    scan.digest = digest.hexdigest()
    return scan


def _quality_mark(folder: Path, digest: str) -> str | None:
    try:
        saved = QualityFile.model_validate_json((folder / QUALITY_FILE).read_text(encoding="utf-8"))
    except (OSError, ValidationError):
        return None
    return saved.report.mark if saved.transcript_sha256 == digest else None


def _rows(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    rows: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").split("\n"):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def _finder(avatar_dir: Path) -> FinderPart | None:
    find = avatar_dir / "find"
    candidates = _rows(find / "candidates.jsonl")
    log = _rows(find / "find-log.jsonl")
    if not candidates and not log:
        return None
    verdict_path = find / "sort" / "verdicts.jsonl"
    verdicts: dict[str, int] | None = None
    if verdict_path.is_file():
        verdicts = dict(Counter(str(r.get("verdict")) for r in _rows(verdict_path)))
    last = log[-1] if log else None
    new_ids = last.get("new_ids") if last else None
    new = len(new_ids) if isinstance(new_ids, list) else new_ids
    return FinderPart(
        candidates=len(candidates),
        with_details=sum(1 for c in candidates if c.get("details_fetched_at")),
        unavailable=sum(1 for c in candidates if c.get("unavailable_reason")),
        verdicts=verdicts,
        last_run_at=last.get("ended") if last else None,
        last_run_new_videos=new if isinstance(new, int) else None,
        runs=len(log),
    )


def _cut(ids: list[str]) -> MissingList:
    return MissingList(count=len(ids), ids=sorted(ids)[:LIST_CUT])


def _ratio(part: float, whole: float) -> float:
    return round(part / whole, 4) if whole else 0.0


def build_report(avatar_id: str, settings: Settings, *, now: datetime) -> LibraryReport:
    require_avatar(avatar_id, settings)
    metas = read_library_sources(avatar_id, settings)
    kept = {sid: m for sid, m in metas.items() if m.state in KEPT_STATES}
    folders = settings.library_dir / avatar_id / "sources"

    by_state = Counter(m.state for m in metas.values())
    by_kind = Counter(m.talk_kind for m in kept.values())
    by_year = Counter(str(m.date.year) for m in kept.values())

    methods: Counter[str] = Counter()
    quality: Counter[str] = Counter()
    hours_by_year: defaultdict[str, float] = defaultdict(float)
    person_words: Counter[str] = Counter()
    mark_seconds = dict.fromkeys(MARKS, 0.0)
    mark_words = dict.fromkeys(MARKS, 0)
    total_words = bad_lines = marked = 0
    video_s = transcript_s = 0.0
    with_transcript = 0
    no_transcript: list[str] = []
    not_marked: list[str] = []
    over_limit: list[str] = []
    poor_not_stt: list[str] = []

    for sid, meta in sorted(kept.items()):
        path = folders / sid / TRANSCRIPT_FILE
        if not path.is_file():
            no_transcript.append(sid)
            continue
        scan = _scan(path)
        with_transcript += 1
        methods[meta.method or "unknown"] += 1
        video_s += meta.duration_s or 0.0
        transcript_s += scan.seconds
        hours_by_year[str(meta.date.year)] += scan.seconds
        total_words += scan.words
        bad_lines += scan.bad_lines
        mark = _quality_mark(folders / sid, scan.digest)
        quality[mark or "not measured"] += 1
        if mark == "poor" and meta.method != "speech-to-text":
            poor_not_stt.append(sid)
        if not is_marked(folders / sid, scan.digest):
            not_marked.append(sid)
            continue
        marked += 1
        for name in MARKS:
            mark_seconds[name] += scan.speaker_seconds[name]
            mark_words[name] += scan.speaker_words[name]
        person_words[str(meta.date.year)] += scan.speaker_words["person"]
        if _ratio(scan.speaker_seconds["unsure"], scan.seconds) > UNSURE_SHARE_LIMIT:
            over_limit.append(sid)

    return LibraryReport(
        avatar_id=avatar_id,
        made_at=format_time(now),
        sources=SourcesPart(
            total=len(metas),
            by_state=dict(sorted(by_state.items())),
            by_talk_kind=dict(sorted(by_kind.items())),
            by_year=dict(sorted(by_year.items())),
        ),
        transcripts=TranscriptsPart(
            with_transcript=with_transcript,
            by_method=dict(sorted(methods.items())),
            share_of_kept=_ratio(with_transcript, len(kept)),
            video_hours=round(video_s / 3600, 2),
            transcript_hours=round(transcript_s / 3600, 2),
            transcript_hours_by_year={
                y: round(s / 3600, 2) for y, s in sorted(hours_by_year.items())
            },
            words=total_words,
            quality=dict(sorted(quality.items())),
            unreadable_lines=bad_lines,
        ),
        speakers=SpeakersPart(
            marked=marked,
            not_marked=len(not_marked),
            seconds={k: round(v, 1) for k, v in mark_seconds.items()},
            words=mark_words,
            unsure_share=_ratio(mark_seconds["unsure"], sum(mark_seconds.values())),
            over_unsure_limit=len(over_limit),
        ),
        person_words_by_year=dict(sorted(person_words.items())),
        person_hours=round(mark_seconds["person"] / 3600, 2),
        finder=_finder(settings.library_dir / avatar_id),
        missing=MissingPart(
            accepted_not_fetched=_cut([s for s, m in kept.items() if m.state == "accepted"]),
            no_transcript=_cut(no_transcript),
            poor_not_speech_to_text=_cut(poor_not_stt),
            not_marked=_cut(not_marked),
            unsure_over_limit=_cut(over_limit),
        ),
    )
