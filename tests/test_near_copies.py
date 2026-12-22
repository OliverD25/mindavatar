import json
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from helpers import AVATAR, make_avatar, run
from map_helpers import add_talk, build, digest_answer, statement, work, write_statements
from mindavatar.core.audit import read_audit
from mindavatar.core.near_copies import find_copy_groups
from mindavatar.core.talk_rank import RankItem, best_talks


def event_text(tag: str, count: int = 6) -> list[str]:
    """Made-up statements of Ada Example: every word is unique to the event `tag`."""
    return [" ".join(f"{tag}{n}x{i}" for i in range(12)) for n in range(count)]


def rows(source_id: str, texts: list[str]) -> list[tuple[str, str]]:
    return [(source_id, t) for t in texts]


def test_uploads_of_one_event_are_grouped_by_date_and_overlap() -> None:
    same = event_text("hearing")
    pairs = rows("a", same) + rows("b", same[:5]) + rows("c", same)
    dates = {"a": date(2026, 12, 3), "b": date(2026, 12, 4), "c": date(2026, 12, 3)}
    [group] = find_copy_groups(dates, pairs)
    assert group.keep == "a"
    assert group.copies == ("b", "c")


def test_the_keeper_has_the_most_words_and_ties_go_to_the_earliest_id() -> None:
    same = event_text("forum")
    dates = {"x": date(2025, 11, 1), "y": date(2025, 11, 1), "z": date(2025, 11, 1)}
    [group] = find_copy_groups(dates, rows("x", same[:5]) + rows("y", same) + rows("z", same))
    assert group.keep == "y" and group.copies == ("x", "z")


def test_different_events_on_one_day_and_far_apart_dates_are_not_grouped() -> None:
    pairs = rows("a", event_text("first")) + rows("b", event_text("second"))
    pairs += rows("c", event_text("first"))
    dates = {"a": date(2026, 1, 1), "b": date(2026, 1, 1), "c": date(2026, 3, 1)}
    assert find_copy_groups(dates, pairs) == []


def test_a_short_clip_is_not_proof_of_a_copy() -> None:
    same = event_text("clip", 1)
    dates = {"a": date(2026, 1, 1), "b": date(2026, 1, 1)}
    assert find_copy_groups(dates, rows("a", same) + rows("b", same)) == []


def test_best_talks_gives_no_place_to_skipped_copies() -> None:
    items = [
        RankItem(i, f"Ada Example {i}", "interview", 2020, 1000.0 - n) for n, i in enumerate("abc")
    ]
    assert [t.id for t in best_talks(items, 2, frozenset({"a"}))] == ["b", "c"]


def setup_copies(copy_text: list[str] | None = None) -> Any:
    settings = make_avatar()
    same = event_text("hearing")
    rows_: list[dict[str, Any]] = []
    for sid, when, texts in [
        ("yt-a", "2020-05-01", same),
        ("yt-b", "2020-05-02", copy_text or same[:5]),
        ("yt-c", "2020-05-01", event_text("other")),
    ]:
        add_talk(sid, when)
        rows_ += [statement(sid, n, 10.0 * n, t) for n, t in enumerate(texts)]
    write_statements(settings, rows_)
    return settings


def test_map_build_step_a_digests_only_the_kept_talks() -> None:
    setup_copies()
    a, code = build()
    assert code == 0, a.error
    assert a.data["talks"] == 2 and a.data["near_copy_groups"] == 1
    assert a.data["copies_dropped"] == 1 and a.data["left_out_by_limit"] == 0


def test_map_build_step_b_ignores_digests_of_dropped_copies(tmp_path: Path) -> None:
    settings = setup_copies(event_text("different"))
    a, code = build()
    assert code == 0, a.error
    assert a.data["talks"] == 3 and a.data["near_copy_groups"] == 0
    work(tmp_path, a.data["batch_id"], digest_answer)
    # The statements change after step A: yt-b is now a copy of yt-a. Its digest stays in
    # the batch (no new digesting) and the map must not use it.
    same = event_text("hearing")
    write_statements(
        settings,
        [statement("yt-a", n, 10.0 * n, t) for n, t in enumerate(same)]
        + [statement("yt-b", n, 10.0 * n, t) for n, t in enumerate(same[:5])]
        + [statement("yt-c", n, 10.0 * n, t) for n, t in enumerate(event_text("other"))],
    )
    b, code = build()
    assert code == 0, b.error
    assert b.data["near_copy_groups"] == 1 and b.data["copies_dropped"] == 1
    digests = settings.library_dir / AVATAR / "map-build" / "digests.jsonl"
    ids = {json.loads(line)["source_id"] for line in digests.read_text("utf-8").splitlines()}
    assert ids == {"yt-a", "yt-c"}


def test_source_copies_lists_the_groups_and_changes_nothing() -> None:
    settings = setup_copies()
    result, code = run("source copies", {"avatar_id": AVATAR})
    assert code == 0, result.error
    assert result.data["near_copy_groups"] == 1 and result.data["talks_checked"] == 3
    [group] = result.data["groups"]
    assert group["keep"]["id"] == "yt-a" and [c["id"] for c in group["copies"]] == ["yt-b"]
    assert not (settings.library_dir / AVATAR / "map-build").exists()


def _month() -> str:
    return datetime.now(UTC).strftime("%Y-%m")


def states(settings: Any) -> dict[str, str]:
    result, code = run("source list", {"avatar_id": AVATAR})
    assert code == 0, result.error
    return {s["id"]: s["state"] for s in result.data["sources"]}


def test_source_copies_dry_run_with_mark_changes_nothing() -> None:
    settings = setup_copies()
    result, code = run("source copies", {"avatar_id": AVATAR, "mark": True}, dry_run=True)
    assert code == 0, result.error
    assert result.dry_run and result.data["marked"] == 1
    assert [m["id"] for m in result.data["marked_sources"]] == ["yt-b"]
    assert states(settings)["yt-b"] == "transcribed"
    audited = [r for r in read_audit(settings.library_dir, _month()) if r.action == "source.copies"]
    assert audited == []


def test_source_copies_mark_rejects_the_copies_and_not_the_keeper() -> None:
    settings = setup_copies()
    result, code = run("source copies", {"avatar_id": AVATAR, "mark": True})
    assert code == 0, result.error
    assert result.data["marked"] == 1 and result.data["already_rejected"] == 0
    assert result.data["marked_sources"] == [{"id": "yt-b", "reason": "copy of yt-a"}]
    assert states(settings) == {"yt-a": "transcribed", "yt-b": "rejected", "yt-c": "transcribed"}
    audit = read_audit(settings.library_dir, _month())
    records = [r for r in audit if r.action == "source.copies"]
    assert len(records) == 1 and records[0].inputs["mark"] is True
    assert any(c["id"] == "yt-b" and c["to"] == "rejected" for c in records[0].changes)


def test_source_copies_mark_twice_marks_nothing_new() -> None:
    settings = setup_copies()
    run("source copies", {"avatar_id": AVATAR, "mark": True})
    result, code = run("source copies", {"avatar_id": AVATAR, "mark": True})
    assert code == 0, result.error
    assert result.data["marked"] == 0 and result.data["near_copy_groups"] == 0
    assert result.changes == []
    assert states(settings)["yt-b"] == "rejected"


def test_source_copies_without_mark_leaves_states_alone() -> None:
    settings = setup_copies()
    result, _ = run("source copies", {"avatar_id": AVATAR})
    assert result.data["marked"] == 0
    assert states(settings)["yt-b"] == "transcribed"
