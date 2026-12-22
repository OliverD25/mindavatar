from datetime import datetime
from pathlib import Path

from pydantic import BaseModel, Field

from mindavatar.core.audit import now_utc
from mindavatar.core.commands import Command, CommandContext, CommandRefused, Registry
from mindavatar.core.result import Change, CommandResult, Verify
from mindavatar.core.settings import load_settings
from mindavatar.core.verify import verify_avatar
from mindavatar.readers.books.own import gutenberg_page_url
from mindavatar.readers.books.own_store import fetch_text, own_book
from mindavatar.readers.books.store import add_book, list_books


class AddParams(BaseModel):
    avatar_id: str
    path: str = Field(description="The .epub file. It is read in place and never copied.")
    title: str
    author: str
    date: str = Field(description="Publication date: YYYY-MM-DD, YYYY-MM or YYYY.")
    language: str = "en"


class OwnParams(BaseModel):
    avatar_id: str
    url: str | None = Field(
        None, description="https address of a Project Gutenberg plain-text file. Fetched once."
    )
    file: str | None = Field(None, description="A plain-text file on this PC; read in place.")
    page_url: str | None = Field(
        None,
        description="The page the links point to. Needed with --file; with --url it is derived.",
    )
    title: str = "Meditations"
    date: str = Field("175", description="Year the person wrote it, as digits.")
    language: str = "en"


class ListParams(BaseModel):
    avatar_id: str


def _add(params: AddParams, ctx: CommandContext) -> CommandResult:
    now: datetime = now_utc()
    outcome = add_book(
        params.avatar_id,
        Path(params.path),
        params.title,
        params.author,
        params.date,
        params.language,
        load_settings(),
        ctx.dry_run,
        now,
    )
    changes: list[Change] = []
    if outcome.source is not None:
        info = outcome.info
        changes.append(
            Change.model_validate(
                {
                    "entity": "book",
                    "id": info.book_id,
                    "field": "passages",
                    "from": None,
                    "to": info.passage_count,
                }
            )
        )
        for shared in (outcome.source.shared_change, outcome.source.counts_change):
            if shared is not None:
                changes.append(shared)
    return CommandResult(
        data={
            "book_id": outcome.info.book_id,
            "status": outcome.status,
            "passages": outcome.info.passage_count,
            "book_folder": str(outcome.folder),
        },
        changes=changes,
    )


def _own(params: OwnParams, ctx: CommandContext) -> CommandResult:
    if (params.url is None) == (params.file is None):
        raise CommandRefused("give exactly one of url or file", hint="use --url or --file")
    if params.url is not None:
        text, page = fetch_text(params.url), params.page_url or gutenberg_page_url(params.url)
    else:
        path = Path(params.file or "")
        if not path.is_file():
            raise CommandRefused(f"no file at {path}", hint="give the path of a plain-text file")
        if not params.page_url:
            raise CommandRefused(
                "a link needs a page address", hint="add --page-url, the Gutenberg page of the book"
            )
        text, page = path.read_text(encoding="utf-8-sig"), params.page_url
    outcome = own_book(
        params.avatar_id,
        text,
        page,
        params.title,
        params.date,
        params.language,
        load_settings(),
        ctx.dry_run,
        now_utc(),
    )
    changes: list[Change] = []
    if outcome.source is not None:
        changes.append(
            Change.model_validate(
                {
                    "entity": "book",
                    "id": outcome.info.book_id,
                    "field": "sections",
                    "from": None,
                    "to": outcome.info.sections,
                }
            )
        )
        changes += [c for c in (outcome.source.shared_change, outcome.source.counts_change) if c]
    return CommandResult(
        data={
            "book_id": outcome.info.book_id,
            "status": outcome.status,
            "books": outcome.info.books,
            "sections": outcome.info.sections,
            "page_url": outcome.info.page_url,
            "folder": str(outcome.folder),
        },
        changes=changes,
    )


def _list(params: ListParams, ctx: CommandContext) -> CommandResult:
    books = list_books(params.avatar_id, load_settings())
    return CommandResult(
        data={
            "books": [
                {
                    "book_id": b.book_id,
                    "title": b.title,
                    "author": b.author,
                    "date": b.date,
                    "passages": b.passage_count,
                }
                for b in books
            ],
            "total": len(books),
        }
    )


def _post_verify(params: AddParams | OwnParams, ctx: CommandContext) -> Verify:
    report = verify_avatar(params.avatar_id, load_settings())
    return Verify(passed=report.passed, checks=len(report.checks))


def register(registry: Registry) -> None:
    registry.register(
        Command(
            name="book add",
            summary="Read an EPUB with the standard library, cut it into passages of about 150 "
            "to 300 words (never across a chapter), write them to the private library and add "
            "a source with role 'about'. Facts only: a book passage is never a statement, a "
            "quote or 'what they said'. The book file is read in place, never copied. A "
            "copy-protected file is refused.",
            risk="medium",
            changes_data=True,
            params=AddParams,
            handler=_add,
            post_verify=_post_verify,
        )
    )
    registry.register(
        Command(
            name="book own",
            summary="Read a public-domain text BY the person (a Gutenberg plain-text url or a "
            "file), strip the Gutenberg header and licence, split it by book and numbered "
            "section, and add one source per section (role own-words, rights public-domain, "
            "year precision) with a link to the page plus a section anchor. The text goes to "
            "the private library. 'statements build' then makes one statement per section. "
            "Opposite of 'book add', whose passages are facts about the person.",
            risk="medium",
            changes_data=True,
            params=OwnParams,
            handler=_own,
            post_verify=_post_verify,
        )
    )
    registry.register(
        Command(
            name="book list",
            summary="List the books of an avatar with their passage counts. Read only.",
            risk="low",
            changes_data=False,
            params=ListParams,
            handler=_list,
        )
    )
