import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from helpers import AVATAR, make_avatar, run
from mindavatar.core.audit import read_audit
from mindavatar.core.settings import Settings
from mindavatar.doors.cli import app
from mindavatar.readers.youtube.find import Candidate
from mindavatar.readers.youtube.plan import find_dir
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

UNCLEAR = YES_FULL | {"speaks": "unclear"}


def finish(
    tmp_path: Path,
    settings: Settings,
    candidates: list[Candidate],
    table: dict[str, dict[str, Any] | str],
    details: dict[str, dict[str, Any]] | None = None,
    table2: dict[str, dict[str, Any] | str] | None = None,
) -> None:
    write_candidates(settings, candidates)
    first, _ = sort()
    work(tmp_path, first.data["batch_id"], table)
    sort()
    give_details(settings, details or {})
    result, code = sort()
    assert code == 0
    if result.data["step"] == "D":
        work(tmp_path, result.data["batch_id"], table2 or {})
        result, code = sort()
    assert code == 0 and result.data["step"] == "E"


def sources_of(settings: Settings) -> dict[str, dict[str, Any]]:
    folder = settings.library_dir / AVATAR / "sources"
    found = folder.iterdir() if folder.is_dir() else iter(())
    metas = [json.loads((p / "meta.json").read_text(encoding="utf-8")) for p in found]
    return {m["id"]: m for m in metas}


def test_apply_writes_the_right_states_and_a_second_apply_changes_nothing(tmp_path: Path) -> None:
    settings = make_avatar()
    candidates = [
        cand(1, "Ada Example keynote", upload_date="2020-01-02"),
        cand(2, "Ada Example fireside chat", channel="Chat Hall"),
        cand(3, "Ada Example commentary"),
    ]
    table: dict[str, dict[str, Any] | str] = {
        vid(1): YES_FULL,
        vid(2): UNCLEAR | {"kind": "interview"},
        vid(3): YES_FULL | {"form": "edit"},
    }
    finish(
        tmp_path,
        settings,
        candidates,
        table,
        {vid(1): {"language": "en"}},
        {vid(2): UNCLEAR | {"kind": "interview"}},
    )
    result, code = sort({"apply": True})
    assert code == 0, result.error
    assert sorted(result.data["added"]) == [f"yt-{vid(1)}", f"yt-{vid(2)}"]
    assert result.verify is not None and result.verify.passed
    sources = sources_of(settings)
    assert sorted(sources) == [f"yt-{vid(1)}", f"yt-{vid(2)}"]
    first = sources[f"yt-{vid(1)}"]
    assert (first["state"], first["kind"], first["role"], first["talk_kind"]) == (
        "accepted",
        "youtube",
        "own-words",
        "keynote",
    )
    assert first["date"] == "2020-01-02" and first["publisher"] == "Example Summit"
    assert first["duration_s"] == 1800.0 and first["url"].endswith(vid(1))
    second = sources[f"yt-{vid(2)}"]
    assert second["state"] == "candidate" and second["talk_kind"] == "interview"
    before = snapshot(settings.library_dir / AVATAR) | snapshot(settings.avatars_dir / AVATAR)
    again, code = sort({"apply": True})
    assert code == 0 and again.data["added"] == [] and again.data["unchanged"] == 2
    assert again.changes == []
    assert before == snapshot(settings.library_dir / AVATAR) | snapshot(
        settings.avatars_dir / AVATAR
    )
    _, verify_code = run("avatar verify", {"avatar_id": AVATAR})
    assert verify_code == 0


def test_apply_is_refused_before_step_e_and_names_the_step(tmp_path: Path) -> None:
    settings = make_avatar()
    write_candidates(settings, [cand(1)])
    sort()
    result, code = sort({"apply": True})
    assert code == 2 and "step B" in result.error.message
    assert sources_of(settings) == {}


def test_candidates_without_an_upload_date_are_left_out_and_listed(tmp_path: Path) -> None:
    settings = make_avatar()
    finish(
        tmp_path,
        settings,
        [cand(1, "Alpha keynote"), cand(2, "Beta fireside")],
        {},
        {vid(2): {"upload_date": None}},
    )
    result, code = sort({"apply": True})
    assert code == 0
    assert result.data["added"] == [f"yt-{vid(1)}"]
    assert result.data["skipped_no_upload_date"] == [vid(2)]


def test_rejected_videos_are_never_written_as_sources(tmp_path: Path) -> None:
    settings = make_avatar()
    finish(tmp_path, settings, [cand(1), cand(2)], {vid(2): YES_FULL | {"speaks": "no"}})
    sort({"apply": True})
    assert list(sources_of(settings)) == [f"yt-{vid(1)}"]
    assert verdicts_of(settings)[vid(2)]["verdict"] == "rejected"


def test_trial_leaves_a_full_result_unchanged_and_apply_with_limit_is_refused(
    tmp_path: Path,
) -> None:
    settings = make_avatar()
    write_candidates(settings, [cand(n) for n in range(1, 9)])
    full, _ = sort()
    work(tmp_path, full.data["batch_id"], {})
    sort()
    sort_folder = find_dir(settings, AVATAR) / "sort"
    before = snapshot(sort_folder)
    jobs_before = {p.name for p in (settings.library_dir / "_jobs").iterdir()}
    trial, code = sort({"limit": 5})
    assert code == 0 and trial.data["step"] == "A" and trial.data["candidates"] == 5
    assert snapshot(sort_folder).items() >= before.items()
    new = {k: v for k, v in snapshot(sort_folder).items() if k not in before}
    assert new and all(k.startswith("_trial-") for k in new)
    assert len({p.name for p in (settings.library_dir / "_jobs").iterdir()} - jobs_before) == 1
    again, code = sort({"limit": 5})
    assert (
        code == 0
        and again.data["step"] == "B"
        and again.data["sort_folder"] == trial.data["sort_folder"]
    )
    refused, code = sort({"limit": 5, "apply": True})
    assert code == 2 and "limit" in refused.error.message
    assert sources_of(settings) == {}


def test_dry_run_says_the_step_and_writes_nothing(tmp_path: Path) -> None:
    settings = make_avatar()
    write_candidates(settings, [cand(1), cand(2, duration_s=30)])
    before = snapshot(settings.library_dir)
    result, code = sort(dry_run=True)
    assert code == 0 and result.dry_run and result.audit_id is None
    assert result.data["step"] == "A" and result.data["rejected_by_rules"] == 1
    assert result.data["batch_items"] == 1
    assert snapshot(settings.library_dir) == before
    assert not (settings.library_dir / "_jobs").exists()


def test_apply_dry_run_writes_nothing(tmp_path: Path) -> None:
    settings = make_avatar()
    finish(tmp_path, settings, [cand(1)], {})
    before = snapshot(settings.library_dir) | snapshot(settings.avatars_dir)
    result, code = sort({"apply": True}, dry_run=True)
    assert code == 0 and result.data["added"] == [f"yt-{vid(1)}"]
    assert snapshot(settings.library_dir) | snapshot(settings.avatars_dir) == before


def test_cli_with_json_and_one_audit_line_per_real_run(tmp_path: Path) -> None:
    settings = make_avatar()
    write_candidates(settings, [cand(1), cand(2)])
    first = CliRunner().invoke(app, ["source", "sort", "--avatar-id", AVATAR, "--json"])
    assert first.exit_code == 0, first.output
    payload = json.loads(first.output)
    assert payload["ok"] is True and payload["action"] == "source.sort"
    assert payload["data"]["step"] == "A" and payload["audit_id"]
    second = CliRunner().invoke(app, ["source", "sort", "--avatar-id", AVATAR, "--json"])
    assert json.loads(second.output)["data"]["step"] == "B"
    month = datetime.now(UTC).strftime("%Y-%m")
    records = [r for r in read_audit(settings.library_dir, month) if r.action == "source.sort"]
    assert len(records) == 2 and all(r.ok for r in records)


def test_source_sort_is_described() -> None:
    result = CliRunner().invoke(app, ["describe", "--json"])
    names = [c["name"] for c in json.loads(result.output)["data"]]
    assert "source sort" in names


@pytest.mark.parametrize("bad", [0, -1])
def test_limit_must_be_positive(bad: int) -> None:
    make_avatar()
    _, code = sort({"limit": bad})
    assert code == 2
