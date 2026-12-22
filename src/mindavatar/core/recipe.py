"""The speaker marks of the recipe: who speaks when, as time ranges with no words.

Marking speakers takes hours of model work. With the ranges in the shared part, another
machine fetches the captions and applies them without a model.
"""

import bisect
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict

from mindavatar.core.commands import CommandRefused
from mindavatar.core.mindfile import MindFileError, Source, TranscriptPiece, read_jsonl
from mindavatar.core.settings import Settings
from mindavatar.core.sources import read_library_sources, require_avatar
from mindavatar.core.speakers import (
    TRANSCRIPT_FILE,
    is_marked,
    read_pieces,
    read_speakers_file,
    sha256_of,
    source_folder,
    write_text,
)

RECIPE_FILE = "speakers.jsonl"
Mark = Literal["person", "other", "unsure"]


class SpeakerRanges(BaseModel):
    model_config = ConfigDict(extra="forbid")

    format_version: Literal[0]
    source_id: str
    ranges: list[tuple[float, float, Mark]]


@dataclass
class RecipePlan:
    path: Path
    records: list[SpeakerRanges] = field(default_factory=list)
    skipped: dict[str, list[str]] = field(default_factory=dict)
    lost: list[str] = field(default_factory=list)  # in the old file, not in the new one

    @property
    def text(self) -> str:
        return "".join(
            json.dumps(r.model_dump(mode="json"), separators=(",", ":")) + "\n"
            for r in self.records
        )


def speaker_at(ranges: list[tuple[float, float, Mark]], moment: float) -> Mark:
    """The speaker of the last range that starts at or before the moment, if it has not ended."""
    starts = [r[0] for r in ranges]
    at = bisect.bisect_right(starts, moment) - 1
    if at < 0 or moment > ranges[at][1]:
        return "unsure"
    return ranges[at][2]


def merge_ranges(pieces: list[TranscriptPiece]) -> list[tuple[float, float, Mark]]:
    """One range for each run of consecutive pieces with the same speaker."""
    ranges: list[tuple[float, float, Mark]] = []
    for piece in pieces:
        start, end = round(piece.start_s, 3), round(piece.end_s, 3)
        if ranges and ranges[-1][2] == piece.speaker:
            ranges[-1] = (ranges[-1][0], max(ranges[-1][1], end), piece.speaker)
        else:
            ranges.append((start, end, piece.speaker))
    return ranges


def plan_recipe(avatar_id: str, settings: Settings) -> RecipePlan:
    require_avatar(avatar_id, settings)
    root = settings.avatars_dir / avatar_id
    plan = RecipePlan(root / RECIPE_FILE)
    try:
        sources = read_jsonl(root / "sources.jsonl", Source)
        old = read_jsonl(plan.path, SpeakerRanges) if plan.path.is_file() else []
    except MindFileError as error:
        raise CommandRefused(str(error), hint="run 'mindavatar avatar verify'") from error
    metas = read_library_sources(avatar_id, settings)
    # Held-out sources are included: the other machine needs their marks to score.
    for sid in sorted(s.id for s in sources):
        meta = metas.get(sid)
        folder = source_folder(settings, avatar_id, sid)
        transcript = folder / TRANSCRIPT_FILE
        if meta is not None and meta.state == "rejected":
            reason = "rejected"
        elif read_speakers_file(folder) is None or not transcript.is_file():
            reason = "no speaker marks"
        elif not is_marked(folder, sha256_of(transcript)):
            reason = "transcript changed since marking"
        else:
            ranges = merge_ranges(read_pieces(transcript))
            plan.records.append(SpeakerRanges(format_version=0, source_id=sid, ranges=ranges))
            continue
        plan.skipped.setdefault(reason, []).append(sid)
    kept = {r.source_id for r in plan.records}
    plan.lost = [r.source_id for r in old if r.source_id not in kept]
    return plan


def write_recipe(plan: RecipePlan) -> None:
    write_text(plan.path, plan.text)
