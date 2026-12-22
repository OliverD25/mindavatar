import json
import zipfile
from pathlib import Path

import pytest

from helpers import AVATAR, make_avatar, run
from mindavatar.core.answer import (
    AboutSourceError,
    Answer,
    SaidPoint,
    SourceRef,
    find_about_sources,
    require_own_words_sources,
)
from mindavatar.core.settings import Settings
from mindavatar.core.verify import verify_avatar
from mindavatar.readers.books.epub import EpubError, read_epub
from mindavatar.readers.books.passages import MAX_WORDS, cut_passages
from mindavatar.readers.books.store import book_id_for, parse_book_date

CONTAINER = (
    '<?xml version="1.0"?><container xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
    '<rootfiles><rootfile full-path="OEBPS/content.opf" '
    'media-type="application/oebps-package+xml"/></rootfiles></container>'
)


def _sentence(n: int) -> str:
    return f"Ada Example built tool number {n} in a small shed."  # 10 words


def _para(count: int, start: int = 0) -> str:
    return " ".join(_sentence(start + i) for i in range(count))


def make_epub(
    path: Path, chapters: list[tuple[str | None, list[str]]], encrypted: bool = False
) -> Path:
    items = "".join(
        f'<item id="c{i}" href="text/c{i}.xhtml" media-type="application/xhtml+xml"/>'
        for i in range(len(chapters))
    )
    spine = "".join(f'<itemref idref="c{i}"/>' for i in range(len(chapters)))
    opf = (
        '<package xmlns="http://www.idpf.org/2007/opf" version="3.0"><manifest>'
        f'{items}<item id="img" href="x.png" media-type="image/png"/></manifest>'
        f'<spine><itemref idref="img"/>{spine}</spine></package>'
    )
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("mimetype", "application/epub+zip")
        z.writestr("META-INF/container.xml", CONTAINER)
        if encrypted:
            z.writestr("META-INF/encryption.xml", "<encryption/>")
        z.writestr("OEBPS/content.opf", opf)
        for i, (heading, paragraphs) in enumerate(chapters):
            head = f"<h1>{heading}</h1>" if heading else ""
            body = "".join(f"<p>{p}</p>" for p in paragraphs)
            z.writestr(
                f"OEBPS/text/c{i}.xhtml",
                f"<html><head><title>x</title><style>p{{}}</style></head>"
                f"<body>{head}{body}<script>var a=1;</script></body></html>",
            )
    return path


def test_reads_spine_order_titles_and_strips_html(tmp_path: Path) -> None:
    epub = make_epub(
        tmp_path / "b.epub",
        [("A slow start", ["One &amp; two.", "Second <b>bold</b> line."]), (None, ["Plain."])],
    )
    chapters = read_epub(str(epub))
    assert [c.title for c in chapters] == ["A slow start", "2"]
    assert chapters[0].paragraphs == ["One & two.", "Second bold line."]
    assert "var a" not in " ".join(chapters[0].paragraphs)


def test_encrypted_epub_is_refused(tmp_path: Path) -> None:
    epub = make_epub(tmp_path / "b.epub", [("T", ["Text."])], encrypted=True)
    with pytest.raises(EpubError, match="copy-protected"):
        read_epub(str(epub))


def test_not_an_epub(tmp_path: Path) -> None:
    bad = tmp_path / "b.epub"
    bad.write_text("nope")
    with pytest.raises(EpubError):
        read_epub(str(bad))


def test_passages_size_and_chapter_boundary(tmp_path: Path) -> None:
    epub = make_epub(
        tmp_path / "b.epub",
        [
            ("One", [_para(10, 0), _para(10, 100), _para(10, 200), _para(5, 300)]),
            ("Two", [_para(40, 400)]),  # one paragraph of 400 words
            ("Three", ["Short chapter."]),
        ],
    )
    passages = cut_passages("book-x", read_epub(str(epub)))
    assert [p.position for p in passages] == list(range(1, len(passages) + 1))
    assert passages[0].id == "book-x-p1"
    assert all(len(p.text.split()) <= MAX_WORDS for p in passages)
    by_chapter: dict[str, list[int]] = {}
    for p in passages:
        by_chapter.setdefault(p.chapter, []).append(len(p.text.split()))
    assert set(by_chapter) == {"One", "Two", "Three"}
    assert by_chapter["One"][0] >= 150
    assert sum(by_chapter["One"]) == 350
    assert sum(by_chapter["Two"]) == 400
    assert by_chapter["Three"] == [2]


def test_book_id_and_date() -> None:
    assert book_id_for("The Nvidia Way: Café!") == "book-the-nvidia-way-cafe"
    assert parse_book_date("2021-05")[1] == "month"
    assert parse_book_date("2021-05-03")[1] == "day"
    assert parse_book_date("2021")[1] == "year"


def _add(settings: Settings, epub: Path, **extra: object) -> tuple[object, int]:
    params = {
        "avatar_id": AVATAR,
        "path": str(epub),
        "title": "Small Tools",
        "author": "Bo Writer",
        "date": "2020-06-01",
    }
    return run("book add", params | extra)


@pytest.fixture
def epub(tmp_path: Path) -> Path:
    (tmp_path / "files").mkdir()
    return make_epub(
        tmp_path / "files" / "small-tools.epub",
        [("A slow start", [_para(10), _para(10, 50)]), ("Next", [_para(20, 99)])],
    )


def test_book_add_list_and_verify(epub: Path) -> None:
    settings = make_avatar()
    result, code = _add(settings, epub)
    assert code == 0, result
    data = result.data  # type: ignore[attr-defined]
    assert data["book_id"] == "book-small-tools"
    folder = settings.library_dir / AVATAR / "books" / "book-small-tools"
    lines = (folder / "passages.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == data["passages"] >= 2
    assert set(json.loads(lines[0])) == {"id", "book_id", "chapter", "position", "text"}
    info = json.loads((folder / "book.json").read_text(encoding="utf-8"))
    assert info["passage_count"] == len(lines)
    assert len(info["sha256"]) == 64
    assert info["author"] == "Bo Writer"

    source = json.loads(
        (settings.avatars_dir / AVATAR / "sources.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()[0]
    )
    assert source["kind"] == "book"
    assert source["role"] == "about"
    assert source["talk_kind"] == "written"
    assert source["rights"] == "copyrighted"
    assert source["url"] == "file:small-tools.epub"
    assert str(epub.parent) not in json.dumps(source)
    assert result.verify is not None and result.verify.passed  # type: ignore[attr-defined]
    assert verify_avatar(AVATAR, settings).passed
    assert not list(settings.avatars_dir.rglob("passages.jsonl"))
    assert not list(settings.avatars_dir.rglob("*.epub"))

    listed, code = run("book list", {"avatar_id": AVATAR})
    assert code == 0
    assert listed.data["books"][0]["passages"] == len(lines)

    again, code = _add(settings, epub)
    assert code == 0
    assert again.data["status"] == "unchanged"  # type: ignore[attr-defined]


def test_dry_run_writes_nothing(epub: Path) -> None:
    settings = make_avatar()
    result, code = run(
        "book add",
        {"avatar_id": AVATAR, "path": str(epub), "title": "T", "author": "A", "date": "2020"},
        dry_run=True,
    )
    assert code == 0, result
    assert not (settings.library_dir / AVATAR / "books").exists()
    assert (settings.avatars_dir / AVATAR / "sources.jsonl").read_text(encoding="utf-8") == ""


def test_different_file_same_title_is_refused(epub: Path, tmp_path: Path) -> None:
    settings = make_avatar()
    _add(settings, epub)
    other = make_epub(tmp_path / "other.epub", [("X", ["Different words here."])])
    result, code = _add(settings, other)
    assert code != 0
    assert "different file" in result.error.message  # type: ignore[attr-defined]


def test_encrypted_book_is_refused_by_the_command(tmp_path: Path) -> None:
    settings = make_avatar()
    epub = make_epub(tmp_path / "locked.epub", [("T", ["Text."])], encrypted=True)
    result, code = _add(settings, epub)
    assert code != 0
    assert "copy-protected" in result.error.message  # type: ignore[attr-defined]
    assert not (settings.library_dir / AVATAR / "books").exists()


# A book passage can never be a statement, a quote or "What they said".


def test_verify_fails_for_a_statement_from_a_book(epub: Path) -> None:
    settings = make_avatar()
    _add(settings, epub)
    passage = json.loads(
        (settings.library_dir / AVATAR / "books/book-small-tools/passages.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()[0]
    )
    statement = {
        "id": "s-1",
        "source_id": "book-small-tools",
        "date": "2020-06-01",
        "text": passage["text"],
    }
    (settings.library_dir / AVATAR / "statements.jsonl").write_text(
        json.dumps(statement) + "\n", encoding="utf-8"
    )
    failed = {c.name for c in verify_avatar(AVATAR, settings).checks if c.status == "fail"}
    assert "local-statements-sources" in failed


def test_verify_fails_for_a_quote_from_a_book(epub: Path) -> None:
    settings = make_avatar()
    _add(settings, epub)
    quote = {
        "id": "q-1",
        "source_id": "book-small-tools",
        "date": "2020-06-01",
        "text": "Ada Example built tool number 1",
    }
    (settings.avatars_dir / AVATAR / "quotes.jsonl").write_text(
        json.dumps(quote) + "\n", encoding="utf-8"
    )
    failed = {c.name for c in verify_avatar(AVATAR, settings).checks if c.status == "fail"}
    assert "quote-sources-own-words" in failed


def _answer(source_id: str) -> Answer:
    ref = SourceRef(source_id=source_id, url="file:b.epub", title="B", date="2020-06-01")
    return Answer(
        avatar_id=AVATAR,
        avatar_name="Ada Example",
        question="q",
        said=[SaidPoint(text="A fact.", refs=[ref])],
    )


def test_answer_cannot_say_from_an_about_source() -> None:
    roles = {"book-small-tools": "about", "yt-1": "own-words"}
    assert find_about_sources(_answer("book-small-tools"), roles) == ["book-small-tools"]
    with pytest.raises(AboutSourceError):
        require_own_words_sources(_answer("book-small-tools"), roles)
    with pytest.raises(AboutSourceError):
        require_own_words_sources(_answer("unknown"), roles)
    require_own_words_sources(_answer("yt-1"), roles)
