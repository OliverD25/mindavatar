import sqlite3

from pydantic import BaseModel, Field

from mindavatar.core.commands import Command, CommandContext, CommandRefused, Registry
from mindavatar.core.index import build_index, embedder, plan_build, search
from mindavatar.core.index.inputs import index_path
from mindavatar.core.result import Change, CommandResult, Verify
from mindavatar.core.settings import load_settings


class IndexBuildParams(BaseModel):
    avatar_id: str


class SearchParams(BaseModel):
    avatar_id: str
    query: str = Field(description="The words to look for.")
    as_of: int | None = Field(
        None, description="A year. Only statements dated on or before 31 December of it."
    )
    limit: int = Field(10, description="How many statements to return.")
    books: bool = Field(
        False, description="Also look in the books. They come back apart, as book facts."
    )


def _index_build(params: IndexBuildParams, ctx: CommandContext) -> CommandResult:
    settings = load_settings()
    plan, info = plan_build(params.avatar_id, settings)
    summary = plan.summary()
    if ctx.dry_run:
        return CommandResult(data=summary.model_dump() | {"written": False})
    if not plan.statements and not plan.passages:
        raise CommandRefused(
            "nothing to index: no statements and no book passages",
            hint="build the statements first, or add a book with 'mindavatar book add'",
        )
    model = embedder.make_embedder()
    path = build_index(plan, info, model)
    change = Change.model_validate(
        {"entity": "index", "id": params.avatar_id, "field": "file", "from": None, "to": str(path)}
    )
    return CommandResult(
        data=summary.model_dump() | {"written": True, "embedder": model.name},
        changes=[change],
        warnings=list(model.warnings),
    )


def _index_verify(params: IndexBuildParams, ctx: CommandContext) -> Verify | None:
    settings = load_settings()
    plan, _ = plan_build(params.avatar_id, settings)
    db = sqlite3.connect(index_path(settings, params.avatar_id))
    try:
        counts = [
            db.execute("SELECT count(*) FROM statements").fetchone()[0],
            db.execute("SELECT count(*) FROM statements_fts").fetchone()[0],
            db.execute("SELECT count(*) FROM passages").fetchone()[0],
            db.execute("SELECT count(*) FROM passages_fts").fetchone()[0],
        ]
    finally:
        db.close()
    expected = [len(plan.statements)] * 2 + [len(plan.passages)] * 2
    return Verify(passed=counts == expected, checks=len(expected))


def _search(params: SearchParams, ctx: CommandContext) -> CommandResult:
    model = embedder.make_embedder()
    found = search(
        params.avatar_id,
        params.query,
        load_settings(),
        model,
        as_of=params.as_of,
        limit=params.limit,
        books=params.books,
    )
    data = {
        "avatar_id": params.avatar_id,
        "query": params.query,
        "as_of": params.as_of,
        "statements": [h.model_dump(exclude_none=True) for h in found.statements],
        "book_facts": [h.model_dump(exclude_none=True) for h in found.book_facts],
    }
    return CommandResult(data=data, warnings=list(model.warnings))


def register(registry: Registry) -> None:
    registry.register(
        Command(
            name="index build",
            summary="Build the search index of an avatar: the words (FTS5) and the meaning "
            "(BAAI/bge-m3 vectors, on the GPU when there is one) of its statements, and in a "
            "separate table of its book passages. Statements of held-out talks are left out. "
            "Writes library/<id>/index.sqlite through a temporary file, so a failed build "
            "never breaks the old index.",
            risk="low",
            changes_data=True,
            params=IndexBuildParams,
            handler=_index_build,
            post_verify=_index_verify,
        )
    )
    registry.register(
        Command(
            name="search",
            summary="Search the statements of an avatar by words and meaning. Interviews and "
            "podcasts rank above keynotes. With as_of, nothing dated after that year. "
            "Book passages come back apart as book facts, and only with books.",
            risk="low",
            changes_data=False,
            params=SearchParams,
            handler=_search,
        )
    )
