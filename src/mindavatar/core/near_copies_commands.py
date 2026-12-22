from typing import Any

from pydantic import BaseModel

from mindavatar.core.beliefmap.inputs import read_sources, read_statements, usable_sources
from mindavatar.core.commands import Command, CommandContext, Registry
from mindavatar.core.holdout import held_out_ids
from mindavatar.core.near_copies import find_copy_groups
from mindavatar.core.result import Change, CommandResult
from mindavatar.core.settings import load_settings
from mindavatar.core.sources import mark_source, require_avatar


class CopiesParams(BaseModel):
    avatar_id: str
    mark: bool = False


def _copies(params: CopiesParams, ctx: CommandContext) -> CommandResult:
    settings = load_settings()
    require_avatar(params.avatar_id, settings)
    sources = read_sources(params.avatar_id, settings)
    usable = usable_sources(sources, held_out_ids(params.avatar_id, settings))
    statements = read_statements(params.avatar_id, settings)
    with_text = {r.source_id for r in statements} & set(usable)
    groups = find_copy_groups(
        {sid: usable[sid].date for sid in with_text}, ((r.source_id, r.text) for r in statements)
    )

    def talk(sid: str, words: int) -> dict[str, Any]:
        return {
            "id": sid,
            "date": usable[sid].date.isoformat(),
            "title": usable[sid].title,
            "person_words": words,
        }

    listed = [
        {
            "size": 1 + len(g.copies),
            "keep": talk(g.keep, g.words[g.keep]),
            "copies": [talk(c, g.words[c]) for c in g.copies],
        }
        for g in groups
    ]
    data: dict[str, Any] = {
        "talks_checked": len(with_text),
        "near_copy_groups": len(groups),
        "copies_dropped": sum(len(g.copies) for g in groups),
        "groups": listed,
        "marked": 0,
    }
    changes: list[Change] = []
    if params.mark:
        marked: list[dict[str, str]] = []
        already = 0
        for g in groups:
            for copy_id in g.copies:
                outcome = mark_source(params.avatar_id, copy_id, "rejected", settings, ctx.dry_run)
                if outcome.unchanged:
                    already += 1
                    continue
                marked.append({"id": copy_id, "reason": f"copy of {g.keep}"})
                changes.append(
                    Change.model_validate(
                        {
                            "entity": "source",
                            "id": copy_id,
                            "field": "state",
                            "from": outcome.before,
                            "to": "rejected",
                        }
                    )
                )
                changes += [c for c in (outcome.shared_change, outcome.counts_change) if c]
        data.update(marked=len(marked), already_rejected=already, marked_sources=marked)
    return CommandResult(data=data, changes=changes)


def register(registry: Registry) -> None:
    registry.register(
        Command(
            name="source copies",
            summary="List the talks that are uploads of one event (dates within 2 days and "
            "mostly the same words by the person). Each group names the talk the belief map "
            "keeps and the copies it ignores. Read only unless --mark is given: then every copy "
            "(not the keeper) is set to rejected with the reason 'copy of <keeper id>'. A "
            "source already rejected is left alone. Files stay in the library.",
            risk="medium",
            changes_data=True,
            params=CopiesParams,
            handler=_copies,
        )
    )
