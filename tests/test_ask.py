import json
from typing import Any

import pytest

from helpers import AVATAR, make_avatar, run
from index_helpers import (
    FakeEmbedder,
    source,
    statement,
    write_book,
    write_holdout,
    write_sources,
    write_statements,
)
from mindavatar.core.answer import NO_SOURCE_LINE, READING_HEADING, SAID_HEADING
from mindavatar.core.ask import map_lines
from mindavatar.core.index import embedder as embedder_module
from mindavatar.core.label import LABEL
from mindavatar.core.settings import Settings

SMALL = "start with the smallest tool that could work"


@pytest.fixture(autouse=True)
def fake_model(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(embedder_module, "make_embedder", FakeEmbedder)


def setup(rows: list[tuple[str, str, str]]) -> Settings:
    """Rows are (source id, date, statement text)."""
    settings = make_avatar()
    write_sources(settings, [source(sid, f"Talk {sid}", "interview", d) for sid, d, _ in rows])
    write_statements(
        settings, [statement(f"st-{sid}", sid, d, text, 125.0) for sid, d, text in rows]
    )
    code = run("index build", {"avatar_id": AVATAR})[1]
    assert code == 0
    return settings


def write_map(settings: Settings, name: str, lines: list[str]) -> None:
    path = settings.avatars_dir / AVATAR / "map" / f"{name}.md"
    path.write_text("# X\n\n" + "\n".join(lines) + "\n", encoding="utf-8")


def ask(question: str, **params: Any) -> dict[str, Any]:
    result, code = run("ask", {"avatar_id": AVATAR, "question": question, **params})
    assert code == 0, result
    data: dict[str, Any] = result.data
    return data


def test_both_parts_are_present_with_links_to_the_minute() -> None:
    settings = setup([("aaaaaaaaaaa", "2020-05-01", SMALL)])
    write_map(
        settings, "beliefs", ["2020-05-01 | interview | Small tools win. [src:aaaaaaaaaaa@125]"]
    )
    write_map(settings, "style", ["2020-05-01 | interview | Short plain sentences."])
    data = ask(SMALL)
    assert data["label"] == LABEL
    assert not data["no_source"]
    [said] = data["said"]
    assert said["text"] == SMALL
    assert "&t=125s" in said["link"]
    assert data["map_lines"]
    brief = data["brief"]
    assert brief.startswith("Write the answer") and LABEL in brief
    assert SAID_HEADING in brief and READING_HEADING in brief
    assert brief.index(SAID_HEADING) < brief.index(READING_HEADING)
    assert said["link"] in brief
    assert "Small tools win" in brief


def test_no_source_case_says_so_first_and_offers_no_statement() -> None:
    setup([("aaaaaaaaaaa", "2020-05-01", SMALL)])
    data = ask("zzzzzz qqqqqq xxxxxx")
    assert data["no_source"] and data["said"] == []
    assert data["no_source_line"] == NO_SOURCE_LINE
    assert NO_SOURCE_LINE in data["brief"]
    assert LABEL in data["brief"]


def test_as_of_keeps_only_statements_up_to_that_year() -> None:
    settings = setup([("aaaaaaaaaaa", "2014-05-01", SMALL), ("bbbbbbbbbbb", "2019-05-01", SMALL)])
    write_map(
        settings,
        "beliefs",
        [
            "2014-01-01 | interview | Old small belief.",
            "2019-01-01 | interview | New small belief.",
        ],
    )
    data = ask(SMALL, as_of=2016)
    assert [s["source_id"] for s in data["said"]] == ["aaaaaaaaaaa"]
    assert "As of 2016" in data["brief"]
    texts = " ".join(m["text"] for m in data["map_lines"])
    assert "Old small belief" in texts and "New small belief" not in texts


def test_held_out_talk_never_appears() -> None:
    settings = setup([("aaaaaaaaaaa", "2020-05-01", SMALL), ("bbbbbbbbbbb", "2020-06-01", SMALL)])
    write_holdout(settings, ["bbbbbbbbbbb"])
    data = ask(SMALL)
    assert [s["source_id"] for s in data["said"]] == ["aaaaaaaaaaa"]
    assert "bbbbbbbbbbb" not in data["brief"]


def test_a_book_passage_is_never_in_what_they_said() -> None:
    settings = setup([("aaaaaaaaaaa", "2020-05-01", SMALL)])
    write_book(settings, "small-tools", ["the smallest tool that could work was a hammer"])
    assert run("index build", {"avatar_id": AVATAR})[1] == 0
    data = ask("smallest tool hammer")
    assert all("book" not in s["source_id"] for s in data["said"])
    assert all(s["text"] != b["text"] for s in data["said"] for b in data["book_facts"])
    [book] = data["book_facts"]
    assert "not his words" in book["kind"]
    brief = data["brief"]
    assert brief.index("not his words") > brief.index(SAID_HEADING)
    assert ask("smallest tool hammer", books=False)["book_facts"] == []


def test_apply_returns_mental_models_statements_and_brief() -> None:
    settings = setup([("aaaaaaaaaaa", "2020-05-01", SMALL)])
    write_map(settings, "mental-models", ["2020-05-01 | interview | Ship the smallest tool first."])
    result, code = run("apply", {"avatar_id": AVATAR, "plan": "start with the smallest tool"})
    assert code == 0, result
    data = result.data
    assert data["label"] == LABEL
    assert [m["section"] for m in data["mental_models"]] == ["mental-models"]
    assert data["said"] and "&t=125s" in data["said"][0]["link"]
    assert LABEL in data["brief"] and "smallest tool first" in data["brief"]


def test_avatars_own_weak_cosine_replaces_the_global_one() -> None:
    settings = setup([("aaaaaaaaaaa", "2020-05-01", SMALL)])
    padded = f"{SMALL} qqqqqq xxxxxx"
    assert ask(padded)["said"]
    path = settings.avatars_dir / AVATAR / "avatar.yaml"
    path.write_text(path.read_text(encoding="utf-8") + "weak_cosine: 0.99\n", encoding="utf-8")
    assert ask(padded)["no_source"]
    assert ask(SMALL)["said"]


def _map_texts(settings: Settings, as_of: int | None) -> str:
    return " | ".join(m.text for m in map_lines(AVATAR, settings, "tools", as_of=as_of))


def _dated_map() -> Settings:
    settings = setup(
        [("old1", "2020-05-01", "Ada Example on tools."), ("new1", "2026-04-10", "Bo Sample")]
    )
    write_map(
        settings,
        "beliefs",
        [
            "- Ada Example likes small tools. [src:old1@10]",
            "- Bo Sample likes tiny tools. [src:old1@10] [src:new1@20]",
            "- Ada Example trusts unknown tools. [src:ghost@5]",
        ],
    )
    write_map(
        settings, "timeline", ["- 2026 (Apr): Bo Sample tools interview.", "- 2020: Ada tools."]
    )
    return settings


def test_map_line_with_late_year_is_dropped() -> None:
    texts = _map_texts(_dated_map(), 2025)
    assert "Bo Sample tools interview" not in texts
    assert "Ada tools" in texts


def test_map_line_citing_late_source_is_dropped_then_kept() -> None:
    settings = _dated_map()
    assert "tiny tools" not in _map_texts(settings, 2025)
    assert "tiny tools" in _map_texts(settings, 2026)


def test_map_line_with_unknown_source_is_kept() -> None:
    assert "unknown tools" in _map_texts(_dated_map(), 2025)


def test_map_without_as_of_keeps_all() -> None:
    texts = _map_texts(_dated_map(), None)
    assert "tiny tools" in texts
    assert "Bo Sample tools interview" in texts


def test_map_line_citing_a_hidden_talk_is_dropped() -> None:
    settings = _dated_map()
    (settings.avatars_dir / AVATAR / "holdout.json").write_text(
        json.dumps(
            {
                "format_version": 0,
                "picked_at": "2026-12-16",
                "seed": 1,
                "share": 0.1,
                "source_ids": ["new1"],
            }
        ),
        encoding="utf-8",
    )
    assert "tiny tools" not in _map_texts(settings, None)
    assert "small tools" in _map_texts(settings, None)
