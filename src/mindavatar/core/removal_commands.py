from pydantic import BaseModel, Field

from mindavatar.core.audit import now_utc
from mindavatar.core.commands import Command, CommandContext, Registry
from mindavatar.core.removal import apply_removal, plan_removal, removed_ids
from mindavatar.core.result import Change, CommandResult, Verify
from mindavatar.core.settings import load_settings


class RemoveParams(BaseModel):
    avatar_id: str
    reason: str = Field(
        pattern=r"\S",
        description="Why it is removed. It is written to the public REMOVED.md: "
        "no private details.",
    )
    issue_url: str | None = Field(
        None, pattern=r"^https://[^\s|]+$", description="The link of the removal request."
    )


def _remove(params: RemoveParams, ctx: CommandContext) -> CommandResult:
    plan = plan_removal(
        params.avatar_id,
        params.reason,
        params.issue_url,
        load_settings(),
        now_utc().date(),
    )
    if not ctx.dry_run:
        apply_removal(plan)
    changes = [
        Change.model_validate(
            {"entity": "avatar", "id": plan.avatar_id, "field": field, "from": old, "to": new}
        )
        for field, old, new in (
            ("shared_part", str(plan.folder), None),
            (plan.log.name, None, plan.line),
        )
    ]
    warnings = []
    if plan.skill is not None:
        warnings.append(
            f"The skill folder {plan.skill} still names this avatar. Delete it in the same commit."
        )
    return CommandResult(
        data={"avatar_id": plan.avatar_id, "name": plan.name, "files": plan.files},
        changes=changes,
        warnings=warnings,
    )


def _post_verify(params: RemoveParams, ctx: CommandContext) -> Verify:
    avatars = load_settings().avatars_dir
    checks = [
        not (avatars / params.avatar_id).exists(),
        params.avatar_id in removed_ids(avatars),
    ]
    return Verify(passed=all(checks), checks=len(checks))


def register(registry: Registry) -> None:
    registry.register(
        Command(
            name="avatar remove",
            summary="Remove a shared avatar on request: delete its folder in the avatars folder "
            "and add a line to REMOVED.md, so 'avatar create' refuses the id. The private "
            "library is not touched. Cannot be undone here; only git history brings it back.",
            risk="high",
            changes_data=True,
            params=RemoveParams,
            handler=_remove,
            post_verify=_post_verify,
        )
    )
