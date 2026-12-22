from mindavatar.core.commands import Command, CommandContext, CommandRefused, NoParams, Registry
from mindavatar.core.doctor import run_doctor
from mindavatar.core.result import CommandResult
from mindavatar.core.settings import load_settings


def _doctor(params: NoParams, ctx: CommandContext) -> CommandResult:
    checks = run_doctor(load_settings())
    summary = {s: sum(1 for c in checks if c.status == s) for s in ("ok", "warn", "fail")}
    data = {"checks": [c.model_dump() for c in checks], "summary": summary}
    failed = [c for c in checks if c.status == "fail"]
    if failed:
        names = ", ".join(c.name for c in failed)
        raise CommandRefused(
            f"This machine is not ready. Failed checks: {names}.",
            hint="Run the fix command of each failed check, then run doctor again.",
            data=data,
        )
    return CommandResult(data=data)


def register(registry: Registry) -> None:
    registry.register(
        Command(
            name="doctor",
            summary="Check that this machine has the tools for fetching and transcribing.",
            risk="low",
            changes_data=False,
            params=NoParams,
            handler=_doctor,
        )
    )
