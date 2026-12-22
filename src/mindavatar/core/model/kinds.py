import re
from dataclasses import dataclass, field
from typing import Literal

from pydantic import BaseModel

ModelHint = Literal["cheap", "normal", "strong"]

_NAME = re.compile(r"^[a-z][a-z0-9]*(-[a-z0-9]+)*$")


class KindError(Exception):
    pass


@dataclass(frozen=True)
class JobKind:
    name: str
    instructions: str
    input_model: type[BaseModel]
    output_model: type[BaseModel]
    model_hint: ModelHint


@dataclass
class KindRegistry:
    _kinds: dict[str, JobKind] = field(default_factory=dict)

    def register(self, kind: JobKind) -> JobKind:
        if not _NAME.match(kind.name):
            raise KindError(f"bad job kind name {kind.name!r}: use lower case words with dashes")
        if kind.name in self._kinds:
            raise KindError(f"job kind {kind.name!r} is already registered")
        self._kinds[kind.name] = kind
        return kind

    def get(self, name: str) -> JobKind:
        try:
            return self._kinds[name]
        except KeyError:
            known = ", ".join(sorted(self._kinds)) or "none"
            raise KindError(f"unknown job kind {name!r} (registered: {known})") from None

    def all(self) -> list[JobKind]:
        return sorted(self._kinds.values(), key=lambda k: k.name)


# Tests replace this with a fresh registry; the functions below read it at call time.
KINDS = KindRegistry()


def register_kind(kind: JobKind) -> JobKind:
    return KINDS.register(kind)


def get_kind(name: str) -> JobKind:
    return KINDS.get(name)
