import sqlite3
from pathlib import Path

import pytest

from helpers import AVATAR, make_avatar, run
from index_helpers import (
    BrokenEmbedder,
    FakeEmbedder,
    source,
    statement,
    write_book,
    write_holdout,
    write_sources,
    write_statements,
)
from mindavatar.core.index import embedder as embedder_module
from mindavatar.core.settings import Settings

SMALL = "start with the smallest tool that could work"


@pytest.fixture(autouse=True)
def fake_model(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(embedder_module, "make_embedder", FakeEmbedder)


def build(**params: object) -> dict[str, object]:
    result, code = run("index build", {"avatar_id": AVATAR, **params})
    assert code == 0, result
    data: dict[str, object] = result.data
    return data


def find(query: str, **params: object) -> dict[str, list[dict[str, object]]]:
    result, code = run("search", {"avatar_id": AVATAR, "query": query, **params})
    assert code == 0, result
    data: dict[str, list[dict[str, object]]] = result.data
    return data


def ids(hits: list[dict[str, object]]) -> list[object]:
    return [h["id"] for h in hits]


def setup_talks(rows: list[tuple[str, str, str, str]]) -> Settings:
    """Rows are (source id, title, talk kind, date); each gets one statement with the same words."""
    settings = make_avatar()
    write_sources(settings, [source(sid, title, kind, when) for sid, title, kind, when in rows])
    write_statements(
        settings, [statement(f"st-{sid}", sid, when, SMALL) for sid, _, _, when in rows]
    )
    return settings


def test_as_of_year_keeps_only_statements_up_to_the_end_of_that_year() -> None:
    setup_talks(
        [
            ("aaaaaaaaaaa", "Talk A", "interview", "2014-05-01"),
            ("bbbbbbbbbbb", "Talk B", "interview", "2016-12-31"),
            ("ccccccccccc", "Talk C", "interview", "2017-01-01"),
        ]
    )
    build()
    assert set(ids(find(SMALL, as_of=2016)["statements"])) == {"st-aaaaaaaaaaa", "st-bbbbbbbbbbb"}
    assert len(find(SMALL)["statements"]) == 3
    assert ids(find(SMALL, as_of=2013)["statements"]) == []


def test_held_out_talks_are_never_indexed_or_returned() -> None:
    settings = setup_talks(
        [
            ("aaaaaaaaaaa", "Talk A", "interview", "2020-01-01"),
            ("bbbbbbbbbbb", "Talk B", "interview", "2020-02-01"),
        ]
    )
    write_holdout(settings, ["bbbbbbbbbbb"])
    data = build()
    assert data["statements_indexed"] == 1 and data["held_out_skipped"] == 1
    assert ids(find(SMALL)["statements"]) == ["st-aaaaaaaaaaa"]
    db = sqlite3.connect(settings.library_dir / AVATAR / "index.sqlite")
    assert db.execute(
        "SELECT count(*) FROM statements WHERE source_id = 'bbbbbbbbbbb'"
    ).fetchone() == (0,)


def test_a_hold_out_made_after_the_build_is_still_respected() -> None:
    settings = setup_talks(
        [
            ("aaaaaaaaaaa", "Talk A", "interview", "2020-01-01"),
            ("bbbbbbbbbbb", "Talk B", "interview", "2020-02-01"),
        ]
    )
    build()
    assert len(find(SMALL)["statements"]) == 2
    write_holdout(settings, ["aaaaaaaaaaa"])
    assert ids(find(SMALL)["statements"]) == ["st-bbbbbbbbbbb"]


def test_book_passages_come_apart_and_only_with_books() -> None:
    settings = setup_talks([("aaaaaaaaaaa", "Talk A", "interview", "2020-01-01")])
    write_book(settings, "book-small-tools", [SMALL, "ships are built in spring"])
    data = build()
    assert data["passages"] == 2
    plain = find(SMALL)
    assert plain["book_facts"] == []
    with_books = find(SMALL, books=True)
    assert ids(with_books["statements"]) == ["st-aaaaaaaaaaa"]
    assert ids(with_books["book_facts"])[0] == "book-small-tools-p1"
    fact = with_books["book_facts"][0]
    assert fact["kind"] == "book-fact" and fact["author"] == "Bo Writer"
    assert all(h["kind"] == "statement" for h in with_books["statements"])
    assert find(SMALL, books=True, as_of=2019)["book_facts"] == []


def test_interviews_and_podcasts_rank_above_panels_above_keynotes() -> None:
    setup_talks(
        [
            ("kkkkkkkkkkk", "Big keynote", "keynote", "2020-01-01"),
            ("ppppppppppp", "A panel", "panel", "2020-01-01"),
            ("iiiiiiiiiii", "A chat", "interview", "2020-01-01"),
            ("ooooooooooo", "The Example Podcast, episode 4", "keynote", "2020-01-01"),
        ]
    )
    build()
    hits = find(SMALL)["statements"]
    order = ids(hits)
    assert set(order[:2]) == {"st-iiiiiiiiiii", "st-ooooooooooo"}
    assert order[2:] == ["st-ppppppppppp", "st-kkkkkkkkkkk"]
    podcast = next(h for h in hits if h["id"] == "st-ooooooooooo")
    assert podcast["talk_kind"] == "podcast"


def test_a_hit_has_the_link_to_the_minute_and_its_scores() -> None:
    setup_talks([("aaaaaaaaaaa", "Talk A", "interview", "2020-01-01")])
    build()
    hit = find("smallest tool")["statements"][0]
    assert hit["link"] == "https://www.youtube.com/watch?v=aaaaaaaaaaa&t=60s"
    assert hit["source_id"] == "aaaaaaaaaaa" and hit["title"] == "Talk A"
    assert hit["date"] == "2020-01-01" and hit["start_s"] == 60.0
    scores = hit["scores"]
    assert isinstance(scores, dict) and {"rrf", "bm25", "cosine", "weight", "final"} <= set(scores)
    assert scores["weight"] == 1.25


def test_limit_cuts_the_list() -> None:
    setup_talks([(f"{c * 11}", f"Talk {c}", "interview", "2020-01-01") for c in "abcde"])
    build()
    assert len(find(SMALL, limit=2)["statements"]) == 2


def test_dry_run_writes_nothing(tmp_path: Path) -> None:
    settings = setup_talks([("aaaaaaaaaaa", "Talk A", "interview", "2020-01-01")])
    result, code = run("index build", {"avatar_id": AVATAR}, dry_run=True)
    assert code == 0 and result.data["statements_indexed"] == 1 and result.data["written"] is False
    assert not (settings.library_dir / AVATAR / "index.sqlite").exists()


def test_a_failed_build_keeps_the_old_index(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = setup_talks([("aaaaaaaaaaa", "Talk A", "interview", "2020-01-01")])
    build()
    path = settings.library_dir / AVATAR / "index.sqlite"
    before = path.read_bytes()
    monkeypatch.setattr(embedder_module, "make_embedder", BrokenEmbedder)
    result, code = run("index build", {"avatar_id": AVATAR})
    assert code != 0 and not result.ok
    assert path.read_bytes() == before
    assert [p.name for p in path.parent.iterdir() if ".tmp" in p.name] == []


def test_search_without_an_index_says_how_to_build_one() -> None:
    make_avatar()
    result, code = run("search", {"avatar_id": AVATAR, "query": "tools"})
    assert code == 2 and result.error is not None and "index build" in (result.error.hint or "")
