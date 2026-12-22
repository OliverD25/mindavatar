from pathlib import Path
from typing import Any

import pytest
import yaml

from helpers import AVATAR, make_avatar
from map_helpers import add_talk, build, statement, write_statements
from mindavatar.core.commands import CommandRefused
from mindavatar.core.settings import Settings
from mindavatar.core.talk_rank import DEFAULT_TALK_LIMIT, RankItem, best_talks, read_talk_limit
from sort_helpers import YES_FULL, cand, sort, vid
from test_sort_apply import finish, sources_of


def item(name: str, kind: str, year: int, duration: float = 1800.0, title: str = "") -> RankItem:
    return RankItem(name, title or f"Ada Example {name}", kind, year, duration)


def set_limit(settings: Settings, value: Any) -> None:
    path = settings.avatars_dir / AVATAR / "avatar.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["talk_limit"] = value
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


def test_kind_comes_first_podcast_by_title_then_panel_then_the_rest() -> None:
    items = [
        item("k1", "keynote", 2020),
        item("p1", "panel", 2020),
        item("i1", "interview", 2020),
        item("t1", "talk", 2020, title="Ada Example Podcast number 3"),
        item("o1", "other", 2020),
    ]
    assert [r.id for r in best_talks(items, 10)] == ["i1", "t1", "p1", "k1", "o1"]


def test_years_are_spread_before_any_year_gets_more_and_longer_comes_first() -> None:
    items = [
        item("a-short", "interview", 2018, 600),
        item("a-long", "interview", 2018, 3000),
        item("a-mid", "interview", 2018, 1800),
        item("b", "interview", 2020, 100),
        item("c", "interview", 2022, 200),
    ]
    assert [r.id for r in best_talks(items, 4)] == ["a-long", "b", "c", "a-mid"]
    assert [r.id for r in best_talks(items, 2)] == ["a-long", "b"]


def test_a_better_kind_beats_a_better_spread_and_ties_go_by_id() -> None:
    items = [
        item("k-2019", "keynote", 2019),
        item("i-1", "interview", 2020),
        item("i-0", "interview", 2020),
    ]
    assert [r.id for r in best_talks(items, 2)] == ["i-0", "i-1"]
    assert best_talks(items, 3) == best_talks(list(reversed(items)), 3)


def test_the_limit_is_300_when_absent_and_a_bad_value_is_refused() -> None:
    settings = make_avatar()
    assert read_talk_limit(AVATAR, settings) == DEFAULT_TALK_LIMIT == 300
    set_limit(settings, 5)
    assert read_talk_limit(AVATAR, settings) == 5
    set_limit(settings, 0)
    with pytest.raises(CommandRefused):
        read_talk_limit(AVATAR, settings)


def test_sort_apply_writes_only_the_best_and_lists_the_rest(tmp_path: Path) -> None:
    settings = make_avatar()
    set_limit(settings, 2)
    candidates = [
        cand(1, "Ada Example keynote", upload_date="2020-01-02"),
        cand(2, "Ada Example fireside", upload_date="2019-01-02"),
        cand(3, "Ada Example summit", upload_date="2021-01-02"),
    ]
    table: dict[str, dict[str, Any] | str] = {
        vid(1): YES_FULL,
        vid(2): YES_FULL | {"kind": "interview"},
        vid(3): YES_FULL | {"kind": "interview"},
    }
    finish(tmp_path, settings, candidates, table, {})
    dry, code = sort({"apply": True}, dry_run=True)
    assert code == 0 and dry.data["over_limit"]["count"] == 1
    assert sources_of(settings) == {}
    result, code = sort({"apply": True})
    assert code == 0, result.error
    assert result.data["talk_limit"] == 2 and result.data["over_limit"]["count"] == 1
    assert sorted(sources_of(settings)) == [f"yt-{vid(2)}", f"yt-{vid(3)}"]
    ids_file = Path(result.data["over_limit"]["ids_file"])
    assert ids_file.read_text(encoding="utf-8").split() == [vid(1)]
    assert result.data["added"] == sorted(result.data["added"]) and len(result.data["added"]) == 2


def test_sources_written_before_are_kept_even_over_the_limit(tmp_path: Path) -> None:
    settings = make_avatar()
    candidates = [
        cand(n, title, upload_date=f"20{10 + n}-01-02")
        for n, title in ((1, "Alpha keynote"), (2, "Beta fireside"), (3, "Gamma summit"))
    ]
    table: dict[str, dict[str, Any] | str] = {vid(n): YES_FULL for n in (1, 2, 3)}
    finish(tmp_path, settings, candidates, table, {})
    first, code = sort({"apply": True})
    assert code == 0 and len(first.data["added"]) == 3
    set_limit(settings, 1)
    again, code = sort({"apply": True})
    assert code == 0, again.error
    assert again.data["added"] == [] and again.data["over_limit"]["count"] == 0
    assert len(sources_of(settings)) == 3


def test_map_inputs_take_only_the_best_talks_and_report_the_rest() -> None:
    settings = make_avatar()
    set_limit(settings, 2)
    rows: list[dict[str, Any]] = []
    for sid, when, kind in [
        ("yt-a", "2018-05-01", "keynote"),
        ("yt-b", "2020-06-02", "interview"),
        ("yt-c", "2021-06-02", "interview"),
    ]:
        add_talk(sid, when, kind)
        rows += [statement(sid, n, 10.0 * n) for n in range(2)]
    write_statements(settings, rows)
    result, code = build()
    assert code == 0, result.error
    assert result.data["talk_limit"] == 2 and result.data["left_out_by_limit"] == 1
    assert result.data["talks"] == 2
