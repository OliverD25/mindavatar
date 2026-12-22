import hashlib
import json
import re
from datetime import datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ValidationError

from mindavatar.core.audit import format_time
from mindavatar.core.commands import CommandRefused
from mindavatar.core.mindfile import MindFileError, TranscriptPiece, read_jsonl
from mindavatar.core.mindfile.models import NUMBERED_KINDS
from mindavatar.core.settings import Settings
from mindavatar.core.sources import read_library_sources, require_avatar

QUALITY_FILE = "quality.json"

MIN_WORDS = 50  # a talk worth keeping has at least a few paragraphs
MIN_COVERAGE = 0.6  # captions that cover under 60% of the video lost too much
MIN_WORDS_PER_MINUTE = 60  # normal speech is 110 to 200 words a minute; below 60 text is missing
MAX_WORDS_PER_MINUTE = 280  # above 280 nobody speaks; the text is doubled or run together
MAX_REPEAT_SHARE = 0.2  # rolling captions repeat a line; real speech rarely repeats 1 in 5
MAX_NOISE_SHARE = 0.3  # a talk with 30% music or applause tags is mostly not speech
MIN_ENGLISH_SHARE = 0.25  # about 40% of English words are very common ones; 25% leaves room
GAP_FLOOR_S = 300  # a 5-minute silence is a break in the talk, not a pause
GAP_SHARE = 0.25  # in a long talk a hole may be longer, but never over a quarter of it
REPEAT_WINDOW = 3  # a rolling caption repeats the line just before it

COMMON_ENGLISH = frozenset(
    "the be to of and a in that have i it for not on with he as you do at this but his by "
    "from they we say her she or an will my one all would there their what so up out if "
    "about who get which go me when make can like time no just him know take people into "
    "year your good some could them see other than then now look only come its over think "
    "also back after use two how our work first well way even new want because any these "
    "give day most us is are was were been has had did does am very more much many "
    "really going thing things here where why should still too those both own same "
    "need let right being through before little never every".split()
)

_TAG = re.compile(r"\[[^\]]*\]|\([^)]*\)")
_NOT_WORD = re.compile(r"[^\w\s']", re.UNICODE)

Mark = Literal["good", "poor"]


class QualityReport(BaseModel):
    words: int
    minutes_covered: float
    coverage: float | None
    words_per_minute: float
    largest_gap_s: float
    repeat_share: float
    noise_share: float
    common_word_share: float | None
    language_match: bool | None
    mark: Mark
    reasons: list[str]


class QualityFile(BaseModel):
    report: QualityReport
    measured_at: str
    transcript_sha256: str


class QualityOutcome(BaseModel):
    measured: list[str]
    skipped: list[str]
    no_transcript: list[str]
    reports: dict[str, QualityReport]


def _spoken(text: str) -> str:
    return _NOT_WORD.sub(" ", _TAG.sub(" ", text)).lower()


def _words(text: str) -> list[str]:
    return _spoken(text).split()


def _largest_gap(spans: list[tuple[float, float]], duration_s: float | None) -> float:
    if not spans:
        return duration_s or 0.0
    ordered = sorted(spans)
    gap = ordered[0][0] if duration_s is not None else 0.0
    reach = ordered[0][1]
    for start, end in ordered[1:]:
        gap = max(gap, start - reach)
        reach = max(reach, end)
    if duration_s is not None:
        gap = max(gap, duration_s - reach)
    return max(gap, 0.0)


def _repeat_share(pieces: list[TranscriptPiece]) -> float:
    cleaned = [" ".join(_words(p.text)) for p in pieces]
    repeats = sum(
        1
        for i, text in enumerate(cleaned)
        if text and text in cleaned[max(0, i - REPEAT_WINDOW) : i]
    )
    return repeats / len(pieces)


def _judge(r: QualityReport, duration_s: float | None, timed: bool) -> list[str]:
    reasons: list[str] = []
    if r.words < MIN_WORDS:
        reasons.append(f"too few words: {r.words}, fewer than {MIN_WORDS}")
    if r.coverage is not None and r.coverage < MIN_COVERAGE:
        reasons.append(
            f"covers only {r.coverage:.0%} of the video (coverage under {MIN_COVERAGE:.0%})"
        )
    # a written transcript has no times, so speed and holes mean nothing for it
    if timed and r.words_per_minute < MIN_WORDS_PER_MINUTE:
        reasons.append(
            f"too slow: {r.words_per_minute:.0f} words a minute, text is probably missing"
        )
    elif timed and r.words_per_minute > MAX_WORDS_PER_MINUTE:
        reasons.append(
            f"too dense: {r.words_per_minute:.0f} words a minute, nobody speaks that fast"
        )
    if r.repeat_share > MAX_REPEAT_SHARE:
        reasons.append(f"repeated lines: {r.repeat_share:.0%} repeat a line just before them")
    if r.noise_share > MAX_NOISE_SHARE:
        reasons.append(
            f"mostly tags: {r.noise_share:.0%} of the lines are only music or sound tags"
        )
    if r.language_match is False:
        reasons.append("wrong language: the text does not look like English")
    if timed and duration_s is not None:
        limit = max(GAP_FLOOR_S, GAP_SHARE * duration_s)
        if r.largest_gap_s > limit:
            reasons.append(
                f"a hole of {r.largest_gap_s:.0f} seconds with no text (limit {limit:.0f})"
            )
    return reasons


def measure(
    pieces: list[TranscriptPiece], duration_s: float | None, language: str, *, timed: bool = True
) -> QualityReport:
    words = sum(len(_words(p.text)) for p in pieces)
    covered_s = sum(max(p.end_s - p.start_s, 0.0) for p in pieces)
    spans = [(p.start_s, p.end_s) for p in pieces]
    noise = sum(1 for p in pieces if not any(c.isalnum() for c in _TAG.sub(" ", p.text)))
    english = language.lower().split("-")[0] == "en"
    common: float | None = None
    match: bool | None = None
    if english and words:
        common = sum(1 for w in (w for p in pieces for w in _words(p.text)) if w in COMMON_ENGLISH)
        common = common / words
        match = common >= MIN_ENGLISH_SHARE
    elif english:
        match = False
    draft = QualityReport(
        words=words,
        minutes_covered=round(covered_s / 60, 3),
        coverage=round(covered_s / duration_s, 4) if duration_s else None,
        words_per_minute=round(words / (covered_s / 60), 1) if covered_s > 0 else 0.0,
        largest_gap_s=round(_largest_gap(spans, duration_s or None), 1),
        repeat_share=round(_repeat_share(pieces), 4) if pieces else 0.0,
        noise_share=round(noise / len(pieces), 4) if pieces else 0.0,
        common_word_share=round(common, 4) if common is not None else None,
        language_match=match,
        mark="good",
        reasons=[],
    )
    reasons = _judge(draft, duration_s or None, timed)
    return draft.model_copy(update={"mark": "poor" if reasons else "good", "reasons": reasons})


def _source_dir(avatar_id: str, source_id: str, settings: Settings) -> Path:
    return settings.library_dir / avatar_id / "sources" / source_id


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _read_file(folder: Path) -> QualityFile | None:
    try:
        return QualityFile.model_validate_json((folder / QUALITY_FILE).read_text(encoding="utf-8"))
    except (OSError, ValidationError):
        return None


def read_quality(avatar_id: str, source_id: str, settings: Settings) -> QualityReport | None:
    """The report for the transcript as it is now; None when missing or out of date."""
    folder = _source_dir(avatar_id, source_id, settings)
    transcript = folder / "transcript.jsonl"
    saved = _read_file(folder)
    if saved is None or not transcript.is_file() or saved.transcript_sha256 != _sha256(transcript):
        return None
    return saved.report


def _write(path: Path, saved: QualityFile) -> None:
    text = json.dumps(saved.model_dump(mode="json"), ensure_ascii=False, indent=2) + "\n"
    path.write_text(text, encoding="utf-8", newline="\n")


def check_quality(
    avatar_id: str,
    settings: Settings,
    *,
    source_id: str | None,
    dry_run: bool,
    now: datetime,
) -> QualityOutcome:
    require_avatar(avatar_id, settings)
    metas = read_library_sources(avatar_id, settings)
    if source_id is not None and source_id not in metas:
        raise CommandRefused(
            f"no source '{source_id}' in the library of '{avatar_id}'",
            hint="run 'mindavatar source list' to see the sources",
        )
    chosen = [source_id] if source_id is not None else sorted(metas)
    outcome = QualityOutcome(measured=[], skipped=[], no_transcript=[], reports={})
    for sid in chosen:
        folder = _source_dir(avatar_id, sid, settings)
        transcript = folder / "transcript.jsonl"
        if not transcript.is_file():
            outcome.no_transcript.append(sid)
            continue
        digest = _sha256(transcript)
        saved = _read_file(folder)
        if saved is not None and saved.transcript_sha256 == digest:
            outcome.skipped.append(sid)
            outcome.reports[sid] = saved.report
            continue
        try:
            pieces = read_jsonl(transcript, TranscriptPiece)
        except MindFileError as error:
            raise CommandRefused(str(error), hint="run 'mindavatar avatar verify'") from error
        meta = metas[sid]
        report = measure(
            pieces, meta.duration_s, meta.language, timed=meta.kind not in NUMBERED_KINDS
        )
        if not dry_run:
            _write(
                folder / QUALITY_FILE,
                QualityFile(report=report, measured_at=format_time(now), transcript_sha256=digest),
            )
        outcome.measured.append(sid)
        outcome.reports[sid] = report
    return outcome
