import json
from collections import Counter
from pathlib import Path

from pydantic import BaseModel

from mindavatar.core.commands import CommandRefused
from mindavatar.core.holdout import held_out_ids
from mindavatar.core.mindfile import SourceMeta, Statement, TranscriptPiece
from mindavatar.core.own_sections import OwnSection, read_own_sections
from mindavatar.core.settings import Settings
from mindavatar.core.sources import read_library_sources, require_avatar
from mindavatar.core.speakers import read_pieces, read_speakers_file, source_folder, write_text
from mindavatar.core.transcript_quality import read_quality

MAX_GAP_S = 8.0  # a longer silence between two pieces of his is a new thought
MAX_WORDS = 150
MIN_WORDS = 8  # shorter statements are fillers like "yeah, right"
STATEMENTS_FILE = "statements.jsonl"


class StatementsOutcome(BaseModel):
    statements: int
    words: int
    sources_used: list[str]
    dropped_short: int
    skipped: dict[str, list[str]]
    path: Path | None


def statements_path(avatar_id: str, settings: Settings, source_id: str | None) -> Path:
    name = STATEMENTS_FILE if source_id is None else f"statements.test-{source_id}.jsonl"
    return settings.library_dir / avatar_id / name


def _words(text: str) -> int:
    return len(text.split())


def cut_statements(meta: SourceMeta, pieces: list[TranscriptPiece]) -> tuple[list[Statement], int]:
    """Join consecutive pieces of the person; returns the statements and the count dropped short."""
    statements: list[Statement] = []
    used: Counter[int] = Counter()
    dropped = 0
    run: list[TranscriptPiece] = []

    def flush() -> None:
        nonlocal dropped
        if not run:
            return
        text = " ".join(p.text.strip() for p in run if p.text.strip())
        if _words(text) < MIN_WORDS:
            dropped += 1
        else:
            start = int(run[0].start_s)
            used[start] += 1
            suffix = "" if used[start] == 1 else f"-{used[start]}"
            statements.append(
                Statement(
                    id=f"{meta.id}-{start}{suffix}",
                    source_id=meta.id,
                    date=meta.date,
                    start_s=run[0].start_s,
                    end_s=run[-1].end_s,
                    text=text,
                    talk_kind=meta.talk_kind,
                )
            )
        run.clear()

    size = 0
    for piece in pieces:
        if piece.speaker != "person":
            flush()
            size = 0
            continue
        words = _words(piece.text)
        if run and (piece.start_s - run[-1].end_s > MAX_GAP_S or size + words > MAX_WORDS):
            flush()
            size = 0
        run.append(piece)
        size += words
    flush()
    return statements, dropped


def own_section_statement(meta: SourceMeta, section: OwnSection) -> Statement:
    """A numbered section of a public-domain text he wrote is one statement, never cut."""
    return Statement(
        id=meta.id,
        source_id=meta.id,
        date=meta.date,
        text=section.text,
        talk_kind=meta.talk_kind,
    )


def _skip_reason(
    avatar_id: str,
    sid: str,
    meta: SourceMeta,
    held: set[str],
    settings: Settings,
    own: dict[str, OwnSection],
) -> str | None:
    folder = source_folder(settings, avatar_id, sid)
    if meta.state == "rejected":
        return "rejected"
    if meta.role != "own-words":
        return "not own words"
    if sid in held:
        return "held out"
    if sid in own:
        return None if meta.rights == "public-domain" else "own text not public-domain"
    if not (folder / "transcript.jsonl").is_file():
        return "no transcript"
    if read_speakers_file(folder) is None:
        return "speakers not marked"
    quality = read_quality(avatar_id, sid, settings)
    if quality is None or quality.mark != "good":
        return "quality not good"
    return None


def build_statements(
    avatar_id: str, settings: Settings, *, source_id: str | None, dry_run: bool
) -> StatementsOutcome:
    require_avatar(avatar_id, settings)
    metas = read_library_sources(avatar_id, settings)
    if source_id is not None and source_id not in metas:
        raise CommandRefused(
            f"no source '{source_id}' in the library of '{avatar_id}'",
            hint="run 'mindavatar source list' to see the sources",
        )
    chosen = [source_id] if source_id is not None else sorted(metas)
    held = held_out_ids(avatar_id, settings)
    own = read_own_sections(avatar_id, settings)
    skipped: dict[str, list[str]] = {}
    built: list[Statement] = []
    used: list[str] = []
    dropped = 0
    for sid in chosen:
        reason = _skip_reason(avatar_id, sid, metas[sid], held, settings, own)
        if reason is not None:
            skipped.setdefault(reason, []).append(sid)
            continue
        if sid in own:
            found = [own_section_statement(metas[sid], own[sid])]
        else:
            pieces = read_pieces(source_folder(settings, avatar_id, sid) / "transcript.jsonl")
            found, short = cut_statements(metas[sid], pieces)
            dropped += short
        if found:
            used.append(sid)
            built += found
        else:
            skipped.setdefault("no statements left", []).append(sid)
    path = statements_path(avatar_id, settings, source_id)
    if not dry_run:
        lines = [
            json.dumps(s.model_dump(mode="json", exclude_none=True), ensure_ascii=False) + "\n"
            for s in built
        ]
        write_text(path, "".join(lines))
    return StatementsOutcome(
        statements=len(built),
        words=sum(_words(s.text) for s in built),
        sources_used=used,
        dropped_short=dropped,
        skipped=skipped,
        path=None if dry_run else path,
    )
