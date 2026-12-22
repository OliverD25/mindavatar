import json
import re
from typing import Any

import pytest
from pydantic import BaseModel
from typer.testing import CliRunner

from mindavatar.core.commands import (
    Command,
    CommandContext,
    CommandFailed,
    CommandQueued,
    CommandRefused,
    NoParams,
    Registry,
)
from mindavatar.core.describe import DESCRIBE, default_registry
from mindavatar.core.result import Change, CommandResult
from mindavatar.doors.cli import app, build_app


class RenameParams(BaseModel):
    avatar_id: str
    count: int = 1
    ratio: float | None = None
    force: bool = False
    tags: list[str] = []
    mode: str = "fail"


class Seen:
    ctx: CommandContext | None = None
    params: RenameParams | None = None


def _rename(params: RenameParams, ctx: CommandContext) -> CommandResult:
    Seen.ctx, Seen.params = ctx, params
    if params.mode == "fail":
        raise CommandFailed("it broke", hint="try again")
    if params.mode == "refuse":
        raise CommandRefused("a rule said no")
    if params.mode == "queue":
        raise CommandQueued("exc-1", "needs the owner")
    if params.mode == "crash":
        raise RuntimeError("boom")
    if params.mode == "notok":
        return CommandResult(ok=False)
    change = Change.model_validate(
        {"entity": "avatar", "id": params.avatar_id, "field": "name", "from": "a", "to": "b"}
    )
    return CommandResult(data={"n": params.count}, changes=[change])


def _show(params: NoParams, ctx: CommandContext) -> CommandResult:
    return CommandResult(data=["x"])


def _test_registry() -> Registry:
    registry = default_registry()
    registry.register(
        Command(
            name="avatar rename",
            summary="Rename an avatar.",
            risk="medium",
            changes_data=True,
            params=RenameParams,
            handler=_rename,
        )
    )
    registry.register(
        Command(
            name="avatar show",
            summary="Show an avatar.",
            risk="low",
            changes_data=False,
            params=NoParams,
            handler=_show,
        )
    )
    return registry


def _invoke(args: list[str]) -> Any:
    return CliRunner().invoke(build_app(_test_registry()), args)


def test_registry_lists_describe() -> None:
    names = [c.name for c in default_registry().all()]
    assert "describe" in names
    assert names == sorted(names)


def test_duplicate_name_fails() -> None:
    registry = default_registry()
    with pytest.raises(ValueError, match="already registered"):
        registry.register(DESCRIBE)


def test_noun_and_verb_clash_fails() -> None:
    registry = _test_registry()
    registry.register(
        Command("widget", "Widget.", "low", False, NoParams, _show),
    )
    with pytest.raises(ValueError, match="clashes"):
        registry.register(Command("widget now", "Widget.", "low", False, NoParams, _show))


def test_derived_names() -> None:
    command = _test_registry().get("avatar rename")
    assert command.cli == "mindavatar avatar rename"
    assert command.mcp_tool == "avatar_rename"
    assert DESCRIBE.mcp_tool == "describe"


def test_describe_matches_registry() -> None:
    registry = _test_registry()
    result = DESCRIBE.handler(NoParams(), CommandContext(registry=registry, door="cli"))
    by_name = {item["name"]: item for item in result.data}
    assert set(by_name) == {c.name for c in registry.all()}
    assert {"describe", "avatar rename", "avatar show"} <= set(by_name)
    rename = by_name["avatar rename"]
    assert rename["cli"] == "mindavatar avatar rename"
    assert rename["mcp_tool"] == "avatar_rename"
    assert rename["risk"] == "medium"
    assert rename["changes_data"] is True
    assert rename["dry_run"] is True
    assert rename["inputs"] == RenameParams.model_json_schema()
    assert by_name["avatar show"]["dry_run"] is False


def test_describe_json_from_the_real_cli() -> None:
    result = CliRunner().invoke(app, ["describe", "--json"])
    assert result.exit_code == 0
    payload = json.loads(result.output)
    assert payload["ok"] is True
    assert payload["action"] == "describe"
    assert [c["name"] for c in payload["data"]] == [c.name for c in default_registry().all()]
    assert payload["verify"] is None
    assert payload["audit_id"] is None


def test_json_is_the_default_when_not_a_terminal() -> None:
    result = CliRunner().invoke(app, ["describe"])
    assert json.loads(result.output)["ok"] is True


def _help(args: list[str]) -> str:
    return re.sub(r"\s+", " ", _invoke([*args, "--help"]).output)


def test_dry_run_only_on_changing_commands() -> None:
    assert "--dry-run" in _help(["avatar", "rename"])
    assert "--dry-run" not in _help(["avatar", "show"])
    assert "--dry-run" not in _help(["describe"])
    for args in (["avatar", "rename"], ["avatar", "show"], ["describe"]):
        assert "--json" in _help(args)


def test_options_exist() -> None:
    text = _help(["avatar", "rename"])
    for option in ("--avatar-id", "--count", "--ratio", "--force", "--no-force", "--tags"):
        assert option in text


def test_required_and_typed_options_are_enforced() -> None:
    assert _invoke(["avatar", "rename"]).exit_code == 2
    assert _invoke(["avatar", "rename", "--avatar-id", "a", "--count", "x"]).exit_code == 2
    assert _invoke(["avatar", "rename", "--avatar-id", "a", "--ratio", "x"]).exit_code == 2


def test_params_and_dry_run_reach_the_handler() -> None:
    result = _invoke(
        ["avatar", "rename", "--avatar-id", "a1", "--count", "3", "--ratio", "0.5", "--force",
         "--tags", "x", "--tags", "y", "--mode", "ok", "--dry-run"]
    )  # fmt: skip
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["dry_run"] is True
    assert payload["action"] == "avatar.rename"
    assert payload["data"] == {"n": 3}
    assert payload["changes"] == [
        {"entity": "avatar", "id": "a1", "field": "name", "from": "a", "to": "b"}
    ]
    assert Seen.ctx is not None and Seen.ctx.dry_run and Seen.ctx.door == "cli"
    assert Seen.params == RenameParams(
        avatar_id="a1", count=3, ratio=0.5, force=True, tags=["x", "y"], mode="ok"
    )


def test_dry_run_is_off_without_the_flag() -> None:
    result = _invoke(["avatar", "rename", "--avatar-id", "a1", "--mode", "ok"])
    assert json.loads(result.output)["dry_run"] is False


@pytest.mark.parametrize(
    ("mode", "code"),
    [("ok", 0), ("fail", 1), ("crash", 1), ("notok", 1), ("refuse", 2), ("queue", 3)],
)
def test_exit_codes(mode: str, code: int) -> None:
    result = _invoke(["avatar", "rename", "--avatar-id", "a1", "--mode", mode])
    assert result.exit_code == code
    payload = json.loads(result.output)
    assert payload["ok"] is (code == 0)
    if mode == "queue":
        assert payload["exception_id"] == "exc-1"
    if mode == "fail":
        assert payload["error"] == {"message": "it broke", "hint": "try again"}
    if mode == "crash":
        assert "boom" in payload["error"]["message"]


def test_unsupported_field_type_fails_at_startup() -> None:
    class Bad(BaseModel):
        pair: tuple[int, int]

    registry = Registry()
    registry.register(Command("bad one", "Bad.", "low", False, Bad, _show))
    with pytest.raises(TypeError, match="not supported"):
        build_app(registry)


def test_version_still_works() -> None:
    result = CliRunner().invoke(app, ["--version"])
    assert result.exit_code == 0
    assert result.output.strip() == "mindavatar 0.0.1"
