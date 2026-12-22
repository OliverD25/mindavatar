import json
import re
import secrets
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field, ValidationError

from mindavatar.core.audit import format_time, now_utc
from mindavatar.core.model.kinds import get_kind
from mindavatar.core.settings import Settings

JOBS_FOLDER = "_jobs"
BATCH_ID_PATTERN = re.compile(r"^b_\d{8}_[0-9a-f]{8}$")


class BatchError(Exception):
    pass


class Batch(BaseModel):
    batch_id: str
    kind: str
    avatar_id: str | None
    created: str
    note: str
    total: int
    folder: Path = Field(exclude=True)

    @property
    def items_file(self) -> Path:
        return self.folder / "items.jsonl"

    @property
    def results_file(self) -> Path:
        return self.folder / "results.jsonl"

    @property
    def skipped_file(self) -> Path:
        return self.folder / "skipped.jsonl"


class JobItem(BaseModel):
    item_id: str
    input: Any


class SubmittedResult(BaseModel):
    item_id: str
    output: Any = None
    error: str | None = None


class Rejected(BaseModel):
    item_id: str | None
    reason: str


class SubmitOutcome(BaseModel):
    accepted: list[str] = []
    rejected: list[Rejected] = []


class BatchStatus(BaseModel):
    total: int
    done: int
    errors: int
    pending: int
    skipped: int = 0


def _lines(path: Path) -> list[str]:
    # Not splitlines(): transcript text may hold U+2028, which json.dumps leaves raw.
    text = path.read_text(encoding="utf-8")
    return [line.rstrip("\r") for line in text.split("\n") if line.strip()]


def _append(path: Path, records: Sequence[dict[str, Any]]) -> None:
    text = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records)
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def _write(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8", newline="\n")


def jobs_dir(settings: Settings) -> Path:
    return settings.library_dir / JOBS_FOLDER


def create_batch(
    kind_name: str,
    items: Sequence[JobItem],
    avatar_id: str | None,
    note: str,
    settings: Settings,
    dry_run: bool,
) -> Batch:
    kind = get_kind(kind_name)
    if not settings.library_dir.is_dir():
        raise BatchError(f"no library at {settings.library_dir}; run 'mindavatar library init'")
    if not items:
        raise BatchError("a batch needs at least one item")
    if "\n" in note or "\r" in note:
        raise BatchError("the note must be one line")
    seen: set[str] = set()
    records: list[dict[str, Any]] = []
    for item in items:
        if not item.item_id.strip() or item.item_id != item.item_id.strip():
            raise BatchError(f"bad item_id {item.item_id!r}: not empty, no space around it")
        if item.item_id in seen:
            raise BatchError(f"duplicate item_id {item.item_id!r}")
        seen.add(item.item_id)
        try:
            value = kind.input_model.model_validate(item.input)
        except ValidationError as err:
            raise BatchError(f"item {item.item_id!r} fails the input model: {err}") from err
        records.append({"item_id": item.item_id, "input": value.model_dump(mode="json")})
    now = now_utc()
    batch_id = f"b_{now:%Y%m%d}_{secrets.token_hex(4)}"
    batch = Batch(
        batch_id=batch_id,
        kind=kind_name,
        avatar_id=avatar_id,
        created=format_time(now),
        note=note,
        total=len(records),
        folder=jobs_dir(settings) / batch_id,
    )
    if dry_run:
        return batch
    batch.folder.mkdir(parents=True)
    _append(batch.items_file, records)
    _write(batch.results_file, "")
    # Written last: a folder without batch.json is an unfinished batch and is not listed.
    _write(batch.folder / "batch.json", json.dumps(batch.model_dump(), ensure_ascii=False) + "\n")
    return batch


def load_batch(batch_id: str, settings: Settings) -> Batch:
    if not BATCH_ID_PATTERN.match(batch_id):
        raise BatchError(f"bad batch id {batch_id!r}: it looks like b_20261215_1a2b3c4d")
    folder = jobs_dir(settings) / batch_id
    record = folder / "batch.json"
    if not record.is_file():
        raise BatchError(f"no batch {batch_id!r} in {jobs_dir(settings)}")
    try:
        return Batch.model_validate(
            {**json.loads(record.read_text(encoding="utf-8")), "folder": folder}
        )
    except (ValueError, ValidationError) as err:
        raise BatchError(f"batch.json of {batch_id!r} is broken: {err}") from err


def list_batches(settings: Settings) -> list[Batch]:
    root = jobs_dir(settings)
    if not root.is_dir():
        return []
    batches: list[Batch] = []
    for folder in sorted(root.iterdir()):
        if folder.is_dir() and (folder / "batch.json").is_file():
            try:
                batches.append(load_batch(folder.name, settings))
            except BatchError:
                continue
    return batches


def read_items(batch: Batch) -> list[JobItem]:
    return [JobItem.model_validate_json(line) for line in _lines(batch.items_file)]


def _latest(batch: Batch) -> dict[str, dict[str, Any]]:
    latest: dict[str, dict[str, Any]] = {}
    if batch.results_file.is_file():
        for line in _lines(batch.results_file):
            record = json.loads(line)
            latest[record["item_id"]] = record
    return latest


def _skipped(batch: Batch) -> set[str]:
    if not batch.skipped_file.is_file():
        return set()
    return {json.loads(line)["item_id"] for line in _lines(batch.skipped_file)}


def pending_items(
    batch: Batch,
    limit: int | None = None,
    offset: int = 0,
    *,
    include_skipped: bool = False,
) -> list[JobItem]:
    # The offset counts positions in the batch, done or not, so workers that
    # run at the same time get slices that do not move when another one submits.
    latest = _latest(batch)
    skipped = set() if include_skipped else _skipped(batch)
    items = read_items(batch)[max(offset, 0) :]
    pending = [i for i in items if i.item_id not in latest and i.item_id not in skipped]
    return pending if limit is None else pending[: max(limit, 0)]


def skip_items(batch: Batch, item_ids: Sequence[str], dry_run: bool) -> list[str]:
    """Take pending items out of the work: `job next` skips them, they no longer count."""
    pending = {i.item_id for i in pending_items(batch)}
    chosen = [i for i in dict.fromkeys(item_ids) if i in pending]
    if chosen and not dry_run:
        stamp = format_time(now_utc())
        _append(batch.skipped_file, [{"item_id": i, "skipped": stamp} for i in chosen])
    return chosen


def batch_status(batch: Batch) -> BatchStatus:
    latest = _latest(batch)
    skipped = len(_skipped(batch) - latest.keys())
    errors = sum(1 for r in latest.values() if r.get("error") is not None)
    done = len(latest) - errors
    return BatchStatus(
        total=batch.total,
        done=done,
        errors=errors,
        pending=batch.total - len(latest) - skipped,
        skipped=skipped,
    )


def read_results(batch: Batch) -> dict[str, BaseModel]:
    kind = get_kind(batch.kind)
    return {
        item_id: kind.output_model.model_validate(record["output"])
        for item_id, record in _latest(batch).items()
        if record.get("output") is not None
    }


def parse_results_file(path: Path) -> tuple[list[SubmittedResult], list[Rejected]]:
    results: list[SubmittedResult] = []
    rejected: list[Rejected] = []
    for number, line in enumerate(path.read_text(encoding="utf-8").split("\n"), start=1):
        if not line.strip():
            continue
        try:
            results.append(SubmittedResult.model_validate_json(line))
        except ValidationError as err:
            reason = err.errors()[0]["msg"] if err.errors() else "invalid"
            rejected.append(Rejected(item_id=None, reason=f"line {number}: {reason}"))
    return results, rejected


def submit_results(
    batch: Batch,
    results: Sequence[SubmittedResult],
    worker: str,
    dry_run: bool,
    *,
    replace: bool = False,
) -> SubmitOutcome:
    kind = get_kind(batch.kind)
    known = {item.item_id for item in read_items(batch)}
    state = {k: v.get("error") is None for k, v in _latest(batch).items()}
    outcome = SubmitOutcome()
    lines: list[dict[str, Any]] = []
    for result in results:
        replaces = bool(state.get(result.item_id))
        reason = _reject_reason(result, known, {} if replace else state)
        output: dict[str, Any] | None = None
        if reason is None and result.error is None:
            try:
                output = kind.output_model.model_validate(result.output).model_dump(mode="json")
            except ValidationError as err:
                reason = f"output fails the output model: {err}"
        if reason is not None:
            outcome.rejected.append(Rejected(item_id=result.item_id, reason=reason))
            continue
        state[result.item_id] = result.error is None
        outcome.accepted.append(result.item_id)
        lines.append(
            {
                "item_id": result.item_id,
                **({"output": output} if result.error is None else {"error": result.error}),
                "submitted": format_time(now_utc()),
                "worker": worker,
                **({"replaced": True} if replaces else {}),
            }
        )
    if lines and not dry_run:
        _append(batch.results_file, lines)
    return outcome


def _reject_reason(result: SubmittedResult, known: set[str], state: dict[str, bool]) -> str | None:
    if result.item_id not in known:
        return "unknown item_id"
    if state.get(result.item_id):
        return "this item already has an output"
    has_output = result.output is not None
    if has_output == (result.error is not None):
        return "give exactly one of output and error"
    if result.error is not None and not result.error.strip():
        return "the error text is empty"
    return None
