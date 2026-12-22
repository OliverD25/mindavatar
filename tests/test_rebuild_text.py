import json
import urllib.error
from email.message import Message
from pathlib import Path
from typing import Any

import pytest

from helpers import AVATAR, make_avatar, run
from index_helpers import FakeEmbedder, write_holdout
from mindavatar.core import rebuild_commands
from mindavatar.core.index import embedder as embedder_module
from mindavatar.core.rebuild_text import gutenberg_text_url
from mindavatar.core.settings import Settings
from mindavatar.readers.youtube import youtube_commands
from test_book_own import FIXTURE, PAGE
from test_calls import dash_html
from test_written import article_html

BOOK = "book-notes-of-ada"
CALL_URL = "https://example.org/ada-call"
POST_URL = "https://example.org/ada-post"


class FakePages:
    def __init__(self) -> None:
        self.urls: list[str] = []
        self.pages: dict[str, str | Exception] = {
            gutenberg_text_url(PAGE) or "": "\ufeff" + FIXTURE,
            CALL_URL: dash_html(),
            POST_URL: article_html(),
        }

    def __call__(self, url: str) -> str:
        self.urls.append(url)
        page = self.pages.get(url)
        if page is None:
            raise AssertionError(f"a rebuild never fetches {url}")
        if isinstance(page, Exception):
            raise page
        return page


@pytest.fixture
def pages(monkeypatch: pytest.MonkeyPatch) -> FakePages:
    fake = FakePages()
    monkeypatch.setattr(rebuild_commands, "fetch_page", fake)
    monkeypatch.setattr(rebuild_commands, "PAUSE_S", 0.0)
    monkeypatch.setattr(embedder_module, "make_embedder", FakeEmbedder)

    def no_youtube() -> Any:
        raise AssertionError("no YouTube in these recipes")

    monkeypatch.setattr(youtube_commands, "make_client", no_youtube)
    return fake


def section(book: int, number: int) -> dict[str, Any]:
    return {
        "id": f"{BOOK}-b{book}s{number}",
        "kind": "book",
        "role": "own-words",
        "title": f"Notes of Ada, book {book}, section {number}",
        "url": f"{PAGE}#book-{book}-section-{number}",
        "date": "0175-01-01",
        "date_precision": "year",
        "publisher": "Project Gutenberg",
        "talk_kind": "written",
        "language": "en",
        "rights": "public-domain",
    }


def page_source(sid: str, kind: str, url: str, talk_kind: str, day: int) -> dict[str, Any]:
    return {
        "id": sid,
        "kind": kind,
        "role": "own-words",
        "title": f"Ada Example and Bo Sample, {sid}",
        "url": url,
        "date": f"2024-03-0{day}",
        "date_precision": "day",
        "publisher": "example.org",
        "talk_kind": talk_kind,
        "language": "en",
        "rights": "copyrighted",
    }


def write_sources(settings: Settings, rows: list[dict[str, Any]]) -> Path:
    root = settings.avatars_dir / AVATAR
    text = "".join(json.dumps(r) + "\n" for r in rows)
    (root / "sources.jsonl").write_text(text, encoding="utf-8", newline="\n")
    return root


def test_gutenberg_page_gives_its_plain_text_address() -> None:
    assert gutenberg_text_url("https://www.gutenberg.org/ebooks/2680") == (
        "https://www.gutenberg.org/cache/epub/2680/pg2680.txt"
    )
    assert gutenberg_text_url("https://example.org/ebooks/2680") is None


def test_own_book_is_split_again_and_the_holdout_is_kept(pages: FakePages) -> None:
    settings = make_avatar()
    wanted = [(1, 1), (1, 2), (1, 3), (2, 1), (2, 3), (2, 9)]
    root = write_sources(settings, [section(b, n) for b, n in wanted])
    write_holdout(settings, [f"{BOOK}-b1s2"])
    before = (root / "sources.jsonl").read_bytes()
    result, code = run("avatar rebuild", {"avatar_id": AVATAR})
    assert code == 0, result
    data = result.data
    assert pages.urls == [gutenberg_text_url(PAGE)]  # one fetch for the whole book
    assert data["book_sections_read"] == 5
    assert data["text_not_read"] == {f"{BOOK}-b2s9": "section not found in the fetched text"}
    assert data["statements"] == 4 and data["index_statements"] == 4
    assert data["statements_skipped"]["held out"] == 1
    assert (root / "sources.jsonl").read_bytes() == before
    assert result.verify is not None and result.verify.passed
    rows = (settings.library_dir / AVATAR / "own" / BOOK / "sections.jsonl").read_text("utf-8")
    assert len(rows.splitlines()) == 5
    assert "Licence text" not in rows


def test_calls_and_written_pieces_are_read_again_and_a_book_about_him_is_not(
    pages: FakePages,
) -> None:
    settings = make_avatar()
    about = section(1, 1) | {
        "id": "book-about-ada",
        "role": "about",
        "rights": "copyrighted",
        "url": "https://example.org/a-book",
    }
    rows = [
        page_source("call-2024-03-05", "earnings-call", CALL_URL, "call", 5),
        page_source("written-2024-03-06", "article", POST_URL, "written", 6),
        about,
    ]
    root = write_sources(settings, rows)
    ranges = {"format_version": 0, "source_id": "call-2024-03-05", "ranges": [[0, 999, "person"]]}
    (root / "speakers.jsonl").write_text(json.dumps(ranges) + "\n", encoding="utf-8")
    result, code = run("avatar rebuild", {"avatar_id": AVATAR})
    assert code == 0, result
    data = result.data
    assert (data["calls_read"], data["written_read"]) == (1, 1)
    assert data["needs_own_copy"] == ["book-about-ada"]
    assert pages.urls == [CALL_URL, POST_URL]
    assert any("own copy" in w for w in result.warnings)
    sources = settings.library_dir / AVATAR / "sources"
    call = json.loads((sources / "call-2024-03-05" / "speakers.json").read_text("utf-8"))
    post = json.loads((sources / "written-2024-03-06" / "speakers.json").read_text("utf-8"))
    assert call["batch_id"] == "recipe" and call["share"]["person"] == 1.0
    assert post["batch_id"] == "by-speaker-name"
    used = {
        json.loads(x)["source_id"]
        for x in (settings.library_dir / AVATAR / "statements.jsonl")
        .read_text("utf-8")
        .splitlines()
    }
    assert used == {"call-2024-03-05", "written-2024-03-06"}


def test_too_many_requests_stops_the_pages(pages: FakePages) -> None:
    settings = make_avatar()
    pages.pages[CALL_URL] = urllib.error.HTTPError(CALL_URL, 429, "Too Many", Message(), None)
    write_sources(
        settings,
        [
            page_source("call-2024-03-05", "earnings-call", CALL_URL, "call", 5),
            page_source("written-2024-03-06", "article", POST_URL, "written", 6),
        ],
    )
    result, code = run("avatar rebuild", {"avatar_id": AVATAR})
    assert code == 0
    assert pages.urls == [CALL_URL]
    assert any("too many requests" in w for w in result.warnings)
