import json
import sys
from typing import Any

import anyio
import pytest
from mcp import Client, StdioServerParameters
from pydantic import BaseModel
from typer.testing import CliRunner

from mindavatar.core.commands import (
    Command,
    CommandContext,
    CommandRefused,
    NoParams,
    Registry,
)
from mindavatar.core.describe import default_registry
from mindavatar.core.result import CommandResult
from mindavatar.doors.cli import app
from mindavatar.doors.mcp import build_server


class RenameParams(BaseModel):
    avatar_id: str
    refuse: bool = False


seen: list[CommandContext] = []


def _rename(params: RenameParams, ctx: CommandContext) -> CommandResult:
    seen.append(ctx)
    if params.refuse:
        raise CommandRefused("a rule said no", hint="ask the owner")
    return CommandResult(data={"id": params.avatar_id})


def _show(params: NoParams, ctx: CommandContext) -> CommandResult:
    return CommandResult(data=["x"])


def _registry() -> Registry:
    registry = default_registry()
    registry.register(Command("avatar rename", "Rename.", "medium", True, RenameParams, _rename))
    registry.register(Command("avatar show", "Show.", "low", False, NoParams, _show))
    return registry


def test_tools_match_the_registry() -> None:
    async def run() -> None:
        registry = _registry()
        async with Client(build_server(registry)) as client:
            tools = {t.name: t for t in (await client.list_tools()).tools}
        assert set(tools) == {c.mcp_tool for c in registry.all()}
        assert {"describe", "avatar_rename", "avatar_show"} <= set(tools)
        assert tools["avatar_rename"].description == "Rename."
        assert "dry_run" in tools["avatar_rename"].input_schema["properties"]
        assert "avatar_id" in tools["avatar_rename"].input_schema["properties"]
        assert "dry_run" not in tools["avatar_show"].input_schema.get("properties", {})

    anyio.run(run)


def test_dry_run_reaches_the_handler() -> None:
    async def run() -> None:
        seen.clear()
        async with Client(build_server(_registry())) as client:
            await client.call_tool("avatar_rename", {"avatar_id": "a", "dry_run": True})
            await client.call_tool("avatar_rename", {"avatar_id": "a"})
        assert [(c.door, c.dry_run) for c in seen] == [("mcp", True), ("mcp", False)]

    anyio.run(run)


def test_refused_command_is_a_tool_error_with_the_result() -> None:
    async def run() -> None:
        async with Client(build_server(_registry())) as client:
            result = await client.call_tool("avatar_rename", {"avatar_id": "a", "refuse": True})
        assert result.is_error
        payload = json.loads(result.content[0].text)  # type: ignore[union-attr]
        assert payload["ok"] is False
        assert payload["action"] == "avatar.rename"
        assert payload["error"] == {"message": "a rule said no", "hint": "ask the owner"}
        assert result.structured_content == payload

    anyio.run(run)


def test_unknown_tool_is_a_tool_error() -> None:
    async def run() -> None:
        async with Client(build_server(_registry())) as client:
            result = await client.call_tool("nope", {})
        assert result.is_error

    anyio.run(run)


def test_dry_run_field_clash_fails_at_start_up() -> None:
    class Clash(BaseModel):
        dry_run: bool = False

    registry = Registry()
    registry.register(Command("thing set", "Set.", "low", True, Clash, _show))
    with pytest.raises(ValueError, match="dry_run"):
        build_server(registry)


def _cli_describe_data() -> Any:
    result = CliRunner().invoke(app, ["describe", "--json"])
    assert result.exit_code == 0
    return json.loads(result.output)["data"]


def test_mcp_describe_equals_cli_describe() -> None:
    async def run() -> Any:
        async with Client(build_server(default_registry())) as client:
            result = await client.call_tool("describe", {})
        assert not result.is_error
        return json.loads(result.content[0].text)["data"]  # type: ignore[union-attr]

    assert anyio.run(run) == _cli_describe_data()


def test_mcp_is_not_a_registry_command() -> None:
    assert "mcp" not in [c["name"] for c in _cli_describe_data()]


def test_real_server_over_stdio() -> None:
    params = StdioServerParameters(command=sys.executable, args=["-m", "mindavatar.doors.mcp"])

    async def run() -> None:
        async with Client(params) as client:
            tools = [t.name for t in (await client.list_tools()).tools]
            result = await client.call_tool("describe", {})
        assert tools == [c.mcp_tool for c in default_registry().all()]
        assert json.loads(result.content[0].text)["data"] == _cli_describe_data()  # type: ignore[union-attr]

    anyio.run(run)
