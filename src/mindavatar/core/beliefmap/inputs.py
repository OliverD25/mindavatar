from pathlib import Path

from pydantic import BaseModel, ConfigDict, ValidationError

from mindavatar.core.commands import CommandRefused
from mindavatar.core.mindfile import MindFileError, Source, read_jsonl
from mindavatar.core.mindfile.models import NUMBERED_KINDS
from mindavatar.core.near_copies import CopyGroup, dropped_copies, find_copy_groups
from mindavatar.core.settings import Settings
from mindavatar.core.talk_rank import RankItem, best_talks


class StatementRow(BaseModel):
    # Tolerant on purpose: the statement builder may add fields (such as talk_kind).
    model_config = ConfigDict(extra="ignore")

    id: str
    source_id: str
    start_s: float | None = None
    text: str


def read_sources(avatar_id: str, settings: Settings) -> dict[str, Source]:
    path = settings.avatars_dir / avatar_id / "sources.jsonl"
    try:
        return {s.id: s for s in read_jsonl(path, Source)}
    except MindFileError as error:
        raise CommandRefused(str(error), hint="run 'mindavatar avatar verify'") from error


def usable_sources(sources: dict[str, Source], held_out: set[str]) -> dict[str, Source]:
    """Sources the map may cite: his own words, his own books too, nothing hidden for the score.

    A book about him has role about, so it never gets in.
    """
    return {sid: s for sid, s in sources.items() if s.role == "own-words" and sid not in held_out}


def limit_talks(
    usable: dict[str, Source], statements: list[StatementRow], limit: int
) -> tuple[dict[str, Source], int, list[CopyGroup]]:
    """Only the best `limit` distinct events that have statements.

    Returns the talks kept, the count of events left out by the limit, and the
    groups of near-copies (only the keeper of each group can be kept).
    Earnings calls and written pieces are not talks: they never use a place and are always kept.
    """
    calls = {sid for sid, s in usable.items() if s.kind in NUMBERED_KINDS or s.kind == "book"}
    with_text = {r.source_id for r in statements} & (set(usable) - calls)
    groups = find_copy_groups(
        {sid: usable[sid].date for sid in with_text},
        ((r.source_id, r.text) for r in statements if r.source_id in with_text),
    )
    copies = dropped_copies(groups)
    ranked = best_talks(
        [
            RankItem(
                sid,
                usable[sid].title,
                usable[sid].talk_kind,
                usable[sid].date.year,
                usable[sid].duration_s,
            )
            for sid in sorted(with_text)
        ],
        limit,
        copies,
    )
    keep = {r.id for r in ranked}
    left_out = len(with_text) - len(copies) - len(keep)
    kept = {sid: s for sid, s in usable.items() if sid in keep or sid in calls}
    return kept, left_out, groups


def read_statements(avatar_id: str, settings: Settings) -> list[StatementRow]:
    path = settings.library_dir / avatar_id / "statements.jsonl"
    if not path.is_file():
        raise CommandRefused(
            f"no statements at {path}", hint="build the statements of this avatar first"
        )
    rows: list[StatementRow] = []
    for number, line in enumerate(path.read_text(encoding="utf-8").split("\n"), start=1):
        if not line.strip():
            continue
        try:
            rows.append(StatementRow.model_validate_json(line))
        except ValidationError as error:
            raise CommandRefused(
                f"{path}:{number}: not a statement ({error.errors()[0]['msg']})",
                hint="build the statements again",
            ) from error
    return rows


def build_dir(avatar_id: str, settings: Settings) -> Path:
    return settings.library_dir / avatar_id / "map-build"
