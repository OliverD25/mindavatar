import re
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field

from mindavatar.core.commands import (
    Command,
    CommandContext,
    CommandRefused,
    NoParams,
    Registry,
)
from mindavatar.core.label import LABEL
from mindavatar.core.mindfile import MindFileError, load_shared
from mindavatar.core.mindfile.load import MAP_FILES
from mindavatar.core.mindfile.models import (
    AVATAR_ID_PATTERN,
    AvatarManifest,
)
from mindavatar.core.removal import REMOVAL_DOC, REMOVED_FILE, removed_ids
from mindavatar.core.result import Change, CommandResult, Verify
from mindavatar.core.settings import LIBRARY_MARKER, load_settings
from mindavatar.core.verify import verify_avatar


class VerifyParams(BaseModel):
    avatar_id: str


class CreateParams(BaseModel):
    avatar_id: str = Field(description="lowercase letters, digits and hyphens")
    name: str
    summary: str
    public_figure_note: str
    born: int | None = None
    died: int | None = None
    rights: str = Field("recipe", description="one of: recipe, public-domain")
    language: str = "en"


def _entry(folder: Path, library: Path) -> dict[str, Any]:
    entry: dict[str, Any] = {"id": folder.name, "local_part": (library / folder.name).is_dir()}
    try:
        avatar = load_shared(folder)
    except MindFileError as error:
        return {**entry, "error": str(error)}
    return {
        **entry,
        "name": avatar.manifest.name,
        "rights": avatar.manifest.rights,
        "sources": len(avatar.sources),
        "quotes": len(avatar.quotes),
        "has_score": avatar.score is not None,
    }


def _list(params: NoParams, ctx: CommandContext) -> CommandResult:
    settings = load_settings()
    folders = (
        sorted(p for p in settings.avatars_dir.iterdir() if p.is_dir())
        if settings.avatars_dir.is_dir()
        else []
    )
    return CommandResult(data=[_entry(f, settings.library_dir) for f in folders])


def _verify(params: VerifyParams, ctx: CommandContext) -> CommandResult:
    settings = load_settings()
    if (
        not re.match(AVATAR_ID_PATTERN, params.avatar_id)
        or not (settings.avatars_dir / params.avatar_id).is_dir()
    ):
        raise CommandRefused(
            f"no avatar '{params.avatar_id}' in {settings.avatars_dir}",
            hint="run 'mindavatar avatar list' to see the avatars",
        )
    report = verify_avatar(params.avatar_id, settings)
    checks = [c.model_dump() for c in report.checks]
    verify = Verify(passed=report.passed, checks=len(checks))
    if not report.passed:
        names = ", ".join(c.name for c in report.failed)
        raise CommandRefused(
            f"avatar '{params.avatar_id}' failed {len(report.failed)} check(s): {names}",
            hint="read 'data' for the message of each failed check",
            data=checks,
            verify=verify,
        )
    return CommandResult(data=checks, verify=verify)


def _create(params: CreateParams, ctx: CommandContext) -> CommandResult:
    settings = load_settings()
    manifest = AvatarManifest.model_validate(
        {
            "format_version": 0,
            **params.model_dump(exclude={"avatar_id"}),
            "id": params.avatar_id,
            "label": LABEL,
        }
    )
    shared = settings.avatars_dir / params.avatar_id
    local = settings.library_dir / params.avatar_id
    if not (settings.library_dir / LIBRARY_MARKER).is_file():
        raise CommandRefused(
            f"no library at {settings.library_dir}", hint="run 'mindavatar library init' first"
        )
    if params.avatar_id in removed_ids(settings.avatars_dir):
        raise CommandRefused(
            f"avatar '{params.avatar_id}' was removed on request "
            f"(listed in {settings.avatars_dir / REMOVED_FILE})",
            hint=f"see {REMOVAL_DOC}: it comes back only if the person asks",
        )
    if shared.exists() or local.exists():
        raise CommandRefused(
            f"avatar '{params.avatar_id}' already exists ({shared} or {local})",
            hint="pick another id, or work on the existing avatar",
        )
    if not ctx.dry_run:
        (shared / "map").mkdir(parents=True)
        (local / "sources").mkdir(parents=True)
        dumped = manifest.model_dump(mode="json", exclude_none=True, exclude={"built", "counts"})
        _write(shared / "avatar.yaml", yaml.safe_dump(dumped, sort_keys=False, allow_unicode=True))
        _write(shared / "sources.jsonl", "")
        _write(shared / "quotes.jsonl", "")
        for field, filename in MAP_FILES.items():
            heading = field.replace("_", " ").capitalize()
            _write(shared / "map" / filename, f"# {heading}\n\nNot built yet.\n")
    changes = [
        Change.model_validate(
            {
                "entity": "avatar",
                "id": params.avatar_id,
                "field": part,
                "from": None,
                "to": str(path),
            }
        )
        for part, path in (("shared_part", shared), ("local_part", local))
    ]
    return CommandResult(data={"avatar_id": params.avatar_id}, changes=changes)


def _write(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8", newline="\n")


def _post_verify_created(params: CreateParams, ctx: CommandContext) -> Verify:
    report = verify_avatar(params.avatar_id, load_settings())
    return Verify(passed=report.passed, checks=len(report.checks))


def register(registry: Registry) -> None:
    registry.register(
        Command(
            name="avatar list",
            summary="List the avatars in the avatars folder, with counts and local-part state.",
            risk="low",
            changes_data=False,
            params=NoParams,
            handler=_list,
        )
    )
    registry.register(
        Command(
            name="avatar verify",
            summary="Check the rules of the mind file format across the files of one avatar.",
            risk="low",
            changes_data=False,
            params=VerifyParams,
            handler=_verify,
        )
    )
    registry.register(
        Command(
            name="avatar create",
            summary="Create a new, empty avatar: a valid shared part and a local library folder.",
            risk="medium",
            changes_data=True,
            params=CreateParams,
            handler=_create,
            post_verify=_post_verify_created,
        )
    )
