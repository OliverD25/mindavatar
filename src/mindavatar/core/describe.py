import importlib
import pkgutil
from typing import Any

from mindavatar.core.commands import Command, CommandContext, NoParams, Registry
from mindavatar.core.result import CommandResult


def _describe(params: NoParams, ctx: CommandContext) -> CommandResult:
    commands: list[dict[str, Any]] = [
        {
            "name": c.name,
            "cli": c.cli,
            "mcp_tool": c.mcp_tool,
            "summary": c.summary,
            "risk": c.risk,
            "changes_data": c.changes_data,
            "dry_run": c.changes_data,
            "inputs": c.params.model_json_schema(),
        }
        for c in ctx.registry.all()
    ]
    return CommandResult(data=commands)


DESCRIBE = Command(
    name="describe",
    summary="List every command with its inputs, risk and whether it changes data.",
    risk="low",
    changes_data=False,
    params=NoParams,
    handler=_describe,
)


def default_registry() -> Registry:
    # Every module named *_commands registers itself, so tasks that add
    # commands in parallel never edit this file.
    import mindavatar

    registry = Registry()
    registry.register(DESCRIBE)
    names = sorted(
        m.name
        for m in pkgutil.walk_packages(mindavatar.__path__, "mindavatar.")
        if m.name.rsplit(".", 1)[-1].endswith("_commands")
    )
    for name in names:
        importlib.import_module(name).register(registry)
    return registry
