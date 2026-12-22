import json
from pathlib import Path
from typing import Any

import pytest

from helpers import AVATAR, make_avatar, run
from map_helpers import (
    add_talk,
    build,
    digest_answer,
    echo_lines,
    statement,
    work,
    write_statements,
)
from mindavatar.core.beliefmap import mapwrite
from mindavatar.core.beliefmap.digest import MAX_WORDS, split_statements
from mindavatar.core.beliefmap.inputs import StatementRow
from mindavatar.core.settings import Settings

TALKS = [("yt-a", "2018-05-01", "keynote"), ("yt-b", "2020-06-02", "interview")]


def setup_avatar(talks: list[tuple[str, str, str]] = TALKS) -> Settings:
    settings = make_avatar()
    rows: list[dict[str, Any]] = []
    for source_id, when, talk_kind in talks:
        add_talk(source_id, when, talk_kind)
        rows += [statement(source_id, n, 10.0 * n) for n in range(3)]
    write_statements(settings, rows)
    return settings


def test_full_build_writes_four_files_and_verifies(tmp_path: Path) -> None:
    settings = setup_avatar()
    dry, code = build(dry_run=True)
    assert code == 0 and dry.dry_run
    assert not (settings.library_dir / AVATAR / "map-build").exists()

    a, _ = build()
    assert a.data["step"] == "A" and a.data["talks"] == 2 and a.data["batch_items"] == 2
    waiting, _ = build()
    assert waiting.data["step"] == "wait" and waiting.data["pending"] == 2
    work(tmp_path, a.data["batch_id"], digest_answer)

    b, _ = build()
    assert b.data["step"] == "B" and b.data["round"] == 1
    assert (settings.library_dir / AVATAR / "map-build" / "digests.jsonl").is_file()
    work(tmp_path, b.data["batch_id"], echo_lines)

    c, code = build()
    assert code == 0
    assert c.data["step"] == "C" and c.data["dropped_lines"] == 0
    assert c.verify is not None and c.verify.passed
    map_dir = settings.avatars_dir / AVATAR / "map"
    beliefs = (map_dir / "beliefs.md").read_text(encoding="utf-8")
    assert beliefs.startswith("# Beliefs\n")
    assert "[src:yt-a@0]" in beliefs and "[src:yt-b@0]" in beliefs
    assert (map_dir / "mental-models.md").read_text(encoding="utf-8").startswith("# Mental models")
    assert "# Timeline" in (map_dir / "timeline.md").read_text(encoding="utf-8")
    assert "# Style" in (map_dir / "style.md").read_text(encoding="utf-8")

    again, _ = build()
    assert again.data["step"] == "done" and again.changes == []
    assert (map_dir / "beliefs.md").read_text(encoding="utf-8") == beliefs

    fresh, _ = build({"new": True})
    assert fresh.data["step"] == "A" and fresh.data["batch_id"] != a.data["batch_id"]
    assert list((settings.library_dir / AVATAR / "map-build").glob("state-*.json"))


def test_guard_drops_bad_lines_and_counts_them(tmp_path: Path) -> None:
    settings = setup_avatar()
    add_talk("book-x", "2015-01-01", "written", kind="book", role="about")
    a, _ = build()
    work(tmp_path, a.data["batch_id"], digest_answer)
    b, _ = build()

    def bad(_id: str, inp: dict[str, Any]) -> dict[str, Any]:
        if inp["section"] != "beliefs":
            return {"lines": ["- Fine claim. [src:yt-a@0]"]}
        return {
            "lines": [
                "- Good claim. [src:yt-a@0] [src:yt-b@10]",
                '- He says "this is far too long a quote" here. [src:yt-a@0]',
                '- He calls it "small". [src:yt-a@0]',
                "- No token at all.",
                "- Unknown source. [src:nope@5]",
                "- A book source. [src:book-x@5]",
                "- Broken token. [src:yt-a@x]",
                "## a heading is skipped",
                "",
            ]
        }

    work(tmp_path, b.data["batch_id"], bad)
    c, _ = build()
    assert c.data["dropped_lines"] == 5
    text = (settings.avatars_dir / AVATAR / "map" / "beliefs.md").read_text(encoding="utf-8")
    assert "- Good claim." in text and '"small"' in text
    assert "far too long" not in text and "nope" not in text and "book-x" not in text


def test_digest_entries_with_bad_cites_are_dropped(tmp_path: Path) -> None:
    setup_avatar()
    a, _ = build()

    def digest(_id: str, inp: dict[str, Any]) -> dict[str, Any]:
        sid = inp["source_id"]
        return {
            "beliefs": [
                {"text": "Good.", "cites": [{"source_id": sid, "start_s": 10}]},
                {"text": "Wrong second.", "cites": [{"source_id": sid, "start_s": 999}]},
                {"text": "Other talk.", "cites": [{"source_id": "yt-zzz", "start_s": 10}]},
                {"text": 'Quote "far too many words in here".', "cites": [{"source_id": sid}]},
            ]
        }

    work(tmp_path, a.data["batch_id"], digest)
    b, _ = build()
    assert b.data["dropped_digest_entries"] == 6
    kept = (tmp_path / "default-library" / AVATAR / "map-build" / "digests.jsonl").read_text()
    assert kept.count("Good.") == 2 and "Wrong second" not in kept


def test_hold_out_and_non_own_words_sources_are_skipped(tmp_path: Path) -> None:
    settings = setup_avatar([*TALKS, ("yt-c", "2021-01-01", "interview")])
    add_talk("art-d", "2019-01-01", "written", kind="article", role="about")
    write_statements(
        settings,
        [statement(s, 0, 1.0) for s in ("yt-a", "yt-b", "yt-c", "art-d")],
    )
    (settings.avatars_dir / AVATAR / "holdout.json").write_text(
        json.dumps(
            {
                "format_version": 0,
                "picked_at": "2026-12-16",
                "seed": 1,
                "share": 0.1,
                "source_ids": ["yt-c"],
            }
        ),
        encoding="utf-8",
    )
    a, _ = build()
    assert a.data["batch_items"] == 2 and a.data["held_out_skipped"] == 1
    items = run("job next", {"batch_id": a.data["batch_id"], "limit": 10})[0].data["items"]
    assert sorted(i["input"]["source_id"] for i in items) == ["yt-a", "yt-b"]


def test_own_book_sections_are_digested_but_a_book_about_him_is_not(tmp_path: Path) -> None:
    settings = setup_avatar(list(TALKS))
    add_talk("book-own-s1", "0170-01-01", "written", kind="book", role="own-words")
    add_talk("book-about", "2015-01-01", "written", kind="book", role="about")
    write_statements(
        settings,
        [statement(s, 0, 1.0) for s in ("yt-a", "yt-b", "book-own-s1", "book-about")],
    )
    a, _ = build()
    items = run("job next", {"batch_id": a.data["batch_id"], "limit": 10})[0].data["items"]
    assert sorted(i["input"]["source_id"] for i in items) == ["book-own-s1", "yt-a", "yt-b"]


def test_long_talk_is_cut_into_parts() -> None:
    word = "tool " * 4000
    rows = [
        StatementRow(id=f"s{n}", source_id="yt-a", start_s=float(n), text=word) for n in (2, 0, 1)
    ]
    parts = split_statements(rows)
    assert [[r.id for r in p] for p in parts] == [["s0"], ["s1"], ["s2"]]
    assert all(sum(len(r.text.split()) for r in p) <= MAX_WORDS for p in parts)
    short = [
        StatementRow(id=f"s{n}", source_id="yt-a", start_s=float(n), text="a b") for n in range(5)
    ]
    assert len(split_statements(short)) == 1


def test_big_section_is_written_in_rounds(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    talks = [(f"yt-{c}", f"20{10 + i}-01-01", "interview") for i, c in enumerate("abcdef")]
    settings = setup_avatar(talks)
    monkeypatch.setattr(mapwrite, "CAP_CHARS", 300)
    a, _ = build()
    work(tmp_path, a.data["batch_id"], digest_answer)
    b, _ = build()
    assert b.data["batch_items"] > 4  # the sections were cut into several items
    work(tmp_path, b.data["batch_id"], echo_lines)
    c, _ = build()
    assert c.data["step"] == "C" and c.data["round"] == 2 and "lines" not in c.data
    rounds = 2
    while "lines" not in c.data:
        work(tmp_path, c.data["batch_id"], echo_lines)
        c, _ = build()
        rounds += 1
        assert rounds < 8
    beliefs = (settings.avatars_dir / AVATAR / "map" / "beliefs.md").read_text(encoding="utf-8")
    assert beliefs.count("[src:") == 6
    assert c.verify is not None and c.verify.passed


def test_wrong_batch_id_is_refused(tmp_path: Path) -> None:
    setup_avatar()
    a, _ = build()
    result, code = build({"batch_id": "b_20260101_deadbeef"})
    assert code != 0 and not result.ok
    ok, code = build({"batch_id": a.data["batch_id"]})
    assert code == 0 and ok.data["step"] == "wait"


def test_no_statements_is_refused() -> None:
    make_avatar()
    result, code = build()
    assert code != 0 and result.error is not None and "statements" in result.error.message


def test_command_is_registered() -> None:
    from mindavatar.core.describe import default_registry

    assert default_registry().get("map build").changes_data


def test_reuse_digests_starts_from_the_old_digests_without_hidden_sources(tmp_path: Path) -> None:
    settings = setup_avatar()
    refused, code = build({"reuse_digests": True})
    assert code != 0 and refused.error is not None
    a, _ = build()
    work(tmp_path, a.data["batch_id"], digest_answer)
    b, _ = build()
    work(tmp_path, b.data["batch_id"], echo_lines)
    assert build()[1] == 0
    (settings.avatars_dir / AVATAR / "holdout.json").write_text(
        json.dumps(
            {
                "format_version": 0,
                "picked_at": "2026-12-16",
                "seed": 1,
                "share": 0.1,
                "source_ids": ["yt-b"],
            }
        ),
        encoding="utf-8",
    )
    again, code = build({"new": True, "reuse_digests": True})
    assert code == 0 and again.data["step"] == "B" and again.data["digest_entries"] > 0
    work(tmp_path, again.data["batch_id"], echo_lines)
    done, code = build()
    assert code == 0 and done.data["step"] == "C"
    beliefs = (settings.avatars_dir / AVATAR / "map" / "beliefs.md").read_text(encoding="utf-8")
    assert "[src:yt-a@0]" in beliefs and "yt-b" not in beliefs
