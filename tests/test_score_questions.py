import json
from pathlib import Path
from typing import Any

from helpers import AVATAR, make_avatar, run
from mindavatar.core.holdout import HOLDOUT_FILE
from mindavatar.core.mindfile import TranscriptPiece
from mindavatar.core.score.kinds import QaPairsIn
from mindavatar.core.score.questions import merge_duplicates
from mindavatar.core.score.windows import cut_windows, to_turns
from mindavatar.core.settings import Settings
from model_jobs.fakes import ScriptedWorker
from speaker_helpers import add_source


def piece(start: float, speaker: str, words: int, tag: str = "w") -> TranscriptPiece:
    return TranscriptPiece(
        start_s=start,
        end_s=start + 10.0,
        text=" ".join(f"{tag}{i}" for i in range(words)),
        speaker=speaker,  # type: ignore[arg-type]
    )


def dialogue(count: int, answer_words: int = 60) -> list[TranscriptPiece]:
    """Question (other, 10 words) then answer (person), repeated; 20 s per pair."""
    pieces: list[TranscriptPiece] = []
    for n in range(count):
        pieces.append(piece(n * 20.0, "other", 10, f"q{n}x"))
        pieces.append(piece(n * 20.0 + 10.0, "person", answer_words, f"a{n}x"))
    return pieces


def hide(settings: Settings, *ids: str) -> None:
    path = settings.avatars_dir / AVATAR / HOLDOUT_FILE
    path.write_text(
        json.dumps(
            {
                "format_version": 0,
                "picked_at": "2026-12-16",
                "seed": 1,
                "share": 0.1,
                "source_ids": list(ids),
            }
        ),
        encoding="utf-8",
    )


def step(params: dict[str, Any] | None = None, *, dry_run: bool = False) -> Any:
    return run("score questions", {"avatar_id": AVATAR, **(params or {})}, dry_run=dry_run)


def answer_all(inp: dict[str, Any], kind: str = "opinion") -> dict[str, Any]:
    """Finds each other-then-person pair in the turns, as a good model would."""
    turns = inp["turns"]
    pairs = []
    for a, b in zip(turns, turns[1:], strict=False):
        if a["speaker"] == "Other" and b["speaker"] == "Ada Example":
            pairs.append(
                {
                    "question": f"Question at {a['start_s']}?",
                    "q_start_s": a["start_s"],
                    "answer_start_s": b["start_s"],
                    "answer_end_s": b["end_s"],
                    "kind": kind,
                }
            )
    return {"pairs": pairs}


def work(tmp_path: Path, batch_id: str, answer: Any) -> None:
    folder = tmp_path / "work"
    folder.mkdir(exist_ok=True)
    ScriptedWorker(folder, answer).work_all(batch_id)


def read_questions(settings: Settings) -> list[dict[str, Any]]:
    path = settings.library_dir / AVATAR / "score" / "questions.jsonl"
    return [json.loads(x) for x in path.read_text(encoding="utf-8").split("\n") if x.strip()]


def test_to_turns_joins_pieces_and_labels_speakers() -> None:
    pieces = [piece(0, "other", 3), piece(10, "other", 2), piece(20, "person", 4)]
    turns = to_turns(pieces, "Ada Example")
    assert [(t.n, t.speaker, t.start_s, t.end_s) for t in turns] == [
        (1, "Other", 0.0, 20.0),
        (2, "Ada Example", 20.0, 30.0),
    ]
    assert len(turns[0].text.split()) == 5


def test_windows_cut_at_the_limit_with_overlap() -> None:
    turns = to_turns(dialogue(60, answer_words=100), "Ada Example")
    windows = cut_windows(turns)
    assert len(windows) > 1
    assert all(sum(len(t.text.split()) for t in w) <= 5000 for w in windows)
    assert windows[0][-1].n >= windows[1][0].n  # the seam is shared
    assert windows[-1][-1].n == turns[-1].n
    assert [w[0].n for w in windows] == sorted({w[0].n for w in windows})


def test_full_flow_writes_questions_with_text_from_the_transcript(tmp_path: Path) -> None:
    settings = make_avatar()
    add_source(settings, "hid1", dialogue(3), when="2020-01-10")
    add_source(settings, "hid2", dialogue(2), when="2021-02-11")
    add_source(settings, "open1", dialogue(5), when="2022-03-12")
    hide(settings, "hid1", "hid2")

    dry, code = step(dry_run=True)
    assert code == 0 and dry.data["step"] == "A"
    assert not (settings.library_dir / AVATAR / "score").exists()

    a, code = step()
    assert code == 0 and a.data["talks"] == 2 and a.data["batch_items"] == 2
    waiting, _ = step()
    assert waiting.data["step"] == "wait" and waiting.data["pending"] == 2
    bad, bad_code = step({"batch_id": "b_20200101_00000000"})
    assert bad_code != 0 and bad.error is not None

    def model(_id: str, inp: dict[str, Any]) -> dict[str, Any]:
        QaPairsIn.model_validate(inp)
        assert inp["source_id"] in {"hid1", "hid2"}
        return answer_all(inp)

    work(tmp_path, a.data["batch_id"], model)
    b, code = step()
    assert code == 0 and b.data["step"] == "B"
    assert b.data["kept"] == 5 and b.data["talks_with_questions"] == 2
    assert b.data["enough"] is False and "needs 100" in b.data["next_step"]
    rows = read_questions(settings)
    assert [r["id"] for r in rows] == ["hid1.q1", "hid1.q2", "hid1.q3", "hid2.q1", "hid2.q2"]
    first = rows[0]
    assert first["date"] == "2020-01-10" and first["kind"] == "opinion"
    assert first["answer_text"].startswith("a0x0 a0x1") and len(first["answer_text"].split()) == 60
    assert "q0x0" not in first["answer_text"]
    assert set(first) == {
        "id", "source_id", "date", "question", "q_start_s",
        "answer_start_s", "answer_end_s", "answer_text", "kind",
    }  # fmt: skip

    again, _ = step()
    assert again.data["step"] == "done" and again.changes == []
    fresh, _ = step({"new": True})
    assert fresh.data["step"] == "A" and fresh.data["batch_id"] != a.data["batch_id"]


def test_step_b_drops_short_answers_bad_times_and_duplicates(tmp_path: Path) -> None:
    settings = make_avatar()
    pieces = dialogue(2) + [piece(40, "other", 8, "qz"), piece(50, "person", 20, "az")]
    add_source(settings, "hid1", pieces, when="2020-01-10")
    hide(settings, "hid1")
    a, _ = step()

    def pair(q: float, s: float, e: float) -> dict[str, Any]:
        return {
            "question": "Why?",
            "q_start_s": q,
            "answer_start_s": s,
            "answer_end_s": e,
            "kind": "fact",
        }

    def model(_id: str, _inp: dict[str, Any]) -> dict[str, Any]:
        return {
            "pairs": [
                pair(0, 10, 20),  # good
                pair(0.5, 10.5, 20),  # the same pair again, from the next window
                pair(20, 30, 40),  # good
                pair(40, 50, 60),  # answer has 20 words: too short
                pair(20, 30, 25),  # the end is before the start
            ]
        }

    work(tmp_path, a.data["batch_id"], model)
    b, _ = step()
    assert b.data["kept"] == 2 and b.data["pairs_read"] == 5
    assert b.data["duplicates_removed"] == 1
    assert b.data["dropped_short_answer"] == 1 and b.data["dropped_bad_times"] == 1
    assert [r["q_start_s"] for r in read_questions(settings)] == [0, 20]


def test_overlapping_windows_do_not_repeat_a_question(tmp_path: Path) -> None:
    settings = make_avatar()
    add_source(settings, "hid1", dialogue(60, answer_words=100), when="2020-01-10")
    hide(settings, "hid1")
    a, _ = step()
    assert a.data["batch_items"] > 1
    work(tmp_path, a.data["batch_id"], lambda _id, inp: answer_all(inp))
    b, _ = step()
    assert b.data["kept"] == 60 and b.data["duplicates_removed"] > 0
    assert len({r["q_start_s"] for r in read_questions(settings)}) == 60


def test_merge_duplicates_keeps_the_longer_answer() -> None:
    def row(source: str, q: float, a: float, words: int) -> dict[str, Any]:
        return {
            "source_id": source,
            "q_start_s": q,
            "answer_start_s": a,
            "answer_text": " ".join(["w"] * words),
        }

    rows = [row("x", 0, 10, 50), row("x", 1, 11, 70), row("y", 0, 10, 40)]
    kept, dropped = merge_duplicates(rows)
    assert dropped == 1 and [len(r["answer_text"].split()) for r in kept] == [70, 40]


def test_refuses_without_hidden_talks_and_never_reads_open_talks() -> None:
    make_avatar()
    out, code = step()
    assert code != 0 and out.error is not None
    assert "hidden" in out.error.message
