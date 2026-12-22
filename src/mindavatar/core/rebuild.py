"""Rebuild an avatar from its recipe on a machine whose library has nothing for it.

The recipe is the shared part: sources.jsonl, speakers.jsonl, the belief map, the score and
the held-out list. The library part is made again: captions are fetched, the speaker ranges
are put on the pieces, then the quality check, the statements and the index follow. No
model job runs, and the belief map is used as it is.
"""

import json
import shutil
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from mindavatar.core.audit import format_time
from mindavatar.core.commands import CommandRefused
from mindavatar.core.index import build_index, plan_build
from mindavatar.core.index.embedder import Embedder
from mindavatar.core.library import init_library
from mindavatar.core.mindfile import MindFileError, Source, SourceMeta, read_jsonl
from mindavatar.core.rebuild_text import RECIPE_BATCH, Fetch, TextOutcome, fetch_text_sources
from mindavatar.core.recipe import RECIPE_FILE, Mark, SpeakerRanges, speaker_at
from mindavatar.core.settings import LIBRARY_MARKER, Settings
from mindavatar.core.sources import read_library_sources, require_avatar, sort_key
from mindavatar.core.speakers import (
    MARKS,
    SPEAKERS_FILE,
    TRANSCRIPT_FILE,
    SpeakersFile,
    make_chunks,
    marked_transcript_text,
    read_pieces,
    sha256_of,
    sha256_text,
    source_folder,
    write_text,
)
from mindavatar.core.statements import build_statements
from mindavatar.core.transcript_quality import check_quality
from mindavatar.readers.youtube.captions import STOP_RATE_LIMITED, FetchOutcome, fetch_captions
from mindavatar.readers.youtube.client import YouTubeClient

STATE_FILE = "rebuild.json"
RECIPE_FILES = ("sources.jsonl", "avatar.yaml")
FETCHED = ("fetched", "transcribed")
Range = tuple[float, float, Mark]


@dataclass
class RebuildOutcome:
    trial_dir: Path | None = None
    sources_in_recipe: int = 0
    youtube: int = 0
    not_youtube: int = 0
    registered: int = 0
    fetched: int = 0
    no_captions: int = 0
    unavailable: int = 0
    fetch_errors: list[str] = field(default_factory=list)
    stop_reason: str | None = None
    marked: int = 0
    no_ranges: list[str] = field(default_factory=list)
    unsure_share: float = 0.0
    quality: dict[str, int] = field(default_factory=dict)
    statements: int = 0
    statement_words: int = 0
    statement_sources: int = 0
    statements_skipped: dict[str, int] = field(default_factory=dict)
    index_statements: int | None = None
    embedder: str | None = None
    expected: dict[str, int] = field(default_factory=dict)
    recipe_restored: list[str] = field(default_factory=list)
    text: TextOutcome = field(default_factory=TextOutcome)
    would_register: int = 0
    would_fetch: int = 0

    def data(self) -> dict[str, Any]:
        return {
            "trial_folder": str(self.trial_dir) if self.trial_dir else None,
            "sources_in_recipe": self.sources_in_recipe,
            "youtube": self.youtube,
            "not_youtube": self.not_youtube,
            "registered": self.registered,
            "fetched": self.fetched,
            "calls_read": self.text.calls,
            "written_read": self.text.written,
            "book_sections_read": self.text.book_sections,
            "needs_own_copy": self.text.needs_own_copy,
            "text_not_read": self.text.not_read,
            "no_captions": self.no_captions,
            "unavailable": self.unavailable,
            "fetch_errors": self.fetch_errors,
            "stop_reason": self.stop_reason,
            "marked": self.marked,
            "fetched_without_ranges": self.no_ranges,
            "unsure_share": self.unsure_share,
            "quality": self.quality,
            "statements": self.statements,
            "statement_words": self.statement_words,
            "statement_sources": self.statement_sources,
            "statements_skipped": self.statements_skipped,
            "index_statements": self.index_statements,
            "embedder": self.embedder,
            "expected_from_avatar_yaml": self.expected,
            "recipe_files_restored": self.recipe_restored,
        }


def _read_recipe(root: Path) -> tuple[list[Source], dict[str, list[Range]]]:
    try:
        sources = read_jsonl(root / "sources.jsonl", Source)
        has_ranges = (root / RECIPE_FILE).is_file()
        records = read_jsonl(root / RECIPE_FILE, SpeakerRanges) if has_ranges else []
    except MindFileError as error:
        raise CommandRefused(str(error), hint="run 'mindavatar avatar verify'") from error
    # A section of his own book is all his words; only talks need the speaker ranges.
    if not has_ranges and any(s.kind == "youtube" for s in sources):
        raise CommandRefused(
            f"{root / RECIPE_FILE} is missing, so the speakers of the talks cannot be applied",
            hint="run 'mindavatar avatar recipe' on the machine that has the library",
        )
    ranges = {r.source_id: sorted(r.ranges, key=lambda x: x[0]) for r in records}
    return sorted(sources, key=sort_key), ranges


def _expected(root: Path) -> dict[str, int]:
    try:
        data: Any = yaml.safe_load((root / "avatar.yaml").read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError):
        return {}
    counts = data.get("counts") if isinstance(data, dict) else None
    return {k: v for k, v in (counts or {}).items() if isinstance(v, int)}


def _guard_full_run(avatar_id: str, settings: Settings) -> None:
    folder = settings.library_dir / avatar_id
    has_sources = (folder / "sources").is_dir() and any((folder / "sources").iterdir())
    if has_sources and not (folder / STATE_FILE).is_file():
        raise CommandRefused(
            f"the library at {settings.library_dir} already holds '{avatar_id}', "
            "and a rebuild never writes over it",
            hint="use 'limit' for a trial in its own folder, or rebuild on a machine "
            "whose library has nothing for this avatar",
        )


def _trial_settings(
    avatar_id: str, settings: Settings, sources: list[Source], now: datetime
) -> tuple[Settings, Path]:
    base = settings.library_dir / avatar_id / f"_rebuild-trial-{now.strftime('%Y%m%d-%H%M%S')}"
    trial = Settings(library_dir=base / "library", avatars_dir=base / "avatars")
    trial.library_dir.mkdir(parents=True, exist_ok=True)
    (trial.library_dir / LIBRARY_MARKER).write_text("0\n", encoding="utf-8")
    shutil.copytree(settings.avatars_dir / avatar_id, trial.avatars_dir / avatar_id)
    lines = [
        json.dumps(s.model_dump(mode="json", exclude_none=True), ensure_ascii=False) + "\n"
        for s in sources
    ]
    write_text(trial.avatars_dir / avatar_id / "sources.jsonl", "".join(lines))
    return trial, base


def _register(avatar_id: str, settings: Settings, sources: list[Source]) -> int:
    known = read_library_sources(avatar_id, settings)
    added = 0
    for source in sources:
        if source.id in known:
            continue
        meta = SourceMeta.model_validate(source.model_dump() | {"state": "accepted"})
        text = json.dumps(meta.model_dump(mode="json", exclude_none=True), ensure_ascii=False)
        write_text(source_folder(settings, avatar_id, source.id) / "meta.json", text + "\n")
        added += 1
    return added


def _apply_one(folder: Path, ranges: list[Range], now: datetime) -> dict[str, float]:
    path = folder / TRANSCRIPT_FILE
    before = sha256_of(path)
    pieces = read_pieces(path)
    rows = [json.loads(x) for x in path.read_text(encoding="utf-8").split("\n") if x.strip()]
    seconds = dict.fromkeys(MARKS, 0.0)
    for row, piece in zip(rows, pieces, strict=True):
        speaker = speaker_at(ranges, (piece.start_s + piece.end_s) / 2)
        row["speaker"] = speaker
        row.pop("speaker_confidence", None)
        seconds[speaker] += max(piece.end_s - piece.start_s, 0.0)
    total = sum(seconds.values())
    share = {k: round(v / total, 4) if total else 0.0 for k, v in seconds.items()}
    text = marked_transcript_text(rows)
    saved = SpeakersFile(
        source_id=folder.name,
        batch_id=RECIPE_BATCH,
        transcript_sha256_before=before,
        transcript_sha256_after=sha256_text(text),
        pieces=len(pieces),
        chunks=len(make_chunks(pieces)),
        chunk_problems={},
        seconds={k: round(v, 3) for k, v in seconds.items()},
        share=share,
        marked_at=format_time(now),
    )
    write_text(path, text)
    record = json.dumps(saved.model_dump(mode="json"), ensure_ascii=False, indent=2) + "\n"
    write_text(folder / SPEAKERS_FILE, record)
    return seconds


def _apply_speakers(
    avatar_id: str,
    settings: Settings,
    ranges: dict[str, list[Range]],
    now: datetime,
    out: RebuildOutcome,
) -> None:
    totals = dict.fromkeys(MARKS, 0.0)
    for sid, meta in sorted(read_library_sources(avatar_id, settings).items()):
        folder = source_folder(settings, avatar_id, sid)
        if meta.state not in FETCHED or not (folder / TRANSCRIPT_FILE).is_file():
            continue
        if (folder / SPEAKERS_FILE).is_file():
            continue  # marked before: by an earlier rebuild run or by a worker
        if sid not in ranges:
            out.no_ranges.append(sid)
            continue
        for key, value in _apply_one(folder, ranges[sid], now).items():
            totals[key] += value
        out.marked += 1
    total = sum(totals.values())
    out.unsure_share = round(totals["unsure"] / total, 4) if total else 0.0


def _write_state(avatar_id: str, settings: Settings, data: dict[str, Any]) -> None:
    path = settings.library_dir / avatar_id / STATE_FILE
    write_text(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def rebuild_avatar(
    avatar_id: str,
    settings: Settings,
    make_client: Callable[[], YouTubeClient],
    make_embedder: Callable[[], Embedder],
    fetch_text: Fetch,
    *,
    pause_s: float,
    limit: int | None,
    dry_run: bool,
    now: datetime,
) -> RebuildOutcome:
    root = settings.avatars_dir / avatar_id
    if not (root / "avatar.yaml").is_file():
        require_avatar(avatar_id, settings)  # raises the usual message
    sources, ranges = _read_recipe(root)
    out = RebuildOutcome(sources_in_recipe=len(sources), expected=_expected(root))
    if limit is not None:
        sources = sources[:limit]
    youtube = [s for s in sources if s.kind == "youtube"]
    out.youtube = len(youtube)
    out.not_youtube = len(sources) - len(youtube)
    if limit is None and (settings.library_dir / LIBRARY_MARKER).is_file():
        _guard_full_run(avatar_id, settings)
    if dry_run:
        known = (
            read_library_sources(avatar_id, settings)
            if (settings.library_dir / LIBRARY_MARKER).is_file() and limit is None
            else {}
        )
        out.would_register = sum(1 for s in sources if s.id not in known)
        out.would_fetch = sum(
            1
            for s in sources
            if (s.id not in known or known[s.id].state == "accepted")
            and not (s.kind == "book" and s.rights != "public-domain")
        )
        return out

    init_library(settings.library_dir, dry_run=False)
    work = settings
    if limit is not None:
        work, out.trial_dir = _trial_settings(avatar_id, settings, sources, now)
    else:
        _write_state(avatar_id, settings, {"avatar_id": avatar_id, "started_at": format_time(now)})
    shared = work.avatars_dir / avatar_id
    saved = {
        name: (shared / name).read_bytes() for name in RECIPE_FILES if (shared / name).is_file()
    }
    try:
        out.registered = _register(avatar_id, work, sources)
        fetch = (
            fetch_captions(
                avatar_id, work, make_client(), limit=None, source_id=None, dry_run=False, now=now
            )
            if youtube
            else FetchOutcome()
        )
        out.text = fetch_text_sources(avatar_id, work, ranges, fetch_text, pause_s=pause_s, now=now)
    finally:
        # The recipe is the input of a rebuild. Recording a fetch rewrites sources.jsonl
        # (and drops videos gone from YouTube); the shared files must stay as they came.
        for name, data in saved.items():
            if (shared / name).read_bytes() != data:
                (shared / name).write_bytes(data)
                out.recipe_restored.append(name)
    metas = read_library_sources(avatar_id, work)
    out.fetched = sum(1 for m in metas.values() if m.kind == "youtube" and m.state in FETCHED)
    out.no_captions = sum(1 for m in metas.values() if m.state == "no-captions")
    out.unavailable = sum(1 for m in metas.values() if m.state == "rejected")
    out.fetch_errors = fetch.errors
    out.stop_reason = fetch.stop_reason
    _apply_speakers(avatar_id, work, ranges, now, out)
    quality = check_quality(avatar_id, work, source_id=None, dry_run=False, now=now)
    for report in quality.reports.values():
        out.quality[report.mark] = out.quality.get(report.mark, 0) + 1
    built = build_statements(avatar_id, work, source_id=None, dry_run=False)
    out.statements, out.statement_words = built.statements, built.words
    out.statement_sources = len(built.sources_used)
    out.statements_skipped = {k: len(v) for k, v in built.skipped.items()}
    plan, info = plan_build(avatar_id, work)
    if plan.statements or plan.passages:
        model = make_embedder()
        build_index(plan, info, model)
        out.index_statements, out.embedder = len(plan.statements), model.name
    if limit is None:
        _write_state(
            avatar_id,
            settings,
            {
                "avatar_id": avatar_id,
                "started_at": format_time(now),
                "finished_at": format_time(datetime.now(UTC)),
                "rate_limited": out.stop_reason == STOP_RATE_LIMITED,
                "report": out.data(),
            },
        )
    return out
