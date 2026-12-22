import json
import shutil
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from typer.testing import CliRunner

from helpers import AVATAR, make_avatar, run
from mindavatar.core.audit import read_audit
from mindavatar.core.report import build_report
from mindavatar.core.report_text import render_report_text
from mindavatar.core.settings import Settings
from mindavatar.doors.cli import app
from report_helpers import add_meta, add_transcript, pieces, put_lines

NOW = datetime(2026, 12, 15, 10, 0, 0, tzinfo=UTC)


def _setup() -> Settings:
    settings = make_avatar()
    add_meta(settings, "a1", state="transcribed", year=2020, kind="keynote", method="captions")
    four = [
        (0, 10, "one two three four five", "person"),
        (10, 20, "one two three four five", "person"),
        (20, 30, "one two three four five", "other"),
        (30, 40, "one two three four five", "unsure"),
    ]
    add_transcript(settings, "a1", four, mark="good", marked=True)
    add_meta(
        settings, "a2", state="transcribed", year=2020, kind="interview", method="speech-to-text"
    )
    two = [(0, 30, "one two three four five six", "person")]
    two.append((30, 60, "one two three four five six", "unsure"))
    add_transcript(settings, "a2", two, mark="poor", marked=True)
    add_meta(settings, "b1", state="fetched", year=2021, kind="keynote", method="captions")
    add_transcript(settings, "b1", pieces(2, 4, "person"), mark="poor")
    add_meta(settings, "b2", state="no-captions", year=2021, kind="talk")
    add_meta(settings, "c1", state="accepted", year=2022, kind="interview")
    add_meta(settings, "c2", state="candidate", year=2022, kind="panel")
    add_meta(settings, "c3", state="rejected", year=2022, kind="talk")
    add_meta(settings, "d1", state="fetched", year=2021, kind="interview", method="captions")
    add_transcript(settings, "d1", pieces(3, 3, "unsure"))
    find = settings.library_dir / AVATAR / "find"
    put_lines(
        find / "candidates.jsonl",
        [
            {"video_id": "v1", "details_fetched_at": "2026-12-01T00:00:00Z"},
            {"video_id": "v2", "details_fetched_at": "2026-12-01T00:00:00Z"},
            {"video_id": "v3", "unavailable_reason": "private"},
        ],
    )
    put_lines(
        find / "find-log.jsonl",
        [
            {"ended": "2026-12-01T10:00:00Z", "new_ids": ["v1", "v2", "v3"]},
            {"ended": "2026-12-02T10:00:00Z", "new_ids": ["v4", "v5", "v6", "v7"]},
        ],
    )
    put_lines(
        find / "sort" / "verdicts.jsonl",
        [
            {"video_id": "v1", "verdict": "accepted"},
            {"video_id": "v2", "verdict": "accepted"},
            {"video_id": "v3", "verdict": "rejected"},
        ],
    )
    return settings


def test_every_number_of_the_report() -> None:
    settings = _setup()
    r = build_report(AVATAR, settings, now=NOW)
    assert r.made_at == "2026-12-15T10:00:00.000Z"
    assert r.sources.total == 8
    assert r.sources.by_state == {
        "accepted": 1,
        "candidate": 1,
        "fetched": 2,
        "no-captions": 1,
        "rejected": 1,
        "transcribed": 2,
    }
    assert r.sources.by_talk_kind == {"interview": 3, "keynote": 2, "talk": 1}
    assert r.sources.by_year == {"2020": 2, "2021": 3, "2022": 1}
    t = r.transcripts
    assert t.with_transcript == 4
    assert t.by_method == {"captions": 3, "speech-to-text": 1}
    assert t.share_of_kept == round(4 / 6, 4)
    assert t.video_hours == 4.0
    assert t.transcript_hours == 0.04
    assert t.transcript_hours_by_year == {"2020": 0.03, "2021": 0.01}
    assert t.words == 49
    assert t.quality == {"good": 1, "not measured": 1, "poor": 2}
    assert t.unreadable_lines == 0
    sp = r.speakers
    assert (sp.marked, sp.not_marked) == (2, 2)
    assert sp.seconds == {"person": 50.0, "other": 10.0, "unsure": 40.0}
    assert sp.words == {"person": 16, "other": 5, "unsure": 11}
    assert sp.unsure_share == 0.4
    assert sp.over_unsure_limit == 1
    assert r.person_words_by_year == {"2020": 16}
    assert r.person_hours == 0.01
    f = r.finder
    assert f is not None
    assert (f.candidates, f.with_details, f.unavailable) == (3, 2, 1)
    assert f.verdicts == {"accepted": 2, "rejected": 1}
    assert (f.last_run_at, f.last_run_new_videos, f.runs) == ("2026-12-02T10:00:00Z", 4, 2)
    m = r.missing
    assert m.accepted_not_fetched.ids == ["c1"]
    assert m.no_transcript.ids == ["b2", "c1"]
    assert m.poor_not_speech_to_text.ids == ["b1"]
    assert m.not_marked.ids == ["b1", "d1"]
    assert m.unsure_over_limit.ids == ["a2"]


def test_a_changed_transcript_makes_its_quality_file_not_count() -> None:
    settings = _setup()
    path = settings.library_dir / AVATAR / "sources" / "a1" / "transcript.jsonl"
    path.write_text(path.read_text(encoding="utf-8") + "\n", encoding="utf-8", newline="\n")
    r = build_report(AVATAR, settings, now=NOW)
    assert r.transcripts.quality == {"not measured": 2, "poor": 2}
    assert r.speakers.marked == 1


def test_a_long_list_is_cut_to_fifty_ids_with_the_full_count() -> None:
    settings = make_avatar()
    for i in range(60):
        add_meta(settings, f"s{i:02d}", state="accepted", year=2021, kind="talk")
    r = build_report(AVATAR, settings, now=NOW)
    assert r.missing.no_transcript.count == 60
    assert r.missing.no_transcript.ids == [f"s{i:02d}" for i in range(50)]
    assert "first 50 shown" in render_report_text(r)


def test_no_find_folder_gives_null_finder() -> None:
    settings = _setup()
    shutil.rmtree(settings.library_dir / AVATAR / "find")
    r = build_report(AVATAR, settings, now=NOW)
    assert r.finder is None
    assert "no find files" in render_report_text(r)


def test_a_verdicts_file_is_optional() -> None:
    settings = _setup()
    (settings.library_dir / AVATAR / "find" / "sort" / "verdicts.jsonl").unlink()
    f = build_report(AVATAR, settings, now=NOW).finder
    assert f is not None and f.verdicts is None


def test_an_avatar_with_no_sources_gives_zeros() -> None:
    settings = make_avatar()
    r = build_report(AVATAR, settings, now=NOW)
    assert r.sources.total == 0
    assert r.transcripts.share_of_kept == 0.0
    assert r.speakers.unsure_share == 0.0
    assert r.person_words_by_year == {}
    assert r.finder is None
    assert r.missing.no_transcript.count == 0
    assert "no talks yet" in render_report_text(r)


def test_the_text_report_holds_the_year_table() -> None:
    text = render_report_text(build_report(AVATAR, _setup(), now=NOW))
    assert "year   talks   hours  own words" in text
    assert "2020       2     0.0         16" in text
    assert "2021       3     0.0          0" in text
    assert "2022       1     0.0          0" in text
    assert "accepted, not fetched: 1" in text


def _snapshot(settings: Settings) -> set[str]:
    base = settings.library_dir / AVATAR
    return {p.relative_to(base).as_posix() for p in base.rglob("*") if p.is_file()}


def _audit_actions(settings: Settings) -> list[str]:
    month = datetime.now(UTC).strftime("%Y-%m")
    return [r.action for r in read_audit(settings.library_dir, month)]


def test_save_writes_two_files_and_lists_them() -> None:
    settings = _setup()
    before = _snapshot(settings)
    result, code = run("source report", {"avatar_id": AVATAR, "save": True})
    assert code == 0
    assert len(result.changes) == 2
    new = sorted(_snapshot(settings) - before)
    assert len(new) == 2
    assert [p.split(".")[-1] for p in new] == ["json", "md"]
    assert all(p.startswith("reports/") for p in new)
    assert sorted(c.to for c in result.changes) == [f"{AVATAR}/{p}" for p in new]
    saved = json.loads((settings.library_dir / AVATAR / new[0]).read_text(encoding="utf-8"))
    assert saved["sources"]["total"] == 8
    md = (settings.library_dir / AVATAR / new[1]).read_text(encoding="utf-8")
    assert md == result.data["text"]
    assert "source.report" in _audit_actions(settings)


def test_dry_run_and_no_save_write_no_report_files() -> None:
    settings = _setup()
    before = _snapshot(settings)
    result, code = run("source report", {"avatar_id": AVATAR, "save": True}, dry_run=True)
    assert code == 0 and result.dry_run
    assert len(result.changes) == 2
    assert _snapshot(settings) == before
    assert "source.report" not in _audit_actions(settings)
    result, code = run("source report", {"avatar_id": AVATAR})
    assert code == 0 and result.changes == []
    assert _snapshot(settings) == before


def test_command_through_the_cli_with_json() -> None:
    _setup()
    result = CliRunner().invoke(app, ["source", "report", "--avatar-id", AVATAR, "--json"])
    assert result.exit_code == 0
    out: dict[str, Any] = json.loads(result.output)
    assert out["ok"] is True
    assert out["data"]["sources"]["total"] == 8
    assert "Library report for" in out["data"]["text"]


def test_a_big_library_is_read_fast(tmp_path: Path) -> None:
    settings = make_avatar()
    for i in range(60):
        sid = f"big{i:02d}"
        add_meta(
            settings, sid, state="transcribed", year=2018 + i % 5, kind="talk", method="captions"
        )
        add_transcript(settings, sid, pieces(300, 12, "person"), mark="good", marked=True)
    started = time.perf_counter()
    r = build_report(AVATAR, settings, now=NOW)
    assert time.perf_counter() - started < 10
    assert r.speakers.marked == 60
    assert r.transcripts.words == 60 * 300 * 12
