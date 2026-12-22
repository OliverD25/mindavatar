import json
from pathlib import Path
from typing import Any

import pytest

from helpers import AVATAR, make_avatar, run
from index_helpers import FakeEmbedder
from mindavatar.core.index import embedder as embedder_module
from mindavatar.core.verify import verify_avatar
from mindavatar.readers.books.own import (
    gutenberg_page_url,
    roman_to_int,
    split_sections,
    strip_gutenberg,
)
from test_books import make_epub

PAGE = "https://www.gutenberg.org/ebooks/99999"

# Header, a contents list, two books, a section with a Roman numeral inside a sentence,
# a section number the edition left out, and back matter after the last book.
FIXTURE = """The Project Gutenberg eBook of Notes of Ada

Title: Notes of Ada Example

*** START OF THE PROJECT GUTENBERG EBOOK NOTES OF ADA ***

CONTENTS

     FIRST BOOK

     SECOND BOOK

THE FIRST BOOK

I. Ada Example learned to keep a small
shed tidy.

II. Ada Example learned that a tool
should be sharp.
I. said the apprentice, is not a section.

III. Ada Example learned to rest in the
evening.

THE SECOND BOOK

I. Every morning Ada Example built one tool.

III Ada Example counted the tools at night.

APPENDIX

I. Letters that are not the notes.

*** END OF THE PROJECT GUTENBERG EBOOK NOTES OF ADA ***

Licence text that must never be read.
"""


@pytest.fixture(autouse=True)
def fake_model(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(embedder_module, "make_embedder", FakeEmbedder)


def _own(
    tmp_path: Path, text: str = FIXTURE, dry_run: bool = False, **extra: object
) -> tuple[Any, int]:
    file = tmp_path / "notes.txt"
    file.write_text(text, encoding="utf-8")
    params = {
        "avatar_id": AVATAR,
        "file": str(file),
        "page_url": PAGE,
        "title": "Notes of Ada",
    }
    return run("book own", params | extra, dry_run=dry_run)


def test_header_and_licence_are_stripped() -> None:
    body = strip_gutenberg(FIXTURE)
    assert "Licence text" not in body
    assert "Title: Notes of Ada Example" not in body
    assert "THE FIRST BOOK" in body


def test_split_by_book_and_numbered_section() -> None:
    sections = split_sections(FIXTURE)
    assert [(s.book, s.number) for s in sections] == [(1, 1), (1, 2), (1, 3), (2, 1), (2, 3)]
    second = sections[1]
    assert second.text.startswith("Ada Example learned that a tool should be sharp.")
    assert "I. said the apprentice" in second.text  # a numeral in a sentence does not split
    assert all("Letters that are not" not in s.text for s in sections)
    assert sections[-1].text.startswith(
        "Ada Example counted the tools"
    )  # no period, number 2 left out


def test_text_without_sections_is_refused(tmp_path: Path) -> None:
    make_avatar()
    result, code = _own(tmp_path, "just words\n")
    assert code != 0 and result.error is not None
    assert "no numbered sections" in result.error.message


def test_roman_and_page_url() -> None:
    assert [roman_to_int(x) for x in ("IV", "IX", "XLIX", "XXIII")] == [4, 9, 49, 23]
    assert gutenberg_page_url("https://www.gutenberg.org/cache/epub/2680/pg2680.txt") == (
        "https://www.gutenberg.org/ebooks/2680"
    )


def test_own_writes_sources_statements_and_index(tmp_path: Path) -> None:
    settings = make_avatar()
    result, code = _own(tmp_path)
    assert code == 0, result
    assert result.data["sections"] == 5 and result.data["books"] == 2
    sid = "book-notes-of-ada-b1s2"
    meta = json.loads((settings.library_dir / AVATAR / "sources" / sid / "meta.json").read_text())
    assert meta["role"] == "own-words" and meta["rights"] == "public-domain"
    assert meta["date"] == "0175-01-01" and meta["date_precision"] == "year"
    assert meta["url"] == f"{PAGE}#book-1-section-2"
    assert (
        settings.library_dir / AVATAR / "own" / "book-notes-of-ada" / "sections.jsonl"
    ).is_file()
    built, code = run("statements build", {"avatar_id": AVATAR})
    assert code == 0 and built.data["statements"] == 5 and built.data["skipped"] == {}
    rows = [
        json.loads(line)
        for line in (settings.library_dir / AVATAR / "statements.jsonl").read_text().splitlines()
    ]
    assert {r["source_id"] for r in rows} == {r["id"] for r in rows}
    assert all(r["talk_kind"] == "written" and r["date"] == "0175-01-01" for r in rows)
    assert run("index build", {"avatar_id": AVATAR})[1] == 0
    asked, code = run(
        "ask", {"avatar_id": AVATAR, "question": "Ada Example learned to keep a small shed tidy"}
    )
    assert code == 0
    links = [s["link"] for s in asked.data["said"]]
    assert links and all(link.startswith(f"{PAGE}#book-") for link in links)
    assert verify_avatar(AVATAR, settings).passed


def test_date_option_sets_the_year(tmp_path: Path) -> None:
    settings = make_avatar()
    assert _own(tmp_path, date="170")[1] == 0
    meta = settings.library_dir / AVATAR / "sources" / "book-notes-of-ada-b1s1" / "meta.json"
    assert json.loads(meta.read_text())["date"] == "0170-01-01"
    assert _own(tmp_path, date="year")[1] != 0


def test_dry_run_writes_nothing(tmp_path: Path) -> None:
    settings = make_avatar()
    result, code = _own(tmp_path, dry_run=True)
    assert code == 0 and result.data["sections"] == 5
    library = settings.library_dir / AVATAR
    assert not (library / "own").exists()
    assert list((library / "sources").iterdir()) == []
    assert (settings.avatars_dir / AVATAR / "sources.jsonl").read_text() == ""


def test_the_same_text_twice_changes_nothing(tmp_path: Path) -> None:
    make_avatar()
    assert _own(tmp_path)[1] == 0
    again, code = _own(tmp_path)
    assert code == 0 and again.data["status"] == "unchanged"


def test_file_without_page_url_is_refused(tmp_path: Path) -> None:
    make_avatar()
    file = tmp_path / "n.txt"
    file.write_text(FIXTURE, encoding="utf-8")
    result, code = run("book own", {"avatar_id": AVATAR, "file": str(file)})
    assert code != 0 and result.error is not None
    assert "page address" in result.error.message


def test_copyrighted_book_passages_never_reach_what_they_said(tmp_path: Path) -> None:
    make_avatar()
    epub = make_epub(
        tmp_path / "about.epub",
        [
            (
                "One",
                [" ".join(f"Ada Example hammered nail number {n} in the shed." for n in range(25))],
            )
        ],
    )
    added, code = run(
        "book add",
        {
            "avatar_id": AVATAR,
            "path": str(epub),
            "title": "About Ada",
            "author": "Bo Writer",
            "date": "2020-06-01",
        },
    )
    assert code == 0, added
    assert _own(tmp_path)[1] == 0
    assert run("statements build", {"avatar_id": AVATAR})[1] == 0
    assert run("index build", {"avatar_id": AVATAR})[1] == 0
    asked, code = run("ask", {"avatar_id": AVATAR, "question": "Ada Example hammered nail"})
    assert code == 0
    assert asked.data["book_facts"]
    assert all(s["source_id"].startswith("book-notes-of-ada-") for s in asked.data["said"])
    assert all("hammered nail" not in s["text"] for s in asked.data["said"])
