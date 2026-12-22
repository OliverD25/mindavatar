import json
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from mindavatar.core.commands import CommandRefused
from mindavatar.core.settings import Settings


class OwnSection(BaseModel):
    """One numbered section of a public-domain text written by the person himself."""

    model_config = ConfigDict(extra="forbid")

    source_id: str
    book: int
    section: int
    text: str


def own_dir(settings: Settings, avatar_id: str) -> Path:
    return settings.library_dir / avatar_id / "own"


def read_own_sections(avatar_id: str, settings: Settings) -> dict[str, OwnSection]:
    """All own-text sections of the avatar's private library, by source id."""
    found: dict[str, OwnSection] = {}
    root = own_dir(settings, avatar_id)
    if not root.is_dir():
        return found
    for path in sorted(root.glob("*/sections.jsonl")):
        with path.open(encoding="utf-8") as handle:
            for number, line in enumerate(handle, start=1):
                if not line.strip():
                    continue
                try:
                    section = OwnSection.model_validate(json.loads(line))
                except ValueError as error:
                    raise CommandRefused(f"{path}:{number}: not a section ({error})") from error
                found[section.source_id] = section
    return found
