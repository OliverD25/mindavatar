import re

from pydantic import BaseModel, Field

from mindavatar.core.commands import Command, CommandContext, CommandRefused, Registry
from mindavatar.core.mindfile import MindFileError, load_shared
from mindavatar.core.mindfile.models import AVATAR_ID_PATTERN
from mindavatar.core.result import Change, CommandResult
from mindavatar.core.settings import load_settings
from mindavatar.core.skillgen import render_skill, skill_path


class SkillParams(BaseModel):
    avatar_id: str = Field(description="The avatar to write the skill for.")


def _skill(params: SkillParams, ctx: CommandContext) -> CommandResult:
    settings = load_settings()
    folder = settings.avatars_dir / params.avatar_id
    if not re.match(AVATAR_ID_PATTERN, params.avatar_id) or not folder.is_dir():
        raise CommandRefused(
            f"no avatar '{params.avatar_id}' in {settings.avatars_dir}",
            hint="run 'mindavatar avatar list' to see the avatars",
        )
    try:
        manifest = load_shared(folder).manifest
    except MindFileError as error:
        raise CommandRefused(str(error), hint="run 'mindavatar avatar verify' first") from error
    path = skill_path(settings.avatars_dir.parent, params.avatar_id)
    text = render_skill(manifest)
    old = path.read_text(encoding="utf-8") if path.is_file() else None
    changed = old != text
    if changed and not ctx.dry_run:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
    changes = (
        [
            Change.model_validate(
                {
                    "entity": "skill",
                    "id": params.avatar_id,
                    "field": "file",
                    "from": None if old is None else "old text",
                    "to": str(path),
                }
            )
        ]
        if changed
        else []
    )
    return CommandResult(
        data={"avatar_id": params.avatar_id, "path": str(path), "changed": changed},
        changes=changes,
    )


def register(registry: Registry) -> None:
    registry.register(
        Command(
            name="avatar skill",
            summary="Write the project skill .claude/skills/<avatar id>/SKILL.md for one avatar: "
            "who it is, the label, the steps to call the MCP 'ask' tool, the answer rules and "
            "a command line fallback. Holds no statement or map text. Rewrites the file only "
            "when its content changes.",
            risk="low",
            changes_data=True,
            params=SkillParams,
            handler=_skill,
        )
    )
