import json
from pathlib import Path
from typing import Any

import pytest

from helpers import AVATAR, make_avatar, run
from index_helpers import (
    FakeEmbedder,
    source,
    statement,
    write_holdout,
    write_sources,
    write_statements,
)
from mindavatar.core.index import embedder as embedder_module
from mindavatar.core.label import LABEL
from mindavatar.core.model.batches import list_batches, load_batch, read_items
from mindavatar.core.score.answer_kinds import ScoreAnswerIn, ScoreJudgeIn
from mindavatar.core.settings import Settings
from model_jobs.fakes import ScriptedWorker

OLD = "start with the smallest tool that could work"
NEW = "the smallest tool beats a big plan every single year"
OLD_MAP = "2019-01-01 | interview | Small tools win."
NEW_MAP = "2022-01-01 | interview | Big plans lose."


@pytest.fixture(autouse=True)
def fake_model(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(embedder_module, "make_embedder", FakeEmbedder)


def question(n: int, when: str, kind: str, text: str) -> dict[str, Any]:
    return {
        "id": f"hid1.q{n}",
        "source_id": "hid1",
        "date": when,
        "question": text,
        "q_start_s": 1.0,
        "answer_start_s": 5.0,
        "answer_end_s": 50.0,
        "answer_text": f"REAL ANSWER {n} words words words",
        "kind": kind,
    }


def setup() -> Settings:
    settings = make_avatar()
    write_sources(
        settings,
        [
            source("aaaaaaaaaaa", "Talk old", "interview", "2019-05-01"),
            source("bbbbbbbbbbb", "Talk new", "interview", "2022-05-01"),
        ],
    )
    write_statements(
        settings,
        [
            statement("st-a", "aaaaaaaaaaa", "2019-05-01", OLD, 125.0),
            statement("st-b", "bbbbbbbbbbb", "2022-05-01", NEW, 125.0),
        ],
    )
    assert run("index build", {"avatar_id": AVATAR})[1] == 0
    write_holdout(settings, ["hid1"])
    folder = settings.avatars_dir / AVATAR / "map"
    folder.mkdir(exist_ok=True)
    (folder / "beliefs.md").write_text(f"# B\n\n{OLD_MAP}\n{NEW_MAP}\n", encoding="utf-8")
    rows = [
        question(1, "2020-05-01", "opinion", "Should we start with the smallest tool?"),
        question(2, "2023-05-01", "fact", "Is the smallest tool better than a big plan?"),
        question(3, "2023-06-01", "story", "Tell us about the smallest tool and plans."),
    ]
    path = settings.library_dir / AVATAR / "score" / "questions.jsonl"
    path.parent.mkdir(parents=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    return settings


def step(params: dict[str, Any] | None = None, *, dry_run: bool = False) -> Any:
    return run("avatar score", {"avatar_id": AVATAR, **(params or {})}, dry_run=dry_run)


def work(tmp_path: Path, batch_id: str, answer: Any) -> None:
    folder = tmp_path / "work"
    folder.mkdir(exist_ok=True)
    ScriptedWorker(folder, answer).work_all(batch_id)


def items_of(settings: Settings, batch_id: str) -> dict[str, dict[str, Any]]:
    return {i.item_id: i.input for i in read_items(load_batch(batch_id, settings))}


def writes_answer(_id: str, inp: dict[str, Any]) -> dict[str, Any]:
    ScoreAnswerIn.model_validate(inp)
    return {"answer": f"{LABEL}\nI would start small, as always. {LABEL}"}


SCORES = {"hid1.q1": (2, 2, 2), "hid1.q2": (1, 1, 1), "hid1.q3": (0, 0, 0)}


def judges(_id: str, inp: dict[str, Any]) -> dict[str, Any]:
    ScoreJudgeIn.model_validate(inp)
    p, r, f = SCORES[inp["question_id"]]
    return {"position": p, "reasoning": r, "facts": f, "note": "short"}


def score_folder(settings: Settings, build_id: str) -> Path:
    return settings.library_dir / AVATAR / "score" / "runs" / build_id


def test_three_steps_write_the_score(tmp_path: Path) -> None:
    settings = setup()
    a, code = step({"build_id": "b1"})
    assert code == 0 and a.data["step"] == "A" and a.data["batch_items"] == 3
    waiting, _ = step({"build_id": "b1"})
    assert waiting.data["step"] == "wait" and waiting.data["pending"] == 3
    bad, bad_code = step({"build_id": "b1", "batch_id": "b_20200101_00000000"})
    assert bad_code != 0 and bad.error is not None

    work(tmp_path, a.data["batch_id"], writes_answer)
    b, code = step({"build_id": "b1"})
    assert code == 0 and b.data["step"] == "B" and b.data["batch_items"] == 3
    answers = [
        json.loads(x)
        for x in (score_folder(settings, "b1") / "answers.jsonl").read_text("utf-8").split("\n")
        if x
    ]
    assert len(answers) == 3 and all(LABEL not in x["answer"] for x in answers)

    work(tmp_path, b.data["batch_id"], judges)
    c, code = step({"build_id": "b1"})
    assert code == 0 and c.data["step"] == "C"
    assert c.data["questions"] == 3 and c.data["overall"] == 50.0
    assert c.data["mean"] == {"position": 1.0, "reasoning": 1.0, "facts": 1.0}
    assert c.data["per_kind"]["opinion"]["overall"] == 100.0
    assert c.data["per_kind"]["story"]["overall"] == 0.0

    folder = score_folder(settings, "b1")
    stored = json.loads((folder / "score.json").read_text(encoding="utf-8"))
    assert stored["build_id"] == "b1" and stored["questions"] == 3 and stored["date"]
    assert len(stored["per_question"]) == 3
    shared = json.loads((settings.avatars_dir / AVATAR / "score.json").read_text("utf-8"))
    assert shared["score"] == 0.5 and shared["questions"] == 3 and shared["build"] == "b1"
    report = (folder / "report.md").read_text(encoding="utf-8")
    assert "hid1.q3" in report and "REAL ANSWER" not in report

    again, _ = step({"build_id": "b1"})
    assert again.data["step"] == "done" and again.data["overall"] == 50.0
    assert again.changes == []
    (settings.avatars_dir / AVATAR / "score.json").unlink()
    step({"build_id": "b1"})
    assert (settings.avatars_dir / AVATAR / "score.json").exists()
    fresh, _ = step({"build_id": "b1", "new": True})
    assert fresh.data["step"] == "A" and fresh.data["batch_id"] != a.data["batch_id"]


def test_as_of_is_the_year_of_each_question(tmp_path: Path) -> None:
    settings = setup()
    a, _ = step({"build_id": "b1"})
    items = items_of(settings, a.data["batch_id"])
    early, late = items["hid1.q1"], items["hid1.q2"]
    assert OLD in early["brief"] and NEW not in early["brief"]
    assert "As of 2020" in early["brief"] and "As of 2023" in late["brief"]
    assert OLD_MAP in early["brief"]
    assert "Big plans lose." not in early["brief"]  # dated 2022, after the talk of 2020
    assert "Big plans lose." in late["brief"]
    assert [s["text"] for s in early["sourced"]["said"]] == [OLD]
    assert NEW in {s["text"] for s in late["sourced"]["said"]}
    assert "REAL ANSWER" not in json.dumps(items)


def test_judge_input_holds_no_build_and_the_order_is_shuffled(tmp_path: Path) -> None:
    settings = setup()
    a, _ = step({"build_id": "secret-build-name"})
    work(tmp_path, a.data["batch_id"], writes_answer)
    b, _ = step({"build_id": "secret-build-name"})
    items = items_of(settings, b.data["batch_id"])
    assert set(items) == set(SCORES)
    for value in items.values():
        assert set(value) == {"question_id", "question", "real_answer", "avatar_answer"}
    batch = load_batch(b.data["batch_id"], settings)
    raw = batch.folder.joinpath("items.jsonl").read_text(encoding="utf-8")
    raw += batch.folder.joinpath("batch.json").read_text(encoding="utf-8")
    assert "secret-build-name" not in raw and "map" not in raw.lower().replace("avatar", "")
    assert "As of" not in raw and "Question:" not in raw  # no brief

    other = step({"build_id": "another-build", "new": True})[0]
    work(tmp_path, other.data["batch_id"], writes_answer)
    again = step({"build_id": "another-build"})[0]
    orders = {
        tuple(items_of(settings, b.data["batch_id"])),
        tuple(items_of(settings, again.data["batch_id"])),
    }
    assert all(set(o) == set(SCORES) for o in orders)


def test_no_map_makes_briefs_without_map_lines(tmp_path: Path) -> None:
    settings = setup()
    mapped, _ = step({"build_id": "b1"})
    bare, _ = step({"build_id": "b1", "no_map": True})
    assert bare.data["build_id"] == "b1-nomap" and bare.data["no_map"] is True
    assert bare.data["batch_id"] != mapped.data["batch_id"]
    with_map = items_of(settings, mapped.data["batch_id"])["hid1.q1"]["brief"]
    without = items_of(settings, bare.data["batch_id"])["hid1.q1"]["brief"]
    assert "Small tools win." in with_map
    assert "Small tools win." not in without and "the map has no lines" in without
    assert OLD in without  # the sourced statements stay
    assert (score_folder(settings, "b1-nomap") / "state.json").is_file()
    assert (score_folder(settings, "b1") / "state.json").is_file()


def test_no_statements_makes_briefs_without_his_statements(tmp_path: Path) -> None:
    settings = setup()
    bare, _ = step({"build_id": "b1", "no_statements": True})
    assert bare.data["build_id"] == "b1-nostatements" and bare.data["no_statements"] is True
    item = items_of(settings, bare.data["batch_id"])["hid1.q1"]
    assert OLD not in item["brief"] and item["sourced"]["said"] == []
    assert "Small tools win." in item["brief"]  # the map stays


def test_default_build_id_follows_the_map(tmp_path: Path) -> None:
    settings = setup()
    first, _ = step(dry_run=True)
    same, _ = step(dry_run=True)
    assert first.data["build_id"] == same.data["build_id"]
    (settings.avatars_dir / AVATAR / "map" / "beliefs.md").write_text(
        "# B\n\nx\n", encoding="utf-8"
    )
    changed, _ = step(dry_run=True)
    assert changed.data["build_id"] != first.data["build_id"]
    nomap, _ = step({"no_map": True}, dry_run=True)
    assert nomap.data["build_id"] == changed.data["build_id"] + "-nomap"


def test_dry_run_writes_no_score_file(tmp_path: Path) -> None:
    settings = setup()
    jobs_before = len(list_batches(settings))
    dry, code = step({"build_id": "b1"}, dry_run=True)
    assert code == 0 and dry.data["step"] == "A" and dry.changes == []
    assert not (settings.library_dir / AVATAR / "score" / "runs").exists()
    assert len(list_batches(settings)) == jobs_before

    a, _ = step({"build_id": "b1"})
    work(tmp_path, a.data["batch_id"], writes_answer)
    b, _ = step({"build_id": "b1"})
    work(tmp_path, b.data["batch_id"], judges)
    dry_c, code = step({"build_id": "b1"}, dry_run=True)
    assert code == 0 and dry_c.data["step"] == "C" and dry_c.data["overall"] == 50.0
    folder = score_folder(settings, "b1")
    assert not (folder / "score.json").exists() and not (folder / "report.md").exists()
    assert json.loads((folder / "state.json").read_text("utf-8"))["finished"] is False


@pytest.mark.parametrize("worse", ["no_map", "no_statements"])
def test_a_worse_build_never_writes_the_shared_score(tmp_path: Path, worse: str) -> None:
    settings = setup()
    params = {"build_id": "b1", worse: True}
    a, _ = step(params)
    work(tmp_path, a.data["batch_id"], writes_answer)
    b, _ = step(params)
    work(tmp_path, b.data["batch_id"], judges)
    c, code = step(params)
    assert code == 0 and c.data["step"] == "C"
    assert not (settings.avatars_dir / AVATAR / "score.json").exists()


def test_missing_questions_are_refused() -> None:
    make_avatar()
    result, code = step({"build_id": "b1"})
    assert code != 0 and result.error is not None


def test_judge_marks_a_no_source_guess_on_its_content() -> None:
    from mindavatar.core.score.answer_kinds import SCORE_JUDGE_INSTRUCTIONS as rules

    assert "judge that answer on its content" in rules
    assert "gives no answer at all" in rules
