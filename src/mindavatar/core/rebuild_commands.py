from datetime import UTC, datetime

from pydantic import BaseModel, Field

from mindavatar.core.commands import Command, CommandContext, CommandRefused, Registry
from mindavatar.core.index import embedder
from mindavatar.core.rebuild import rebuild_avatar
from mindavatar.core.result import Change, CommandResult, Verify
from mindavatar.core.settings import load_settings
from mindavatar.core.verify import verify_avatar
from mindavatar.readers.calls import store as calls_store
from mindavatar.readers.calls.store import DEFAULT_PAUSE_S
from mindavatar.readers.youtube import youtube_commands
from mindavatar.readers.youtube.captions import RATE_LIMITED_MESSAGE, STOP_RATE_LIMITED

PAUSE_S = DEFAULT_PAUSE_S


def fetch_page(url: str) -> str:
    return calls_store.fetch_text(url)


class RebuildParams(BaseModel):
    avatar_id: str
    limit: int | None = Field(
        None,
        description="A trial: only the first this many sources by date, in its own "
        "_rebuild-trial-* folder with its own library and recipe copy.",
    )


def _rebuild(params: RebuildParams, ctx: CommandContext) -> CommandResult:
    if params.limit is not None and params.limit < 1:
        raise CommandRefused("limit must be 1 or more", hint="leave it out for a full run")
    out = rebuild_avatar(
        params.avatar_id,
        load_settings(),
        youtube_commands.make_client,
        embedder.make_embedder,
        fetch_page,
        pause_s=PAUSE_S,
        limit=params.limit,
        dry_run=ctx.dry_run,
        now=datetime.now(UTC),
    )
    data = out.data()
    if ctx.dry_run:
        data |= {"would_register": out.would_register, "would_fetch": out.would_fetch}
        return CommandResult(data=data)
    warnings: list[str] = []
    if out.stop_reason == STOP_RATE_LIMITED:
        warnings.append(RATE_LIMITED_MESSAGE + " The rebuild goes on where it stopped.")
    elif out.stop_reason is not None:
        warnings.append(f"The caption fetch stopped early ({out.stop_reason}).")
    if out.recipe_restored:
        warnings.append(
            f"Recording the fetch changed {', '.join(out.recipe_restored)}; "
            "the recipe files were put back as they came."
        )
    if out.text.needs_own_copy:
        warnings.append(
            f"{len(out.text.needs_own_copy)} sources are copyrighted books that are never "
            "fetched; each owner needs his own copy (book add)."
        )
    if out.text.stopped:
        warnings.append("A page site said too many requests; the rest of the pages wait.")
    if out.no_ranges:
        warnings.append(
            f"{len(out.no_ranges)} fetched sources have no speaker ranges in the recipe, "
            "so they give no statements."
        )
    changes = [
        Change.model_validate(
            {
                "entity": "avatar",
                "id": params.avatar_id,
                "field": "rebuild",
                "from": None,
                "to": {"statements": out.statements, "index_statements": out.index_statements},
            }
        )
    ]
    return CommandResult(data=data, changes=changes, warnings=warnings)


def _post_verify(params: RebuildParams, ctx: CommandContext) -> Verify | None:
    if params.limit is not None:
        return None
    report = verify_avatar(params.avatar_id, load_settings())
    return Verify(passed=report.passed, checks=len(report.checks))


def register(registry: Registry) -> None:
    registry.register(
        Command(
            name="avatar rebuild",
            summary="Rebuild an avatar's library part from its shared recipe on a machine "
            "that has nothing for it: register the sources, fetch the YouTube captions, put "
            "the speaker ranges of speakers.jsonl on the pieces, read earnings calls and "
            "written pieces from their pages and public-domain books by the person from "
            "Project Gutenberg (a copyrighted book is counted, never fetched), then run the "
            "quality check, "
            "the statements and the index. No model job and no speech-to-text; the belief map "
            "is used as it is. Goes on where a stopped run stopped; 'limit' makes a trial in "
            "its own folder.",
            risk="medium",
            changes_data=True,
            params=RebuildParams,
            handler=_rebuild,
            post_verify=_post_verify,
        )
    )
