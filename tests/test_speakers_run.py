import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from typer.testing import CliRunner

from helpers import AVATAR, make_avatar, run
from mindavatar.core.audit import read_audit
from mindavatar.core.model.batches import list_batches, load_batch, read_items
from mindavatar.core.settings import Settings
from mindavatar.core.speakers import speakers_dir
from mindavatar.core.transcript_quality import check_quality, read_quality
from mindavatar.doors.cli import app
from quality_helpers import write_transcript
from speaker_helpers import (
    add_source,
    library_snapshot,
    sources_snapshot,
    speakers,
    state_of,
    transcript_rows,
    unmarked,
    work,
)

MARK_FIELDS = ("speaker", "speaker_confidence")


def _setup() -> Settings:
    settings = make_avatar()
    add_source(settings, "a-one", unmarked(100))
    add_source(settings, "b-two", unmarked(10))
    add_source(settings, "c-none", None)
    add_source(settings, "d-cand", unmarked(10), state="accepted")
    return settings


def _plain(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{k: v for k, v in r.items() if k not in MARK_FIELDS} for r in rows]


def _round(tmp_path: Path, table: dict[str, Any] | None = None) -> Any:
    first, _ = speakers()
    assert first.data["step"] == "A", first
    work(tmp_path, first.data["batch_id"], table)
    final, code = speakers()
    assert code == 0 and final.data["step"] == "C", final
    return final


def test_step_a_makes_one_batch_for_all_fetched_sources(tmp_path: Path) -> None:
    settings = _setup()
    result, code = speakers()
    assert code == 0 and result.ok
    data = result.data
    assert data["step"] == "A" and data["batch_chunks"] == 3 and data["sources_waiting"] == 2
    assert data["batch_sources"] == 2 and data["batch_words"] == 880
    batch = load_batch(data["batch_id"], settings)
    assert batch.kind == "speaker-mark"
    items = read_items(batch)
    assert [i.item_id for i in items] == ["a-one:1", "a-one:2", "b-two:1"]
    assert (
        data["next_step"]
        == f"A worker must work batch {batch.batch_id}; then run source speakers again."
    )
    first = items[1].input
    assert first["person"] == "Ada Example" and first["talk_kind"] == "interview"
    assert (first["chunk_no"], first["chunks_total"]) == (2, 2)
    assert [p["i"] for p in first["context_before"]] == list(range(74, 80))
    assert [p["i"] for p in first["pieces"]] == list(range(80, 100))
    assert first["description"] is None and first["channel"] is None
    assert state_of(settings)["batch_id"] == batch.batch_id


def test_step_b_changes_nothing(tmp_path: Path) -> None:
    settings = _setup()
    a, _ = speakers()
    before = library_snapshot(settings)
    result, code = speakers()
    assert code == 0 and result.data["step"] == "B"
    assert result.data["pending"] == 3 and result.data["batch_id"] == a.data["batch_id"]
    assert "then run source speakers again" in result.data["next_step"]
    assert library_snapshot(settings) == before
    assert len(list_batches(settings)) == 1


def test_step_c_writes_marks_and_speakers_json(tmp_path: Path) -> None:
    settings = _setup()
    before = {s: transcript_rows(settings, s) for s in ("a-one", "b-two")}
    final = _round(tmp_path)
    for sid, old in before.items():
        rows = transcript_rows(settings, sid)
        assert _plain(rows) == _plain(old)
        assert all(list(r) == ["start_s", "end_s", "text", *MARK_FIELDS] for r in rows)
        assert rows[0]["speaker"] == "other"
    rows = transcript_rows(settings, "a-one")
    assert [r["speaker"] for r in rows[:3]] == ["other", "person", "person"]
    assert rows[80]["speaker"] == "other" and rows[81]["speaker_confidence"] == 0.8
    saved = json.loads(
        (settings.library_dir / AVATAR / "sources" / "b-two" / "speakers.json").read_text("utf-8")
    )
    assert saved["pieces"] == 10 and saved["chunks"] == 1 and saved["chunk_problems"] == {}
    assert saved["seconds"] == {"person": 90.0, "other": 10.0, "unsure": 0.0}
    assert saved["share"]["person"] == 0.9
    assert saved["transcript_sha256_before"] != saved["transcript_sha256_after"]
    assert saved["batch_id"] == load_batch(saved["batch_id"], settings).batch_id
    assert final.data["seconds"] == {"person": 1070.0, "other": 30.0, "unsure": 0.0}
    assert final.data["sources_marked"] == ["a-one", "b-two"]
    assert final.data["unsure_over_limit"] == [] and final.data["sources_waiting"] == 0
    assert final.verify is not None and final.verify.passed
    assert state_of(settings)["batch_id"] is None
    nothing, _ = speakers()
    assert nothing.data["step"] == "A" and "Nothing to do" in nothing.data["next_step"]
    assert len(list_batches(settings)) == 1


def test_step_c_keeps_existing_quality_reports_current(tmp_path: Path) -> None:
    settings = _setup()
    now = datetime(2026, 12, 16, tzinfo=UTC)
    check_quality(AVATAR, settings, source_id="a-one", dry_run=False, now=now)
    assert read_quality(AVATAR, "a-one", settings) is not None
    final = _round(tmp_path)
    assert final.data["quality_refreshed"] == 1
    assert read_quality(AVATAR, "a-one", settings) is not None
    folder = settings.library_dir / AVATAR / "sources" / "b-two"
    assert not (folder / "quality.json").exists()


def test_bad_cover_error_and_high_unsure_share(tmp_path: Path) -> None:
    settings = _setup()
    table: dict[str, Any] = {
        "a-one:1": {"runs": [{"from_i": 0, "to_i": 70, "speaker": "person", "confidence": 0.9}]},
        "a-one:2": "the worker could not read this chunk",
    }
    final = _round(tmp_path, table)
    rows = transcript_rows(settings, "a-one")
    assert {r["speaker"] for r in rows} == {"unsure"}
    assert all("speaker_confidence" not in r for r in rows)
    problems = state_of(settings)["problems"]
    assert "chunk ends" in problems["a-one:1"] or "piece" in problems["a-one:1"]
    assert "could not read" in problems["a-one:2"]
    assert final.data["chunks_with_problems"] == 2
    assert final.data["unsure_over_limit"] == [{"id": "a-one", "unsure_share": 1.0}]
    saved = json.loads(
        (settings.library_dir / AVATAR / "sources" / "a-one" / "speakers.json").read_text("utf-8")
    )
    assert set(saved["chunk_problems"]) == {"1", "2"}


def test_a_transcript_that_changed_is_skipped_then_picked_up(tmp_path: Path) -> None:
    settings = _setup()
    a, _ = speakers()
    write_transcript(settings, AVATAR, "b-two", unmarked(12))
    work(tmp_path, a.data["batch_id"])
    final, _ = speakers()
    assert final.data["skipped_changed"] == ["b-two"] and final.data["sources_marked"] == ["a-one"]
    assert final.data["sources_waiting"] == 1
    again = _round(tmp_path)
    assert again.data["sources_marked"] == ["b-two"]
    assert len(transcript_rows(settings, "b-two")) == 12


def test_second_round_after_a_change_marks_only_that_source(tmp_path: Path) -> None:
    settings = _setup()
    _round(tmp_path)
    write_transcript(settings, AVATAR, "b-two", unmarked(6))
    a, _ = speakers()
    assert a.data["step"] == "A" and a.data["batch_sources"] == 1 and a.data["batch_chunks"] == 1
    assert [i.item_id for i in read_items(load_batch(a.data["batch_id"], settings))] == ["b-two:1"]
    work(tmp_path, a.data["batch_id"])
    done, _ = speakers()
    assert done.data["sources_marked"] == ["b-two"]


def test_trial_changes_no_file_under_sources(tmp_path: Path) -> None:
    settings = _setup()
    add_source(settings, "e-late", unmarked(10), when="2024-05-05")
    before = sources_snapshot(settings)
    first, _ = speakers({"limit": 2})
    assert first.data["batch_sources"] == 2 and first.data["batch_chunks"] == 3
    folder = Path(first.data["speakers_folder"])
    assert folder.parent == speakers_dir(settings, AVATAR) and folder.name.startswith("_trial-")
    work(tmp_path, first.data["batch_id"])
    final, _ = speakers({"limit": 2})
    assert final.data["step"] == "C" and final.data["sources_marked"] == ["a-one", "b-two"]
    assert sources_snapshot(settings) == before
    assert not (speakers_dir(settings, AVATAR) / "state.json").exists()
    marked = [
        json.loads(x)
        for x in (folder / "b-two.transcript.jsonl").read_text("utf-8").split("\n")
        if x
    ]
    assert marked[0]["speaker"] == "other" and len(marked) == 10
    assert (folder / "b-two.speakers.json").is_file() and (folder / "state.json").is_file()
    assert final.verify is None
    real, _ = speakers()
    assert real.data["batch_sources"] == 3


def test_dry_run_writes_nothing_and_makes_no_batch(tmp_path: Path) -> None:
    settings = _setup()
    before = library_snapshot(settings)
    result, code = speakers(dry_run=True)
    assert code == 0 and result.dry_run and result.data["step"] == "A"
    assert result.data["batch_chunks"] == 3 and result.data["batch_sources"] == 2
    assert "dry run" in result.data["next_step"] and result.changes == []
    assert library_snapshot(settings) == before
    assert list_batches(settings) == []
    trial, _ = speakers({"limit": 1}, dry_run=True)
    assert trial.data["batch_sources"] == 1 and library_snapshot(settings) == before


def test_audit_has_one_line_per_real_changing_run(tmp_path: Path) -> None:
    settings = _setup()
    speakers(dry_run=True)
    a, _ = speakers()
    speakers()
    work(tmp_path, a.data["batch_id"])
    speakers()
    month = datetime.now(UTC).strftime("%Y-%m")
    actions = [r.action for r in read_audit(settings.library_dir, month)]
    assert actions.count("source.speakers") == 3


def test_commands_through_the_cli_with_json(tmp_path: Path) -> None:
    settings = _setup()
    runner = CliRunner()
    out = runner.invoke(app, ["source", "speakers", "--avatar-id", AVATAR, "--json"])
    assert out.exit_code == 0, out.output
    payload = json.loads(out.output)
    assert payload["ok"] and payload["data"]["step"] == "A"
    work(tmp_path, payload["data"]["batch_id"])
    done = json.loads(
        runner.invoke(app, ["source", "speakers", "--avatar-id", AVATAR, "--json"]).output
    )
    assert done["data"]["step"] == "C" and done["verify"]["passed"] is True
    sample = runner.invoke(
        app, ["source", "sample", "--avatar-id", AVATAR, "--n", "2", "--seed", "1", "--json"]
    )
    assert sample.exit_code == 0, sample.output
    assert len(json.loads(sample.output)["data"]["passages"]) == 2
    _, code = run("avatar verify", {"avatar_id": AVATAR})
    assert code == 0 and settings.library_dir.is_dir()


def test_unknown_source_and_bad_limit_are_refused() -> None:
    _setup()
    result, code = speakers({"source_id": "nope"})
    assert code == 2 and not result.ok
    result, code = speakers({"limit": 0})
    assert code == 2
