"""Removal on request: take a shared avatar out of the avatars folder and remember it.

The private library is never touched: it is the user's own study (constitution, section 5).
"""

import re
import shutil
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import yaml

from mindavatar.core.commands import CommandRefused
from mindavatar.core.mindfile.models import AVATAR_ID_PATTERN
from mindavatar.core.settings import Settings
from mindavatar.core.skillgen import skill_path

REMOVED_FILE = "REMOVED.md"
REMOVAL_DOC = "docs/removal.md"

_HEADER = """# Removed avatars

These avatars were removed on request. `mindavatar avatar create` refuses their ids.
See [docs/removal.md](../docs/removal.md).

| Date | Id | Name | Reason | Issue |
|---|---|---|---|---|
"""


@dataclass(frozen=True)
class Removal:
    avatar_id: str
    name: str
    folder: Path
    files: list[str]
    log: Path
    line: str
    skill: Path | None


def removed_ids(avatars_dir: Path) -> set[str]:
    path = avatars_dir / REMOVED_FILE
    if not path.is_file():
        return set()
    rows = (line.split("|") for line in path.read_text(encoding="utf-8").splitlines())
    cells = (row[2].strip() for row in rows if len(row) > 2 and not row[0])
    return {cell for cell in cells if re.fullmatch(AVATAR_ID_PATTERN, cell)}


def _cell(text: str) -> str:
    return " ".join(text.split()).replace("|", "/")


def _name(folder: Path) -> str:
    # A broken avatar must still be removable, so this does not load the whole mind file.
    try:
        data = yaml.safe_load((folder / "avatar.yaml").read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError):
        return folder.name
    name = data.get("name") if isinstance(data, dict) else None
    return name if isinstance(name, str) else folder.name


def plan_removal(
    avatar_id: str, reason: str, issue_url: str | None, settings: Settings, today: date
) -> Removal:
    folder = settings.avatars_dir / avatar_id
    if not re.fullmatch(AVATAR_ID_PATTERN, avatar_id) or not folder.is_dir():
        raise CommandRefused(
            f"no avatar '{avatar_id}' in {settings.avatars_dir}",
            hint="run 'mindavatar avatar list' to see the avatars",
        )
    name = _name(folder)
    cells = (today.isoformat(), avatar_id, _cell(name), _cell(reason), issue_url or "-")
    skill = skill_path(settings.avatars_dir.parent, avatar_id)
    return Removal(
        avatar_id=avatar_id,
        name=name,
        folder=folder,
        files=sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file()),
        log=settings.avatars_dir / REMOVED_FILE,
        line=f"| {' | '.join(cells)} |",
        skill=skill.parent if skill.is_file() else None,
    )


def apply_removal(plan: Removal) -> None:
    # The log line goes first: if the delete fails half way, the id is already blocked.
    text = plan.log.read_text(encoding="utf-8") if plan.log.is_file() else _HEADER
    if not text.endswith("\n"):
        text += "\n"
    plan.log.write_text(f"{text}{plan.line}\n", encoding="utf-8", newline="\n")
    shutil.rmtree(plan.folder)
