from pathlib import Path
from typing import Any

import pytest
import yaml

from helpers import AVATAR, make_avatar
from mindavatar.core.model.batches import load_batch, read_items
from mindavatar.core.settings import Settings
from mindavatar.readers.youtube.find import find_candidates
from mindavatar.readers.youtube.plan import find_dir, plan_path
from mindavatar.readers.youtube.sort_kind import SortOut
from mindavatar.readers.youtube.sort_rules import SortRules, find_copies, verdict_from_output
from sort_helpers import (
    YES_FULL,
    cand,
    give_details,
    snapshot,
    sort,
    verdicts_of,
    vid,
    work,
    write_candidates,
)
from test_find import NOW, FakeYouTubeClient


def sort_dir_of(settings: Settings) -> Path:
    return find_dir(settings, AVATAR) / "sort"


def out(speaks: str, form: str, kind: str = "talk") -> SortOut:
    return SortOut.model_validate(
        {"speaks": speaks, "kind": kind, "form": form, "reason": "because of the title"}
    )


def test_default_rules_file_is_made_and_never_overwritten(tmp_path: Path) -> None:
    settings = make_avatar()
    write_candidates(settings, [cand(1), cand(2)])
    result, code = sort()
    assert code == 0
    path = sort_dir_of(settings) / "rules.yaml"
    assert yaml.safe_load(path.read_text(encoding="utf-8")) == {
        "min_duration_s": 180,
        "clip_reject_under_s": 600,
        "trusted_channels": [],
        "blocked_channels": [],
        "blocked_title_words": [],
        "copy_duration_tolerance_s": 3,
        "copy_title_overlap": 0.6,
    }
    path.write_text(path.read_text(encoding="utf-8") + "# mine\n", encoding="utf-8", newline="\n")
    before = path.read_bytes()
    sort()
    assert path.read_bytes() == before


def test_each_rule_rejects_with_its_reason_and_step_a_sends_the_rest(tmp_path: Path) -> None:
    settings = make_avatar()
    write_candidates(
        settings,
        [
            cand(1, duration_s=100),
            cand(2, channel="Fan Reel"),
            cand(3, title="Ada Example REACTION video"),
            cand(4),
            cand(5, duration_s=None),
        ],
    )
    rules = sort_dir_of(settings) / "rules.yaml"
    rules.parent.mkdir(parents=True)
    rules.write_text(
        yaml.safe_dump({"blocked_channels": ["fan reel"], "blocked_title_words": ["reaction"]}),
        encoding="utf-8",
        newline="\n",
    )
    result, code = sort()
    assert code == 0 and result.data["step"] == "A" and result.data["rejected_by_rules"] == 3
    verdicts = verdicts_of(settings)
    assert {k: (v["reason"], v["decided_by"]) for k, v in verdicts.items()} == {
        vid(1): ("too short", "rule"),
        vid(2): ("blocked channel", "rule"),
        vid(3): ("reaction", "rule"),
    }
    batch = load_batch(result.data["batch_id"], settings)
    items = read_items(batch)
    assert [i.item_id for i in items] == [vid(4), vid(5)]
    assert items[0].input == {
        "person": "Ada Example",
        "person_summary": "A made-up engineer.",
        "title": "Ada Example talk number 4",
        "channel": "Example Summit",
        "duration_s": 1800.0,
        "description": None,
    }
    assert result.data["next_step"] == (
        f"A worker must work batch {batch.batch_id}; then run source sort again."
    )


def test_step_b_changes_nothing(tmp_path: Path) -> None:
    settings = make_avatar()
    write_candidates(settings, [cand(1), cand(2)])
    sort()
    before = snapshot(settings.library_dir / AVATAR)
    result, code = sort()
    assert code == 0 and result.data["step"] == "B" and result.data["pending"] == 2
    assert result.changes == []
    assert snapshot(settings.library_dir / AVATAR) == before


TABLE = [
    ("no", "full", 1800, "rejected"),
    ("yes", "edit", 1800, "rejected"),
    ("probably", "about", 1800, "doubtful"),
    ("unclear", "about", 300, "rejected"),
    ("no", "about", 1800, "rejected"),
    ("yes", "clip", 300, "rejected"),
    ("yes", "clip", 600, "doubtful"),
    ("probably", "clip", 1800, "doubtful"),
    ("yes", "full", 1800, "accepted"),
    ("probably", "full", 1800, "accepted"),
    ("unclear", "full", 1800, "doubtful"),
    ("yes", "unclear", 1800, "doubtful"),
    ("unclear", "unclear", 1800, "doubtful"),
]


@pytest.mark.parametrize(("speaks", "form", "length", "expected"), TABLE)
def test_verdict_table(speaks: str, form: str, length: int, expected: str) -> None:
    got = verdict_from_output(
        out(speaks, form, "interview"), cand(1, duration_s=length), SortRules(), "model-pass-1"
    )
    assert got.verdict == expected and got.kind == "interview" and got.decided_by == "model-pass-1"


def test_a_trusted_channel_is_never_rejected_by_the_model() -> None:
    rules = SortRules(trusted_channels=["example summit"])
    for speaks, form in [("no", "full"), ("yes", "edit"), ("yes", "clip")]:
        got = verdict_from_output(out(speaks, form), cand(1, duration_s=100), rules, "model-pass-1")
        assert got.verdict == "doubtful" and got.reason.startswith("trusted channel")
    fine = verdict_from_output(out("yes", "full"), cand(1), rules, "model-pass-1")
    assert fine.verdict == "accepted"


def run_pass_1(tmp_path: Path, table: dict[str, dict[str, Any] | str]) -> Any:
    result, _ = sort()
    work(tmp_path, result.data["batch_id"], table)
    return sort()


def test_step_c_writes_verdicts_and_summary_files(tmp_path: Path) -> None:
    settings = make_avatar()
    write_candidates(
        settings,
        [
            cand(1, channel="Alpha"),
            cand(2, channel="Alpha", duration_s=3600),
            cand(3, channel="Beta"),
            cand(4),
            cand(5),
            cand(6, duration_s=60),
        ],
    )
    table: dict[str, dict[str, Any] | str] = {
        vid(3): YES_FULL | {"kind": "interview"},
        vid(4): YES_FULL | {"speaks": "no"},
        vid(5): "worker could not read it",
    }
    result, code = run_pass_1(tmp_path, table)
    assert code == 0 and result.data["step"] == "C"
    assert result.data["counts"] == {"accepted": 3, "doubtful": 1, "rejected": 2}
    assert result.data["missing_results"] == 1
    assert result.data["next_step"] == (
        "Fetch details for 4 videos with source find; then run source sort again."
    )
    verdicts = verdicts_of(settings)
    assert (
        verdicts[vid(5)]["verdict"] == "doubtful"
        and verdicts[vid(5)]["reason"] == "no model result"
    )
    assert verdicts[vid(4)]["decided_by"] == "model-pass-1"
    summary = (sort_dir_of(settings) / "summary.md").read_text(encoding="utf-8")
    assert "- accepted: 3" in summary and "- total: 6" in summary
    assert "| year | interview | keynote | all |" in summary
    assert "| unknown | 1 | 2 | 3 |" in summary
    assert "- Alpha: 2" in summary and "- Beta: 1" in summary
    assert "Total accepted: 2.0 hours" in summary
    doubtful = (sort_dir_of(settings) / "doubtful.md").read_text(encoding="utf-8")
    assert "Ada Example talk number 5 | Example Summit | 30:00 |" in doubtful
    assert f"https://www.youtube.com/watch?v={vid(5)}" in doubtful


def test_waiting_for_details_changes_nothing(tmp_path: Path) -> None:
    settings = make_avatar()
    write_candidates(settings, [cand(1), cand(2)])
    run_pass_1(tmp_path, {})
    before = snapshot(settings.library_dir / AVATAR)
    result, code = sort()
    assert code == 0 and result.data["step"] == "wait-details" and result.data["need_details"] == 2
    assert snapshot(settings.library_dir / AVATAR) == before


def test_details_phase_skips_videos_the_sort_rejected(tmp_path: Path) -> None:
    settings = make_avatar()
    write_candidates(settings, [cand(1), cand(2), cand(3)])
    path = plan_path(settings, AVATAR)
    path.parent.mkdir(parents=True, exist_ok=True)
    plan = {"name": "Ada Example", "queries": [], "year_queries": False, "first_year": 2020}
    path.write_text(yaml.safe_dump(plan | {"last_year": 2026}), encoding="utf-8", newline="\n")
    sort_folder = sort_dir_of(settings)
    sort_folder.mkdir(parents=True)
    rejected = '{"video_id": "%s", "verdict": "rejected", "reason": "x", "decided_by": "rule"}\n'
    (sort_folder / "verdicts.jsonl").write_text(rejected % vid(2), encoding="utf-8", newline="\n")
    fake = FakeYouTubeClient()
    outcome = find_candidates(
        AVATAR,
        settings,
        fake,
        limit=None,
        new_only=False,
        with_details=True,
        dry_run=False,
        now=NOW,
    )
    assert sorted(fake.details_calls) == [vid(1), vid(3)]
    assert outcome.details_skipped_as_rejected == 1 and outcome.details_fetched == 2


def test_step_d_rejects_unavailable_and_sends_only_doubtful_with_descriptions(
    tmp_path: Path,
) -> None:
    settings = make_avatar()
    write_candidates(settings, [cand(1), cand(2), cand(3), cand(4)])
    table: dict[str, dict[str, Any] | str] = {
        vid(2): YES_FULL | {"speaks": "unclear"},
        vid(3): YES_FULL | {"speaks": "unclear"},
        vid(4): YES_FULL | {"speaks": "no"},
    }
    run_pass_1(tmp_path, table)
    give_details(
        settings,
        {
            vid(2): {"description": "x" * 2000},
            vid(3): {"details_fetched_at": None, "unavailable_reason": "Private video"},
            vid(4): {"description": "never sent"},
        },
    )
    result, code = sort()
    assert code == 0 and result.data["step"] == "D"
    assert result.data["unavailable_rejected"] == 1 and result.data["pass2_items"] == 1
    verdicts = verdicts_of(settings)
    assert verdicts[vid(3)]["verdict"] == "rejected"
    assert verdicts[vid(3)]["reason"] == "unavailable: Private video"
    [item] = read_items(load_batch(result.data["batch_id"], settings))
    assert item.item_id == vid(2) and item.input["description"] == "x" * 1500
    assert item.input["person_summary"] == "A made-up engineer."
    assert result.data["next_step"].startswith("A worker must work batch ")


def test_step_d_without_doubtful_goes_on_to_step_e(tmp_path: Path) -> None:
    settings = make_avatar()
    write_candidates(settings, [cand(1), cand(2)])
    run_pass_1(tmp_path, {})
    give_details(settings, {})
    result, code = sort()
    assert code == 0 and result.data["step"] == "E" and result.data["pass2_items"] == 0
    assert result.data["next_step"] == "Run source sort with apply to write the sources."


def test_step_e_reads_pass_2_and_updates_verdicts(tmp_path: Path) -> None:
    settings = make_avatar()
    write_candidates(settings, [cand(1, title="Alpha one"), cand(2, title="Beta two")])
    run_pass_1(
        tmp_path,
        {vid(1): YES_FULL | {"speaks": "unclear"}, vid(2): YES_FULL | {"speaks": "unclear"}},
    )
    give_details(settings, {})
    result, _ = sort()
    work(tmp_path, result.data["batch_id"], {vid(2): YES_FULL | {"speaks": "no"}})
    done, code = sort()
    assert code == 0 and done.data["step"] == "E" and done.data["results_read"] == 2
    verdicts = verdicts_of(settings)
    assert verdicts[vid(1)]["verdict"] == "accepted"
    assert verdicts[vid(1)]["decided_by"] == "model-pass-2"
    assert verdicts[vid(2)]["verdict"] == "rejected"


def test_a_later_find_starts_a_round_that_sorts_only_the_new_videos(tmp_path: Path) -> None:
    # The second run of stage 2 found new videos; the finished sort did not see them (2026-12-15).
    settings = make_avatar()
    first = [cand(1, title="Alpha keynote at the summit"), cand(2, title="Beta interview today")]
    write_candidates(settings, first)
    run_pass_1(tmp_path, {})
    give_details(settings, {})
    done, _ = sort()
    assert done.data["next_step"] == "Run source sort with apply to write the sources."
    later = [
        cand(3, title="Gamma fireside chat"),
        cand(4, title="Alpha keynote at the summit", channel="Reupload"),
        cand(5, duration_s=60),
        cand(6, title="Delta panel", channel="Other"),
    ]
    write_candidates(settings, first + later)
    give_details(settings, {vid(n): {"details_fetched_at": None} for n in (3, 4, 5, 6)})
    result, code = sort()
    assert code == 0 and result.data["step"] == "A" and result.data["round"] == 2
    assert result.data["rejected_by_rules"] == 1
    items = read_items(load_batch(result.data["batch_id"], settings))
    assert [i.item_id for i in items] == [vid(3), vid(4), vid(6)]
    work(tmp_path, result.data["batch_id"], {vid(6): YES_FULL | {"speaks": "unclear"}})
    sort()
    give_details(settings, {})
    result, code = sort()
    assert code == 0 and result.data["step"] == "D" and result.data["pass2_items"] == 1
    work(tmp_path, result.data["batch_id"], {})
    result, code = sort()
    assert code == 0 and result.data["step"] == "E"
    verdicts = verdicts_of(settings)
    assert verdicts[vid(1)]["verdict"] == "accepted" and verdicts[vid(2)]["verdict"] == "accepted"
    assert verdicts[vid(4)]["verdict"] == "rejected" and verdicts[vid(4)]["copy_of"] == vid(1)
    assert verdicts[vid(3)]["verdict"] == verdicts[vid(6)]["verdict"] == "accepted"
    again, _ = sort()
    assert again.data["step"] == "ready"


def test_a_round_where_the_rules_reject_every_new_video_ends_at_once(tmp_path: Path) -> None:
    settings = make_avatar()
    write_candidates(settings, [cand(1)])
    run_pass_1(tmp_path, {})
    give_details(settings, {})
    sort()
    write_candidates(settings, [cand(1), cand(2, duration_s=60)])
    give_details(settings, {})
    result, code = sort()
    assert code == 0 and result.data["round"] == 2 and result.data["rejected_by_rules"] == 1
    assert result.data["next_step"] == "Run source sort with apply to write the sources."
    assert verdicts_of(settings)[vid(2)]["verdict"] == "rejected"
    again, _ = sort()
    assert again.data["step"] == "ready"


def copies(*items: Any, rules: SortRules | None = None) -> dict[str, str]:
    return find_copies(list(items), rules or SortRules())


def test_copies_keep_the_trusted_channel() -> None:
    rules = SortRules(trusted_channels=["Official"])
    a = cand(
        1, "Ada Example keynote 2020 full", "Reupload", upload_date="2020-01-01", duration_s=3000
    )
    b = cand(
        2, "Ada Example keynote 2020 (full)", "Official", upload_date="2020-03-01", duration_s=3002
    )
    c = cand(
        3, "Full keynote Ada Example 2020", "Mirror", upload_date="2020-02-01", duration_s=2999
    )
    assert copies(a, b, c, rules=rules) == {vid(1): vid(2), vid(3): vid(2)}


def test_copies_without_a_trusted_channel_keep_the_earliest_date_then_most_views() -> None:
    a = cand(1, "Ada Example keynote 2020 full", "One", upload_date="2020-05-01", duration_s=3000)
    b = cand(2, "Ada Example keynote 2020 full", "Two", upload_date="2020-02-01", duration_s=3001)
    assert copies(a, b) == {vid(1): vid(2)}
    c = cand(3, "Ada Example keynote 2020 full", "Three", view_count=10, duration_s=3000)
    d = cand(4, "Ada Example keynote 2020 full", "Four", view_count=99, duration_s=3000)
    assert copies(c, d) == {vid(3): vid(4)}


def test_titles_that_overlap_too_little_or_lengths_that_differ_are_not_copies() -> None:
    a = cand(1, "Ada Example keynote about chips", duration_s=3000)
    b = cand(2, "Ada Example cooking show about robots", duration_s=3000)
    c = cand(3, "Ada Example keynote about chips", duration_s=3004)
    assert copies(a, b) == {}
    assert copies(a, c) == {}
    assert copies(a, cand(4, "Ada Example keynote about chips", duration_s=3003)) == {
        vid(4): vid(1)
    }
