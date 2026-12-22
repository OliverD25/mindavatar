import json
from datetime import date
from typing import Any, Literal

import pytest
from pydantic import BaseModel
from typer.testing import CliRunner

from mindavatar.core.commands import Command, CommandContext, Registry
from mindavatar.core.result import CommandResult
from mindavatar.doors.cli import build_app
from mindavatar.doors.mcp import tool_schema

Color = Literal["red", "green"]


class PickParams(BaseModel):
    color: Color
    shade: Color | None = None
    day: date
    until: date | None = None


seen: list[PickParams] = []


def _pick(params: PickParams, ctx: CommandContext) -> CommandResult:
    seen.append(params)
    return CommandResult(data={"day": params.day.isoformat()})


def _command() -> Command:
    return Command("thing pick", "Pick.", "medium", True, PickParams, _pick)


def _invoke(*args: str) -> Any:
    registry = Registry()
    registry.register(_command())
    seen.clear()
    return CliRunner().invoke(build_app(registry), ["thing", "pick", *args])


GOOD = ("--color", "red", "--day", "2024-03-05")


def test_help_shows_the_choices_and_the_date_format() -> None:
    text = _invoke("--help").output
    assert "red|green" in text and "YYYY-MM-DD" in text


def test_good_values_reach_the_handler_typed() -> None:
    result = _invoke(*GOOD, "--shade", "green", "--until", "2025-01-02")
    assert result.exit_code == 0, result.output
    assert seen == [
        PickParams(color="red", shade="green", day=date(2024, 3, 5), until=date(2025, 1, 2))
    ]


@pytest.mark.parametrize(
    ("args", "field"),
    [
        (("--color", "blue", "--day", "2024-03-05"), "--color"),
        ((*GOOD, "--shade", "blue"), "--shade"),
        (("--color", "red", "--day", "tomorrow"), "--day"),
        (("--color", "red", "--day", "2024-02-30"), "--day"),
        (("--color", "red", "--day", "1700000000"), "--day"),
        (("--color", "red", "--day", "2024-03-05T10:00:00"), "--day"),
        ((*GOOD, "--until", "05.03.2024"), "--until"),
    ],
)
def test_wrong_values_are_refused_before_the_handler(args: tuple[str, ...], field: str) -> None:
    result = _invoke(*args, "--dry-run")
    assert result.exit_code == 2
    payload = json.loads(result.output)
    assert payload["ok"] is False and payload["action"] == "thing.pick"
    assert payload["dry_run"] is True
    assert field in payload["error"]["message"] and payload["error"]["hint"] is None
    assert seen == []


def test_the_mcp_schema_shows_the_enum_and_the_date_format() -> None:
    props = tool_schema(_command())["properties"]
    assert props["color"]["enum"] == ["red", "green"]
    assert {"enum": ["red", "green"], "type": "string"} in props["shade"]["anyOf"]
    assert props["day"] == {"format": "date", "title": "Day", "type": "string"}
    assert {"format": "date", "type": "string"} in props["until"]["anyOf"]
