import json
from datetime import date
from pathlib import Path

from helpers import AVATAR, make_avatar, run
from mindavatar.core.mindfile import SourceMeta, TranscriptPiece
from mindavatar.core.statements import cut_statements
from statement_helpers import marked_source, talk

META = SourceMeta(
    id="s1",
    kind="youtube",
    role="own-words",
    title="Talk",
    url="https://example.org/v",
    date=date(2024, 3, 5),
    date_precision="day",
    talk_kind="panel",
    language="en",
    rights="copyrighted",
    state="transcribed",
)


def _p(start: float, end: float, words: int, speaker: str = "person") -> TranscriptPiece:
    return TranscriptPiece(
        start_s=start,
        end_s=end,
        text=" ".join(f"w{int(start)}x{i}" for i in range(words)),
        speaker=speaker,  # type: ignore[arg-type]
    )


def test_joins_consecutive_pieces_and_keeps_the_fields() -> None:
    found, dropped = cut_statements(META, [_p(10, 15, 6), _p(15, 20, 6)])
    assert dropped == 0 and len(found) == 1
    s = found[0]
    assert (s.id, s.source_id, s.date, s.start_s, s.end_s) == ("s1-10", "s1", META.date, 10, 20)
    assert s.talk_kind == "panel" and len(s.text.split()) == 12 and s.topics == []


def test_splits_at_other_speaker_gap_and_size() -> None:
    pieces = [
        _p(0, 5, 10),
        _p(5, 8, 10, "other"),
        _p(8, 12, 10),
        _p(21, 25, 10),  # gap of 9 seconds
        _p(25, 30, 100),
        _p(30, 35, 60),  # 100 + 60 is over 150
    ]
    found, dropped = cut_statements(META, pieces)
    assert [s.start_s for s in found] == [0, 8, 21, 30] and dropped == 0
    assert [len(s.text.split()) for s in found] == [10, 10, 110, 60]


def test_a_gap_of_exactly_eight_seconds_joins_and_short_ones_drop() -> None:
    found, dropped = cut_statements(META, [_p(0, 5, 5), _p(13, 18, 5), _p(40, 42, 7)])
    assert len(found) == 1 and found[0].end_s == 18 and dropped == 1


def test_same_second_ids_stay_unique() -> None:
    pieces = [_p(5.1, 5.4, 9), _p(5.5, 5.6, 9, "other"), _p(5.7, 6.0, 9)]
    found, _ = cut_statements(META, pieces)
    assert [s.id for s in found] == ["s1-5", "s1-5-2"]


def _build(**params: object) -> tuple[dict[str, object], int]:
    result, code = run("statements build", {"avatar_id": AVATAR, **params})
    return result.to_json_dict(), code


def test_build_reads_only_the_right_sources(tmp_path: Path) -> None:
    settings = make_avatar()
    marked_source(settings, "a-good", when="2020-01-01", pieces=talk({10: "other"}))
    marked_source(settings, "b-held", when="2021-01-01")
    marked_source(settings, "c-rejected", when="2022-01-01", state="rejected")
    marked_source(settings, "d-poor", when="2023-01-01", pieces=talk()[:5])
    marked_source(settings, "e-nomarks", when="2024-01-01")
    (settings.library_dir / AVATAR / "sources" / "e-nomarks" / "speakers.json").unlink()
    holdout = settings.avatars_dir / AVATAR / "holdout.json"
    holdout.write_text(
        json.dumps(
            {
                "format_version": 0,
                "picked_at": "2026-12-16",
                "seed": 1,
                "share": 0.1,
                "source_ids": ["b-held"],
            }
        ),
        encoding="utf-8",
    )
    out, code = _build()
    assert code == 0, out
    data = out["data"]
    assert data["sources_used"] == 1  # type: ignore[index]
    assert data["skipped"] == {  # type: ignore[index]
        "held out": 1,
        "quality not good": 1,
        "rejected": 1,
        "speakers not marked": 1,
    }
    lines = (settings.library_dir / AVATAR / "statements.jsonl").read_text(encoding="utf-8")
    rows = [json.loads(line) for line in lines.splitlines()]
    assert len(rows) == data["statements"] and rows  # type: ignore[index]
    assert {r["source_id"] for r in rows} == {"a-good"}
    assert all(8 <= len(r["text"].split()) <= 150 for r in rows)
    assert all(r["talk_kind"] == "interview" and r["date"] == "2020-01-01" for r in rows)
    verified, _ = run("avatar verify", {"avatar_id": AVATAR})
    assert not [c for c in verified.data if c["status"] == "fail"]


def test_source_id_run_writes_its_own_file_and_dry_run_nothing(tmp_path: Path) -> None:
    settings = make_avatar()
    marked_source(settings, "a-good", when="2020-01-01")
    library = settings.library_dir / AVATAR
    result, _ = run("statements build", {"avatar_id": AVATAR}, dry_run=True)
    assert result.data["statements"] > 0 and not (library / "statements.jsonl").exists()
    out, code = _build(source_id="a-good")
    assert code == 0, out
    assert (library / "statements.test-a-good.jsonl").is_file()
    assert not (library / "statements.jsonl").exists()


def test_unknown_source_is_refused(tmp_path: Path) -> None:
    make_avatar()
    out, code = _build(source_id="nope")
    assert code != 0 and "no source" in out["error"]["message"]  # type: ignore[index]
