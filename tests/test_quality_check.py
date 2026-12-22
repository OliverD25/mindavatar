import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from typer.testing import CliRunner

from helpers import AVATAR, make_avatar, run
from mindavatar.core.audit import read_audit
from mindavatar.core.mindfile import TranscriptPiece
from mindavatar.core.settings import Settings
from mindavatar.core.transcript_quality import check_quality, read_quality
from mindavatar.doors.cli import app
from quality_helpers import build, write_transcript

NOW = datetime(2026, 12, 15, 10, 0, tzinfo=UTC)
TALK_S = 1800.0


def _add(settings: Settings, source_id: str, pieces: list[TranscriptPiece] | None) -> Path | None:
    _, code = run(
        "source add",
        {
            "avatar_id": AVATAR,
            "source_id": source_id,
            "kind": "youtube",
            "role": "own-words",
            "title": f"Talk {source_id}",
            "url": f"https://example.org/video/{source_id}",
            "date": "2024-03-05",
            "talk_kind": "talk",
            "duration_s": TALK_S,
            "state": "transcribed",
        },
    )
    assert code == 0
    return None if pieces is None else write_transcript(settings, AVATAR, source_id, pieces)


def _setup() -> Settings:
    settings = make_avatar()
    _add(settings, "a-good", build(180, 25))
    _add(settings, "b-poor", build(90, 25, gap_s=10.0))
    _add(settings, "c-none", None)
    return settings


def _quality_file(settings: Settings, source_id: str) -> Path:
    return settings.library_dir / AVATAR / "sources" / source_id / "quality.json"


def _check(settings: Settings, **extra: Any) -> Any:
    args: dict[str, Any] = {"source_id": None, "dry_run": False, "now": NOW}
    return check_quality(AVATAR, settings, **{**args, **extra})


def test_measures_every_transcript_and_writes_quality_json() -> None:
    settings = _setup()
    outcome = _check(settings)
    assert outcome.measured == ["a-good", "b-poor"]
    assert outcome.no_transcript == ["c-none"]
    saved = json.loads(_quality_file(settings, "b-poor").read_text(encoding="utf-8"))
    assert saved["report"]["mark"] == "poor"
    assert saved["measured_at"] == "2026-12-15T10:00:00.000Z"
    assert len(saved["transcript_sha256"]) == 64
    assert not _quality_file(settings, "c-none").exists()
    report = read_quality(AVATAR, "a-good", settings)
    assert report is not None and report.mark == "good"
    assert read_quality(AVATAR, "c-none", settings) is None


def test_a_current_file_is_skipped() -> None:
    settings = _setup()
    _check(settings)
    before = _quality_file(settings, "a-good").read_bytes()
    outcome = _check(settings, now=datetime(2026, 12, 16, tzinfo=UTC))
    assert outcome.measured == []
    assert outcome.skipped == ["a-good", "b-poor"]
    assert _quality_file(settings, "a-good").read_bytes() == before


def test_a_changed_transcript_is_measured_again() -> None:
    settings = _setup()
    _check(settings)
    write_transcript(settings, AVATAR, "a-good", build(90, 25, gap_s=10.0))
    assert read_quality(AVATAR, "a-good", settings) is None
    outcome = _check(settings)
    assert outcome.measured == ["a-good"]
    assert outcome.skipped == ["b-poor"]
    report = read_quality(AVATAR, "a-good", settings)
    assert report is not None and report.mark == "poor"


def test_dry_run_writes_nothing() -> None:
    settings = _setup()
    outcome = _check(settings, dry_run=True)
    assert outcome.measured == ["a-good", "b-poor"]
    assert not _quality_file(settings, "a-good").exists()


def test_source_id_measures_only_that_source() -> None:
    settings = _setup()
    outcome = _check(settings, source_id="b-poor")
    assert outcome.measured == ["b-poor"]
    assert not _quality_file(settings, "a-good").exists()


def test_unknown_source_is_refused() -> None:
    settings = _setup()
    result, code = run("source quality", {"avatar_id": AVATAR, "source_id": "nope"})
    assert code != 0
    assert result.error is not None and "nope" in result.error.message
    assert not _quality_file(settings, "a-good").exists()


def test_command_result_and_one_audit_line() -> None:
    settings = _setup()
    result, code = run("source quality", {"avatar_id": AVATAR})
    assert code == 0, result.error
    data = result.data
    assert (data["measured"], data["skipped_current"], data["good"], data["poor"]) == (2, 0, 1, 1)
    assert data["no_transcript"] == 1
    assert [s["id"] for s in data["poor_sources"]] == ["b-poor"]
    assert "covers only" in data["poor_sources"][0]["reasons"][0]
    assert data["median_words_per_minute"] == 150
    assert data["median_coverage"] == 1.0
    assert "text" not in json.dumps(data["poor_sources"])
    month = datetime.now(UTC).strftime("%Y-%m")
    actions = [r.action for r in read_audit(settings.library_dir, month)]
    assert actions.count("source.quality") == 1
    again, _ = run("source quality", {"avatar_id": AVATAR})
    assert again.data["measured"] == 0 and again.data["skipped_current"] == 2
    assert again.data["poor"] == 1


def test_command_dry_run_has_no_audit_line_and_no_file() -> None:
    settings = _setup()
    result, code = run("source quality", {"avatar_id": AVATAR}, dry_run=True)
    assert code == 0 and result.dry_run
    assert not _quality_file(settings, "a-good").exists()
    month = datetime.now(UTC).strftime("%Y-%m")
    assert "source.quality" not in [r.action for r in read_audit(settings.library_dir, month)]


def test_cli_json() -> None:
    _setup()
    result = CliRunner().invoke(app, ["source", "quality", "--avatar-id", AVATAR, "--json"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["ok"] is True
    assert payload["data"]["poor"] == 1


def test_avatar_verify_passes_with_quality_files() -> None:
    _setup()
    run("source quality", {"avatar_id": AVATAR})
    result, code = run("avatar verify", {"avatar_id": AVATAR})
    assert code == 0, result.error
    assert not [c for c in result.data if c["status"] == "fail"], result.data
