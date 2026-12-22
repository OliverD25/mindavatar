import json
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from mindavatar.core.commands import CommandRefused
from mindavatar.core.mindfile.models import DatePrecision, SourceMeta
from mindavatar.core.model.batches import (
    BatchError,
    JobItem,
    batch_status,
    create_batch,
    load_batch,
    read_results,
)
from mindavatar.core.result import Change
from mindavatar.core.settings import Settings
from mindavatar.core.sources import read_library_sources, redate_sources, require_avatar
from mindavatar.readers.youtube.dates_kind import KIND_NAME, DatesIn, DatesOut
from mindavatar.readers.youtube.find import read_candidates
from mindavatar.readers.youtube.plan import find_dir

DESCRIPTION_CHARS = 1500
ASKED_STATES = ("accepted", "fetched", "transcribed")


class Checked(BaseModel):
    batch_id: str
    talk_date: str | None
    precision: DatePrecision | None
    changed: bool


def checked_path(settings: Settings, avatar_id: str) -> Path:
    return settings.library_dir / avatar_id / "dates" / "checked.json"


def read_checked(settings: Settings, avatar_id: str) -> dict[str, Checked]:
    path = checked_path(settings, avatar_id)
    if not path.is_file():
        return {}
    raw = json.loads(path.read_text(encoding="utf-8"))
    return {k: Checked.model_validate(v) for k, v in raw.items()}


def _write_checked(settings: Settings, avatar_id: str, checked: dict[str, Checked]) -> Path:
    path = checked_path(settings, avatar_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {k: v.model_dump() for k, v in sorted(checked.items())}
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(
        json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n"
    )
    temp.replace(path)
    return path


@dataclass
class PrepareOutcome:
    batch_id: str | None
    asked: int
    skipped_already_checked: int
    skipped_other: int
    next_step: str


@dataclass
class ApplyOutcome:
    batch_id: str
    results: int
    pending: int
    changed: list[Change] = field(default_factory=list)
    changed_sources: list[str] = field(default_factory=list)
    not_earlier: list[str] = field(default_factory=list)
    no_date: int = 0
    files_written: list[Path] = field(default_factory=list)


def prepare(avatar_id: str, settings: Settings, dry_run: bool) -> PrepareOutcome:
    require_avatar(avatar_id, settings)
    metas = read_library_sources(avatar_id, settings)
    candidates = read_candidates(find_dir(settings, avatar_id) / "candidates.jsonl")
    checked = read_checked(settings, avatar_id)
    items: list[JobItem] = []
    done = other = 0
    for meta in sorted(metas.values(), key=lambda m: m.id):
        if meta.kind != "youtube" or meta.state not in ASKED_STATES:
            other += 1
        elif meta.id in checked or meta.upload_date is not None:
            done += 1
        else:
            c = candidates.get(meta.id.removeprefix("yt-"))
            description = (c.description or "")[:DESCRIPTION_CHARS] if c else ""
            value = DatesIn(
                source_id=meta.id,
                title=meta.title,
                channel=meta.publisher,
                upload_date=meta.date.isoformat(),
                description=description or None,
            )
            items.append(JobItem(item_id=meta.id, input=value.model_dump()))
    if not items:
        return PrepareOutcome(None, 0, done, other, "Nothing to ask: every source is checked.")
    try:
        batch = create_batch(
            KIND_NAME, items, avatar_id, f"talk dates for {avatar_id}", settings, dry_run
        )
    except BatchError as err:
        raise CommandRefused(str(err)) from err
    batch_id = None if dry_run else batch.batch_id
    step = (
        f"A worker must work batch {batch.batch_id}; then run source dates with batch_id."
        if not dry_run
        else "Run again without dry_run to make the batch."
    )
    return PrepareOutcome(batch_id, len(items), done, other, step)


def _talk_period_is_earlier(talk: date, precision: DatePrecision, upload: date) -> bool:
    if precision == "year":
        return talk.year < upload.year
    if precision == "month":
        return (talk.year, talk.month) < (upload.year, upload.month)
    return talk < upload


def apply(avatar_id: str, batch_id: str, settings: Settings, dry_run: bool) -> ApplyOutcome:
    require_avatar(avatar_id, settings)
    try:
        batch = load_batch(batch_id, settings)
    except BatchError as err:
        raise CommandRefused(str(err), hint="run 'mindavatar job list'") from err
    if batch.kind != KIND_NAME or batch.avatar_id != avatar_id:
        raise CommandRefused(
            f"batch {batch_id} is not a '{KIND_NAME}' batch of avatar '{avatar_id}'",
            hint="use the batch that 'source dates' made for this avatar",
        )
    metas = read_library_sources(avatar_id, settings)
    results = read_results(batch)
    outcome = ApplyOutcome(
        batch_id=batch_id, results=len(results), pending=batch_status(batch).pending
    )
    new_dates: dict[str, tuple[date, DatePrecision]] = {}
    checked = read_checked(settings, avatar_id)
    for source_id, out in sorted(results.items()):
        assert isinstance(out, DatesOut)
        meta: SourceMeta | None = metas.get(source_id)
        if meta is None or source_id in checked:
            continue
        changed = False
        if out.talk_date is None or out.precision is None:
            outcome.no_date += 1
        elif meta.upload_date is None and _talk_period_is_earlier(
            date.fromisoformat(out.talk_date), out.precision, meta.date
        ):
            new_dates[source_id] = (date.fromisoformat(out.talk_date), out.precision)
            changed = True
        else:
            outcome.not_earlier.append(source_id)
        checked[source_id] = Checked(
            batch_id=batch_id, talk_date=out.talk_date, precision=out.precision, changed=changed
        )
    outcome.changed = redate_sources(avatar_id, new_dates, settings, dry_run)
    outcome.changed_sources = sorted(new_dates)
    if not dry_run and results:
        outcome.files_written.append(_write_checked(settings, avatar_id, checked))
    return outcome


def outcome_data(outcome: ApplyOutcome) -> dict[str, Any]:
    return {
        "batch_id": outcome.batch_id,
        "results": outcome.results,
        "still_pending": outcome.pending,
        "changed_dates": len(outcome.changed_sources),
        "changed_sources": outcome.changed_sources,
        "no_date_given": outcome.no_date,
        "date_not_earlier": outcome.not_earlier,
    }
