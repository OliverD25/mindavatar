import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel

from mindavatar.core.result import CommandResult, Verify

Risk = Literal["low", "medium", "high"]
Door = Literal["cli", "mcp"]

_NAME = re.compile(r"^[a-z][a-z0-9]*( [a-z][a-z0-9]*)?$")


class CommandFailed(Exception):
    def __init__(
        self,
        message: str,
        hint: str | None = None,
        data: Any = None,
        verify: Verify | None = None,
    ) -> None:
        super().__init__(message)
        self.hint = hint
        self.data = data
        self.verify = verify


class CommandRefused(CommandFailed):
    """A rule or a check said no."""


class CommandQueued(CommandFailed):
    """The action went to the exceptions queue for the owner."""

    def __init__(self, exception_id: str, message: str, hint: str | None = None) -> None:
        super().__init__(message, hint)
        self.exception_id = exception_id


class NoParams(BaseModel):
    pass


@dataclass(frozen=True)
class CommandContext:
    registry: "Registry"
    door: Door
    dry_run: bool = False


@dataclass(frozen=True)
class Command:
    name: str
    summary: str
    risk: Risk
    changes_data: bool
    params: type[BaseModel]
    handler: Callable[[Any, CommandContext], CommandResult]
    post_verify: Callable[[Any, CommandContext], Verify | None] | None = None

    @property
    def action(self) -> str:
        return self.name.replace(" ", ".")

    @property
    def cli(self) -> str:
        return f"mindavatar {self.name}"

    @property
    def mcp_tool(self) -> str:
        return self.name.replace(" ", "_")


@dataclass
class Registry:
    _commands: dict[str, Command] = field(default_factory=dict)

    def register(self, command: Command) -> Command:
        if not _NAME.match(command.name):
            raise ValueError(f"bad command name {command.name!r}: use one or two lowercase words")
        if command.name in self._commands:
            raise ValueError(f"command {command.name!r} is already registered")
        words = command.name.split(" ")
        for other in self._commands:
            other_words = other.split(" ")
            if words[0] == other_words[0] and len(words) != len(other_words):
                raise ValueError(
                    f"{command.name!r} clashes with {other!r}: a name is a verb or a noun, not both"
                )
        self._commands[command.name] = command
        return command

    def get(self, name: str) -> Command:
        return self._commands[name]

    def all(self) -> list[Command]:
        return sorted(self._commands.values(), key=lambda c: c.name)
