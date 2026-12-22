from datetime import UTC, datetime

import yaml
from pydantic import BaseModel, Field

from mindavatar.core.commands import Command, CommandContext, CommandRefused, Registry
from mindavatar.core.result import Change, CommandResult, Verify
from mindavatar.core.settings import Settings, load_settings
from mindavatar.core.sources import require_avatar
from mindavatar.core.verify import verify_avatar
from mindavatar.readers.calls.store import DEFAULT_PAUSE_S, add_calls, read_inputs

Names = list[str]  # the `list` field below hides the builtin inside the class


class CallsParams(BaseModel):
    avatar_id: str
    url: list[str] | None = Field(
        None,
        description="A transcript page address, or a saved file written 'path|page address' "
        "(HTML or text). Repeat for more.",
    )
    list: str | None = Field(
        None, description="A text file with one item per line, as for --url; # comments."
    )
    person_name: str | None = Field(
        None, description="The speaker whose turns are kept. Default: the avatar's name."
    )
    alias: Names | None = Field(
        None, description="Another spelling of the speaker's name in the transcripts. Repeat."
    )
    pause: float = Field(
        DEFAULT_PAUSE_S, description="Seconds to wait between two page requests (0 or more)."
    )
    language: str = "en"


def person_name_of(avatar_id: str, given: str | None, settings: Settings) -> str:
    if given and given.strip():
        return given.strip()
    path = settings.avatars_dir / avatar_id / "avatar.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    name = data.get("name") if isinstance(data, dict) else None
    if not isinstance(name, str) or not name.strip():
        raise CommandRefused(f"{path} has no name", hint="give --person-name")
    return name.strip()


def _calls(params: CallsParams, ctx: CommandContext) -> CommandResult:
    if params.pause < 0:
        raise CommandRefused("pause must be 0 or more")
    settings = load_settings()
    require_avatar(params.avatar_id, settings)
    items = read_inputs(params.url or [], params.list)
    person = person_name_of(params.avatar_id, params.person_name, settings)
    results = add_calls(
        params.avatar_id,
        items,
        person,
        tuple(params.alias or ()),
        params.language,
        settings,
        dry_run=ctx.dry_run,
        pause_s=params.pause,
        now=datetime.now(UTC),
    )
    added = [r for r in results if r.status == "added"]
    changes = [
        Change.model_validate(
            {"entity": "source", "id": r.source_id, "field": "added", "from": None, "to": r.date}
        )
        for r in added
    ]
    return CommandResult(
        data={
            "person": person,
            "added": [r.source_id for r in added],
            "unchanged": [r.source_id for r in results if r.status == "unchanged"],
            "skipped": [
                {"input": r.input, "reason": r.reason} for r in results if r.status == "skipped"
            ],
            "calls": [r.model_dump(exclude_none=True) for r in results],
            "next": "run 'statements build' and 'index build' to use the new calls",
        },
        changes=changes,
    )


def _post_verify(params: CallsParams, ctx: CommandContext) -> Verify:
    report = verify_avatar(params.avatar_id, load_settings())
    return Verify(passed=report.passed, checks=len(report.checks))


def register(registry: Registry) -> None:
    registry.register(
        Command(
            name="source calls",
            summary="Read earnings call transcripts from pages or local files (HTML or text). "
            "Each page gets a plain GET with a pause between pages: no login, no paid service. "
            "The call date is taken from the page; a page with no date is skipped and reported. "
            "The text is split into turns by the speaker lines, each turn is marked person or "
            "other by the speaker name, and a source of kind 'earnings-call' (talk kind 'call') "
            "is added with a transcript whose start_s and end_s hold the piece number, not "
            "seconds. The page and the transcript stay in the private library. Calls do not use "
            "places of the talk limit. Run 'statements build' and 'index build' afterwards.",
            risk="medium",
            changes_data=True,
            params=CallsParams,
            handler=_calls,
            post_verify=_post_verify,
        )
    )
