from pydantic import BaseModel, Field

from mindavatar.core.ask import apply_plan, ask
from mindavatar.core.commands import Command, CommandContext, Registry
from mindavatar.core.index import embedder
from mindavatar.core.result import CommandResult
from mindavatar.core.settings import load_settings


class AskParams(BaseModel):
    avatar_id: str
    question: str = Field(description="The question to put to the avatar.")
    as_of: int | None = Field(
        None, description="A year. Only what he said up to 31 December of it."
    )
    limit: int = Field(5, description="How many statements to return at most.")
    books: bool = Field(True, description="Add up to 3 facts from books about him, marked.")


class ApplyParams(BaseModel):
    avatar_id: str
    plan: str = Field(description="The plan or problem to review with his mental models.")
    limit: int = Field(5, description="How many related statements to return at most.")


def _ask(params: AskParams, ctx: CommandContext) -> CommandResult:
    model = embedder.make_embedder()
    data = ask(
        params.avatar_id,
        params.question,
        load_settings(),
        model,
        as_of=params.as_of,
        limit=params.limit,
        books=params.books,
    )
    return CommandResult(data=data, warnings=list(model.warnings))


def _apply(params: ApplyParams, ctx: CommandContext) -> CommandResult:
    model = embedder.make_embedder()
    data = apply_plan(params.avatar_id, params.plan, load_settings(), model, limit=params.limit)
    return CommandResult(data=data, warnings=list(model.warnings))


def register(registry: Registry) -> None:
    registry.register(
        Command(
            name="ask",
            summary="Put a question to one avatar. Returns the label, 'What they said' (his "
            "exact statements with date, title and a link to the minute), book facts marked as "
            "facts about him, the matching map lines, and a brief that tells the calling model "
            "how to write the labelled guess. It writes no guess itself. When no statement "
            "matches well it says 'I have no source on this.' first.",
            risk="low",
            changes_data=False,
            params=AskParams,
            handler=_ask,
        )
    )
    registry.register(
        Command(
            name="apply",
            summary="Review a plan with the avatar's mental models. Returns the label, the "
            "mental-model lines and the statements most related to the plan, and a brief for "
            "the calling model. It writes no review itself.",
            risk="low",
            changes_data=False,
            params=ApplyParams,
            handler=_apply,
        )
    )
