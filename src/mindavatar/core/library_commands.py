from pathlib import Path

from pydantic import BaseModel

from mindavatar.core.commands import Command, CommandContext, NoParams, Registry
from mindavatar.core.library import init_library, library_status
from mindavatar.core.result import Change, CommandResult
from mindavatar.core.settings import load_settings


class InitParams(BaseModel):
    path: str | None = None


def _init(params: InitParams, ctx: CommandContext) -> CommandResult:
    path = Path(params.path) if params.path else load_settings().library_dir
    outcome = init_library(path, ctx.dry_run)
    changes = [
        Change.model_validate(
            {"entity": "library", "id": outcome.path, "field": name, "from": None, "to": "created"}
        )
        for name in outcome.created
    ]
    return CommandResult(
        data=outcome.model_dump(), changes=changes, audit_library=Path(outcome.path)
    )


def _status(params: NoParams, ctx: CommandContext) -> CommandResult:
    return CommandResult(data=library_status(load_settings().library_dir).model_dump())


def register(registry: Registry) -> None:
    registry.register(
        Command(
            name="library init",
            summary="Create the private library folder with its own git history.",
            risk="medium",
            changes_data=True,
            params=InitParams,
            handler=_init,
        )
    )
    registry.register(
        Command(
            name="library status",
            summary="Show where the library is, its git state and its remote.",
            risk="low",
            changes_data=False,
            params=NoParams,
            handler=_status,
        )
    )
