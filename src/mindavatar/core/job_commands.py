from pathlib import Path

from pydantic import BaseModel

from mindavatar.core.commands import (
    Command,
    CommandContext,
    CommandRefused,
    NoParams,
    Registry,
)
from mindavatar.core.model.batches import (
    Batch,
    BatchError,
    batch_status,
    list_batches,
    load_batch,
    parse_results_file,
    pending_items,
    submit_results,
)
from mindavatar.core.model.kinds import KindError, get_kind
from mindavatar.core.result import Change, CommandResult
from mindavatar.core.settings import load_settings


class BatchParams(BaseModel):
    batch_id: str


class NextParams(BatchParams):
    limit: int = 20
    offset: int = 0


class SubmitParams(BatchParams):
    results_file: str
    worker: str = "unknown"
    # A correction: the new output replaces the old one. The old line stays in
    # results.jsonl, so the change can be read back.
    replace: bool = False


def _batch(batch_id: str) -> Batch:
    try:
        return load_batch(batch_id, load_settings())
    except BatchError as err:
        raise CommandRefused(str(err), hint="run 'mindavatar job list' to see the batches") from err


def _list(params: NoParams, ctx: CommandContext) -> CommandResult:
    rows = [
        {**b.model_dump(), "status": batch_status(b).model_dump()}
        for b in list_batches(load_settings())
    ]
    return CommandResult(data=rows)


def _show(params: BatchParams, ctx: CommandContext) -> CommandResult:
    batch = _batch(params.batch_id)
    try:
        kind = get_kind(batch.kind)
    except KindError as err:
        raise CommandRefused(
            str(err), hint="this code does not know the kind of the batch"
        ) from err
    data = {
        "batch": batch.model_dump(),
        "status": batch_status(batch).model_dump(),
        "instructions": kind.instructions,
        "model_hint": kind.model_hint,
        "input_schema": kind.input_model.model_json_schema(),
        "output_schema": kind.output_model.model_json_schema(),
    }
    return CommandResult(data=data)


def _next(params: NextParams, ctx: CommandContext) -> CommandResult:
    if params.limit < 1:
        raise CommandRefused("limit must be 1 or more")
    if params.offset < 0:
        raise CommandRefused("offset must be 0 or more")
    batch = _batch(params.batch_id)
    items = pending_items(batch, params.limit, params.offset)
    remaining = batch_status(batch).pending - len(items)
    data = {"items": [i.model_dump() for i in items], "remaining": remaining}
    return CommandResult(data=data)


def _submit(params: SubmitParams, ctx: CommandContext) -> CommandResult:
    batch = _batch(params.batch_id)
    path = Path(params.results_file)
    if not path.is_file():
        raise CommandRefused(f"no results file at {path}")
    try:
        results, bad_lines = parse_results_file(path)
        outcome = submit_results(batch, results, params.worker, ctx.dry_run, replace=params.replace)
    except (BatchError, KindError) as err:
        raise CommandRefused(str(err)) from err
    outcome.rejected = [*bad_lines, *outcome.rejected]
    data = outcome.model_dump()
    if not outcome.accepted and outcome.rejected:
        raise CommandRefused(
            f"every item was rejected ({len(outcome.rejected)})",
            hint="read 'data.rejected' for the reason of each item, fix them and submit again",
            data=data,
        )
    changes = [
        Change.model_validate(
            {
                "entity": "job_batch",
                "id": batch.batch_id,
                "field": f"result:{item_id}",
                "from": "submitted" if params.replace else None,
                "to": "replaced" if params.replace else "submitted",
            }
        )
        for item_id in outcome.accepted
    ]
    return CommandResult(data=data, changes=changes)


def register(registry: Registry) -> None:
    registry.register(
        Command(
            name="job list",
            summary="List the model job batches with their kind, avatar, note and status counts.",
            risk="low",
            changes_data=False,
            params=NoParams,
            handler=_list,
        )
    )
    registry.register(
        Command(
            name="job show",
            summary="Show one batch: its status, the worker instructions and the schemas.",
            risk="low",
            changes_data=False,
            params=BatchParams,
            handler=_show,
        )
    )
    registry.register(
        Command(
            name="job next",
            summary="Give a worker the next pending items of a batch and how many remain.",
            risk="low",
            changes_data=False,
            params=NextParams,
            handler=_next,
        )
    )
    registry.register(
        Command(
            name="job submit",
            summary=(
                "Submit the results of a worker from a JSON Lines file; rejects bad items. "
                "--replace corrects items that already have an output."
            ),
            risk="medium",
            changes_data=True,
            params=SubmitParams,
            handler=_submit,
        )
    )
