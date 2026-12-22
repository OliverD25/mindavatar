import re

from pydantic import BaseModel

from mindavatar.core.commands import Command, CommandContext, CommandRefused, Registry
from mindavatar.core.mindfile.models import AVATAR_ID_PATTERN
from mindavatar.core.result import CommandResult, Verify
from mindavatar.core.settings import load_settings
from mindavatar.core.share_gate import check_avatar


class CheckParams(BaseModel):
    avatar_id: str


def _check(params: CheckParams, ctx: CommandContext) -> CommandResult:
    settings = load_settings()
    if (
        not re.match(AVATAR_ID_PATTERN, params.avatar_id)
        or not (settings.avatars_dir / params.avatar_id).is_dir()
    ):
        raise CommandRefused(
            f"no avatar '{params.avatar_id}' in {settings.avatars_dir}",
            hint="run 'mindavatar avatar list' to see the avatars",
        )
    report = check_avatar(params.avatar_id, settings)
    checks = [c.model_dump() for c in report.checks]
    verify = Verify(passed=report.passed, checks=len(checks))
    if not report.passed:
        names = ", ".join(c.name for c in report.failed)
        raise CommandRefused(
            f"avatar '{params.avatar_id}' may not be shared: {names}",
            hint="read 'data' for the reason of each failed check",
            data=checks,
            verify=verify,
        )
    return CommandResult(data=checks, verify=verify)


def register(registry: Registry) -> None:
    registry.register(
        Command(
            name="avatar check",
            summary="The share gate: may this avatar enter the public library? Checks a measured "
            "fidelity score, the source list with links, the label, no full copyrighted text "
            "and the public-figure note.",
            risk="low",
            changes_data=False,
            params=CheckParams,
            handler=_check,
        )
    )
