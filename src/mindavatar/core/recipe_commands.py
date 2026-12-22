from pydantic import BaseModel

from mindavatar.core.commands import Command, CommandContext, Registry
from mindavatar.core.mindfile import read_jsonl
from mindavatar.core.recipe import RECIPE_FILE, SpeakerRanges, plan_recipe, write_recipe
from mindavatar.core.result import Change, CommandResult, Verify
from mindavatar.core.settings import load_settings


class RecipeParams(BaseModel):
    avatar_id: str


def _recipe(params: RecipeParams, ctx: CommandContext) -> CommandResult:
    plan = plan_recipe(params.avatar_id, load_settings())
    warnings = []
    changes = []
    written = False
    if not plan.records:
        warnings.append(f"No source has speaker marks, so no {RECIPE_FILE} was written.")
    else:
        old = plan.path.read_text(encoding="utf-8") if plan.path.is_file() else None
        if old != plan.text:
            changes.append(
                Change.model_validate(
                    {
                        "entity": "avatar",
                        "id": params.avatar_id,
                        "field": RECIPE_FILE,
                        "from": None if old is None else "present",
                        "to": len(plan.records),
                    }
                )
            )
            if not ctx.dry_run:
                write_recipe(plan)
                written = True
        if plan.lost:
            warnings.append(
                f"{len(plan.lost)} sources of the old {RECIPE_FILE} are not in the new one: "
                f"{', '.join(plan.lost[:5])}. Check the library before you commit."
            )
    data = {
        "sources": len(plan.records),
        "ranges": sum(len(r.ranges) for r in plan.records),
        "bytes": len(plan.text.encode("utf-8")),
        "skipped": plan.skipped,
        "file": str(plan.path) if written else None,
    }
    return CommandResult(data=data, changes=changes, warnings=warnings)


def _post_verify(params: RecipeParams, ctx: CommandContext) -> Verify | None:
    settings = load_settings()
    path = settings.avatars_dir / params.avatar_id / RECIPE_FILE
    if not path.is_file():
        return None
    saved = read_jsonl(path, SpeakerRanges)
    expected = plan_recipe(params.avatar_id, settings).records
    return Verify(passed=not expected or saved == expected, checks=1)


def register(registry: Registry) -> None:
    registry.register(
        Command(
            name="avatar recipe",
            summary=f"Write the speaker marks of the library into the shared {RECIPE_FILE} "
            "(source ids, seconds and speaker labels, no words), so another machine can "
            "rebuild the avatar without model jobs.",
            risk="medium",
            changes_data=True,
            params=RecipeParams,
            handler=_recipe,
            post_verify=_post_verify,
        )
    )
