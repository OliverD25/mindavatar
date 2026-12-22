from typing import Any

from pydantic import BaseModel, Field

from mindavatar.core.commands import Command, CommandContext, Registry
from mindavatar.core.result import Change, CommandResult, Verify
from mindavatar.core.settings import load_settings
from mindavatar.core.verify import verify_avatar
from mindavatar.readers.youtube import dates


class DatesParams(BaseModel):
    avatar_id: str
    batch_id: str | None = Field(
        None,
        description="The batch a worker has finished. Leave it out to make a new batch; "
        "give it to write the dates from its results.",
    )


def _dates(params: DatesParams, ctx: CommandContext) -> CommandResult:
    settings = load_settings()
    if params.batch_id is None:
        prepared = dates.prepare(params.avatar_id, settings, ctx.dry_run)
        data: dict[str, Any] = {
            "step": "prepare",
            "batch_id": prepared.batch_id,
            "asked": prepared.asked,
            "skipped_already_checked": prepared.skipped_already_checked,
            "skipped_other": prepared.skipped_other,
            "next_step": prepared.next_step,
        }
        return CommandResult(data=data)
    applied = dates.apply(params.avatar_id, params.batch_id, settings, ctx.dry_run)
    data = {"step": "apply", **dates.outcome_data(applied)}
    changes = list(applied.changed)
    changes += [
        Change.model_validate(
            {
                "entity": "dates",
                "id": p.relative_to(settings.library_dir).as_posix(),
                "field": "file",
                "from": None,
                "to": "written",
            }
        )
        for p in applied.files_written
    ]
    return CommandResult(data=data, changes=changes)


def _dates_verify(params: DatesParams, ctx: CommandContext) -> Verify | None:
    if params.batch_id is None:
        return None
    report = verify_avatar(params.avatar_id, load_settings())
    return Verify(passed=report.passed, checks=len(report.checks))


def register(registry: Registry) -> None:
    registry.register(
        Command(
            name="source dates",
            summary="Find the real date of each talk, not the upload date. Without batch_id it "
            "makes a job batch with the title, description and upload date of each YouTube "
            "source; a cheap model worker answers it. With batch_id it writes the earlier talk "
            "dates into the sources (the old date moves to upload_date in meta.json) and says "
            "how many dates changed. Use dry_run first.",
            risk="medium",
            changes_data=True,
            params=DatesParams,
            handler=_dates,
            post_verify=_dates_verify,
        )
    )
