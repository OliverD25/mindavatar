from datetime import UTC, datetime

from pydantic import BaseModel, Field

from mindavatar.core.commands import Command, CommandContext, CommandRefused, Registry
from mindavatar.core.result import Change, CommandResult, Verify
from mindavatar.core.settings import load_settings
from mindavatar.core.sources import require_avatar
from mindavatar.core.verify import verify_avatar
from mindavatar.readers.calls.call_commands import person_name_of
from mindavatar.readers.calls.store import DEFAULT_PAUSE_S, read_inputs
from mindavatar.readers.written.store import add_written

Names = list[str]  # the `list` field below hides the builtin inside the class


class WrittenParams(BaseModel):
    avatar_id: str
    url: list[str] | None = Field(
        None,
        description="A page address, or a saved file written 'path|page address' (HTML or text) "
        "of a piece written BY the person. Repeat for more.",
    )
    list: str | None = Field(
        None, description="A text file with one item per line, as for --url; # comments."
    )
    person_name: str | None = Field(None, description="The author. Default: the avatar's name.")
    alias: Names | None = Field(
        None, description="Another spelling of the author's name in a Q&A. Repeat."
    )
    pause: float = Field(
        DEFAULT_PAUSE_S, description="Seconds to wait between two page requests (0 or more)."
    )
    language: str = "en"


def _written(params: WrittenParams, ctx: CommandContext) -> CommandResult:
    if params.pause < 0:
        raise CommandRefused("pause must be 0 or more")
    settings = load_settings()
    require_avatar(params.avatar_id, settings)
    items = read_inputs(params.url or [], params.list)
    person = person_name_of(params.avatar_id, params.person_name, settings)
    results = add_written(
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


def _post_verify(params: WrittenParams, ctx: CommandContext) -> Verify:
    report = verify_avatar(params.avatar_id, load_settings())
    return Verify(passed=report.passed, checks=len(report.checks))


def register(registry: Registry) -> None:
    registry.register(
        Command(
            name="source written",
            summary="Read pieces written BY the person (articles, letters, op-eds, blog posts, "
            "written Q&A) from pages or local files. Each page gets a plain GET with a pause "
            "between pages: no login, no paid service. The main text is kept without menus, "
            "footers, related links and comments; in a Q&A only the lines marked with his name "
            "are kept. The date is taken from the page; a page with no date is skipped and "
            "reported. A source of kind 'article' (talk kind 'written') is added with numbered "
            "pieces (start_s and end_s hold the piece number). The page and the text stay in the "
            "private library. Written pieces use no places of the talk limit. Run 'statements "
            "build' and 'index build' afterwards.",
            risk="medium",
            changes_data=True,
            params=WrittenParams,
            handler=_written,
            post_verify=_post_verify,
        )
    )
