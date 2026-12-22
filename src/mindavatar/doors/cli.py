import inspect
import json
import sys
from typing import Annotated, Any

import typer

import mindavatar
from mindavatar.core.commands import Command, Registry
from mindavatar.core.describe import default_registry
from mindavatar.core.execute import EXIT_REFUSED, execute
from mindavatar.core.result import CommandResult, ErrorInfo
from mindavatar.doors.cli_options import collect_params, refusal, signature_params


def build_app(registry: Registry) -> typer.Typer:
    app = typer.Typer(no_args_is_help=True)
    app.callback()(_root)
    groups: dict[str, typer.Typer] = {}
    for command in registry.all():
        words = command.name.split(" ")
        if len(words) == 1:
            app.command(name=words[0], help=command.summary)(_callback(registry, command))
            continue
        noun, verb = words
        if noun not in groups:
            groups[noun] = typer.Typer(no_args_is_help=True)
            app.add_typer(groups[noun], name=noun)
        groups[noun].command(name=verb, help=command.summary)(_callback(registry, command))
    app.command(name="mcp", help="Run the MCP server on stdio (a door, not an action).")(_mcp)
    return app


def _mcp() -> None:
    from mindavatar.doors.mcp import main

    main()


def _show_version(value: bool) -> None:
    if value:
        typer.echo(f"mindavatar {mindavatar.__version__}")
        raise typer.Exit()


def _root(
    version: Annotated[
        bool,
        typer.Option("--version", callback=_show_version, is_eager=True, help="Show the version."),
    ] = False,
) -> None:
    """MindAvatar: AI avatars of public figures."""


def _use_utf8() -> None:
    # A Windows pipe defaults to a legacy code page that cannot print most
    # video titles, and the command crashed after its work was already done.
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors="replace")


def _callback(registry: Registry, command: Command) -> Any:
    def run(**kwargs: Any) -> None:
        as_json = kwargs.pop("json")
        dry_run = kwargs.pop("dry_run", False)
        params = collect_params(command.params, kwargs)
        problem = refusal(command.params, params)
        if problem:
            result = CommandResult(
                ok=False,
                action=command.action,
                dry_run=dry_run and command.changes_data,
                error=ErrorInfo(message=problem),
            )
            code = EXIT_REFUSED
        else:
            result, code = execute(registry, command, params, door="cli", dry_run=dry_run)
        _use_utf8()
        typer.echo(_render(result, as_json or not sys.stdout.isatty()))
        raise typer.Exit(code)

    params = signature_params(command.params)
    params.append(_flag("json", "Print JSON."))
    if command.changes_data:
        params.append(_flag("dry_run", "Show what would change; change nothing."))
    run.__signature__ = inspect.Signature(params)  # type: ignore[attr-defined]
    return run


def _flag(name: str, help_text: str) -> inspect.Parameter:
    return inspect.Parameter(
        name,
        inspect.Parameter.KEYWORD_ONLY,
        annotation=Annotated[bool, typer.Option("--" + name.replace("_", "-"), help=help_text)],
        default=False,
    )


def _render(result: CommandResult, as_json: bool) -> str:
    if as_json:
        return json.dumps(result.to_json_dict(), ensure_ascii=False, indent=2)
    if not result.ok:
        text = f"{result.action}: failed: {result.error.message if result.error else ''}"
        if result.error and result.error.hint:
            text += f"\nHint: {result.error.hint}"
        return text
    lines = [f"{result.action}: ok" + (" (dry run)" if result.dry_run else "")]
    lines += [f"  {c.entity} {c.id}: {c.field} {c.from_!r} -> {c.to!r}" for c in result.changes]
    data = result.data
    if isinstance(data, list) and all(isinstance(i, dict) and "name" in i for i in data):
        lines += [f"  {i['name']}: {i.get('summary', '')}" for i in data]
    elif data is not None:
        lines.append(json.dumps(data, ensure_ascii=False, indent=2))
    return "\n".join(lines)


app = build_app(default_registry())
