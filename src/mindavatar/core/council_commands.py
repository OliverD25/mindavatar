from pydantic import BaseModel, Field

from mindavatar.core.commands import Command, CommandContext, Registry
from mindavatar.core.council import council
from mindavatar.core.index import embedder
from mindavatar.core.result import CommandResult
from mindavatar.core.settings import load_settings


class CouncilParams(BaseModel):
    question: str = Field(description="The question to put to the council.")
    avatars: str = Field(description="Avatar ids separated by commas, at least two: a,b[,c...].")
    as_of: int | None = Field(
        None, description="A year. Only what each said up to 31 December of it."
    )
    limit: int = Field(5, description="How many statements per avatar at most.")
    books: bool = Field(True, description="Add up to 3 marked book facts per avatar.")


def _council(params: CouncilParams, ctx: CommandContext) -> CommandResult:
    model = embedder.make_embedder()
    data = council(
        params.avatars.split(","),
        params.question,
        load_settings(),
        model,
        as_of=params.as_of,
        limit=params.limit,
        books=params.books,
    )
    return CommandResult(data=data, warnings=list(model.warnings))


def register(registry: Registry) -> None:
    registry.register(
        Command(
            name="council",
            summary="Put one question to a council of avatars. For each avatar it gathers the "
            "same sourced part as 'ask' (exact statements with links, marked book facts, map "
            "lines, its own sources and label) and returns one council brief for the calling "
            "model in three ordered steps: each avatar's answer, the challenges between them, "
            "and a neutral summary of agreement, disagreement and what each would do. It writes "
            "no answer itself. An avatar with no strong source is marked.",
            risk="low",
            changes_data=False,
            params=CouncilParams,
            handler=_council,
        )
    )
