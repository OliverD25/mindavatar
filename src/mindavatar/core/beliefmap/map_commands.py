from pathlib import Path

from pydantic import BaseModel, Field

from mindavatar.core.beliefmap.build import STATE_FILE, BuildState, MapBuilder
from mindavatar.core.beliefmap.inputs import build_dir
from mindavatar.core.commands import Command, CommandContext, Registry
from mindavatar.core.result import Change, CommandResult, Verify
from mindavatar.core.settings import load_settings
from mindavatar.core.verify import verify_avatar


class MapBuildParams(BaseModel):
    avatar_id: str
    batch_id: str | None = Field(
        None,
        description="The batch a worker has finished. It must be the one this build waits for; "
        "leave it out to let the build find it.",
    )
    new: bool = Field(
        False,
        description="Start a new build after a finished one. Without it a finished build "
        "does nothing.",
    )
    reuse_digests: bool = Field(
        False,
        description="With new: start from the talk digests of the finished build instead of "
        "a new digest batch. A digest covers one source only, so the digests of sources "
        "hidden or dropped since are simply left out.",
    )


def _change(entity: str, id_: str, field: str, to: str) -> Change:
    return Change.model_validate(
        {"entity": entity, "id": id_, "field": field, "from": None, "to": to}
    )


def _map_build(params: MapBuildParams, ctx: CommandContext) -> CommandResult:
    settings = load_settings()
    outcome = MapBuilder(
        params.avatar_id,
        settings,
        batch_id=params.batch_id,
        new=params.new,
        dry=ctx.dry_run,
        reuse_digests=params.reuse_digests,
    ).run()
    changes = [_change("map", p.name, "file", "written") for p in outcome.map_files]
    changes += [
        _change("map-build", p.relative_to(settings.library_dir).as_posix(), "file", "written")
        for p in outcome.files_written
        if p not in outcome.map_files
    ]
    return CommandResult(data=outcome.data, changes=changes)


def _map_build_verify(params: MapBuildParams, ctx: CommandContext) -> Verify | None:
    settings = load_settings()
    state_path: Path = build_dir(params.avatar_id, settings) / STATE_FILE
    if ctx.dry_run or not state_path.is_file():
        return None
    if not BuildState.model_validate_json(state_path.read_text(encoding="utf-8")).finished:
        return None
    report = verify_avatar(params.avatar_id, settings)
    return Verify(passed=report.passed, checks=len(report.checks))


def register(registry: Registry) -> None:
    registry.register(
        Command(
            name="map build",
            summary="Build the belief and style map from the statements, through two model job "
            "batches. Does the next possible step on each call and says in next_step what must "
            "happen before the next call: make the talk-digest batch, wait for the worker, make "
            "the map-write batch (more rounds when a map file is too big for one item), then "
            "write avatars/<id>/map/*.md. Drops every line that has no valid citation, cites a "
            "book or an unknown source, or puts more than 3 words in quotation marks, and counts "
            "them. Hidden hold-out talks are skipped. A finished build starts again only with "
            "new; with reuse_digests too it keeps the finished build's digests.",
            risk="medium",
            changes_data=True,
            params=MapBuildParams,
            handler=_map_build,
            post_verify=_map_build_verify,
        )
    )
