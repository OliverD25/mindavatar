from pydantic import BaseModel, Field

from mindavatar.core.audit import now_utc
from mindavatar.core.commands import Command, CommandContext, Registry
from mindavatar.core.holdout import (
    DEFAULT_SEED,
    DEFAULT_SHARE,
    HOLDOUT_FILE,
    HoldoutUnit,
    pick_holdout,
)
from mindavatar.core.result import Change, CommandResult, Verify
from mindavatar.core.settings import load_settings
from mindavatar.core.verify import verify_avatar


class HoldoutParams(BaseModel):
    avatar_id: str
    share: float = Field(DEFAULT_SHARE, description="The share of the candidate talks kept back.")
    seed: int = Field(DEFAULT_SEED, description="The same seed gives the same pick.")
    replace: bool = Field(False, description="Replace an existing holdout.json.")
    unit: HoldoutUnit = Field(
        "talk",
        description="'talk' hides interviews and panels; 'passage' hides sections of the "
        "person's own book (for a book author with no interviews), spread over its books.",
    )


def _pick(params: HoldoutParams, ctx: CommandContext) -> CommandResult:
    settings = load_settings()
    existed = (settings.avatars_dir / params.avatar_id / HOLDOUT_FILE).exists()
    plan, path = pick_holdout(
        params.avatar_id,
        settings,
        share=params.share,
        seed=params.seed,
        replace=params.replace,
        dry_run=ctx.dry_run,
        today=now_utc().date(),
        unit=params.unit,
    )
    data = {
        "candidates": plan.candidates,
        "picked": len(plan.picked),
        "source_ids": plan.picked,
        "per_year": plan.per_year,
        "grouped_by": plan.grouped_by,
        "unit": params.unit,
        "seed": params.seed,
        "share": params.share,
        "file": str(path) if path else None,
    }
    changes = []
    if path is not None:
        changes.append(
            Change.model_validate(
                {
                    "entity": "avatar",
                    "id": params.avatar_id,
                    "field": HOLDOUT_FILE,
                    "from": "present" if existed else None,
                    "to": len(plan.picked),
                }
            )
        )
    return CommandResult(data=data, changes=changes)


def _post_verify(params: HoldoutParams, ctx: CommandContext) -> Verify | None:
    report = verify_avatar(params.avatar_id, load_settings())
    return Verify(passed=report.passed, checks=len(report.checks))


def register(registry: Registry) -> None:
    registry.register(
        Command(
            name="holdout pick",
            summary="Keep about a tenth of the good, speaker-marked interviews and panels back "
            "for the stage 4 test, spread over the years with a fixed seed, and write "
            "holdout.json (ids only). With unit 'passage' it hides a tenth of the sections of "
            "the person's own book instead, spread over its books. Refuses to overwrite one unless "
            "replace is set.",
            risk="medium",
            changes_data=True,
            params=HoldoutParams,
            handler=_pick,
            post_verify=_post_verify,
        )
    )
