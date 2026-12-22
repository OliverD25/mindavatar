from datetime import date
from typing import Any

from pydantic import BaseModel

from mindavatar.core.commands import Command, CommandContext, CommandRefused, Registry
from mindavatar.core.mindfile.models import (
    DatePrecision,
    FetchState,
    Rights,
    SourceKind,
    SourceMeta,
    SourceRole,
    TalkKind,
)
from mindavatar.core.result import Change, CommandResult, Verify
from mindavatar.core.settings import load_settings
from mindavatar.core.sources import (
    add_sources,
    mark_source,
    read_library_sources,
    remove_source,
    require_avatar,
    sort_key,
)
from mindavatar.core.verify import verify_avatar


class _AvatarParams(BaseModel):
    avatar_id: str


class AddParams(_AvatarParams):
    source_id: str
    kind: SourceKind
    role: SourceRole
    title: str
    url: str
    date: date
    date_precision: DatePrecision = "day"
    publisher: str | None = None
    talk_kind: TalkKind
    duration_s: float | None = None
    language: str = "en"
    rights: Rights = "copyrighted"
    state: FetchState = "candidate"


class ListParams(_AvatarParams):
    state: FetchState | None = None
    kind: SourceKind | None = None


class MarkParams(_AvatarParams):
    source_id: str
    state: FetchState


class RemoveParams(_AvatarParams):
    source_id: str


def _change(source_id: str, field: str, before: Any, after: Any) -> Change:
    return Change.model_validate(
        {"entity": "source", "id": source_id, "field": field, "from": before, "to": after}
    )


def _add(params: AddParams, ctx: CommandContext) -> CommandResult:
    fields = params.model_dump(exclude={"avatar_id", "source_id"})
    meta = SourceMeta.model_validate({**fields, "id": params.source_id})
    outcome = add_sources(params.avatar_id, [meta], load_settings(), ctx.dry_run)
    if outcome.refused:
        raise CommandRefused(
            f"source '{params.source_id}' was not added: {outcome.refused[0].reason}",
            hint="run 'mindavatar source list' to see what the avatar already has",
        )
    changes: list[Change] = []
    if outcome.added:
        changes.append(_change(params.source_id, "state", None, params.state))
    if outcome.shared_change:
        changes.append(outcome.shared_change)
    if outcome.counts_change:
        changes.append(outcome.counts_change)
    status = "added" if outcome.added else "unchanged"
    return CommandResult(data={"source_id": params.source_id, "status": status}, changes=changes)


def _list(params: ListParams, ctx: CommandContext) -> CommandResult:
    settings = load_settings()
    require_avatar(params.avatar_id, settings)
    metas = sorted(read_library_sources(params.avatar_id, settings).values(), key=sort_key)
    counts: dict[str, int] = {}
    for meta in metas:
        counts[meta.state] = counts.get(meta.state, 0) + 1
    shown = [
        m
        for m in metas
        if (params.state is None or m.state == params.state)
        and (params.kind is None or m.kind == params.kind)
    ]
    return CommandResult(
        data={
            "sources": [m.model_dump(mode="json", exclude_none=True) for m in shown],
            "counts": counts,
            "total": len(metas),
        }
    )


def _mark(params: MarkParams, ctx: CommandContext) -> CommandResult:
    outcome = mark_source(
        params.avatar_id, params.source_id, params.state, load_settings(), ctx.dry_run
    )
    changes: list[Change] = []
    if not outcome.unchanged:
        changes.append(_change(outcome.source_id, "state", outcome.before, outcome.after))
    if outcome.shared_change:
        changes.append(outcome.shared_change)
    if outcome.counts_change:
        changes.append(outcome.counts_change)
    status = "unchanged" if outcome.unchanged else "marked"
    return CommandResult(data={"source_id": outcome.source_id, "status": status}, changes=changes)


def _remove(params: RemoveParams, ctx: CommandContext) -> CommandResult:
    outcome = remove_source(params.avatar_id, params.source_id, load_settings(), ctx.dry_run)
    changes = [_change(outcome.source_id, "folder", "present", None)]
    if outcome.shared_change:
        changes.append(outcome.shared_change)
    if outcome.counts_change:
        changes.append(outcome.counts_change)
    return CommandResult(
        data={"source_id": outcome.source_id, "status": "removed"}, changes=changes
    )


def _post_verify(params: Any, ctx: CommandContext) -> Verify:
    report = verify_avatar(params.avatar_id, load_settings())
    return Verify(passed=report.passed, checks=len(report.checks))


def register(registry: Registry) -> None:
    registry.register(
        Command(
            name="source add",
            summary="Add one source to an avatar's library (a candidate by default). "
            "Adding the same source twice changes nothing.",
            risk="medium",
            changes_data=True,
            params=AddParams,
            handler=_add,
            post_verify=_post_verify,
        )
    )
    registry.register(
        Command(
            name="source list",
            summary="List an avatar's sources by date, with counts per state.",
            risk="low",
            changes_data=False,
            params=ListParams,
            handler=_list,
        )
    )
    registry.register(
        Command(
            name="source mark",
            summary="Set the state of a source. A source with a transcript cannot go back "
            "to candidate or accepted.",
            risk="medium",
            changes_data=True,
            params=MarkParams,
            handler=_mark,
            post_verify=_post_verify,
        )
    )
    registry.register(
        Command(
            name="source remove",
            summary="Delete a source folder that holds only its meta.json. "
            "Fetched files are never deleted.",
            risk="medium",
            changes_data=True,
            params=RemoveParams,
            handler=_remove,
            post_verify=_post_verify,
        )
    )
