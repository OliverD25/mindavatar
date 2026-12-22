"""The fidelity score of a book author: hidden passages of his own book, written questions."""

import json
from pathlib import Path
from typing import Any

import pytest

from helpers import AVATAR, make_avatar, run
from index_helpers import FakeEmbedder
from mindavatar.core.holdout import HOLDOUT_FILE, held_out_ids, held_out_unit
from mindavatar.core.index import embedder as embedder_module
from mindavatar.core.model.batches import load_batch
from mindavatar.core.score.book_questions import BookQuestionIn, quotes_passage
from mindavatar.core.score.run import BOOK_METHOD, SHARED_METHOD
from mindavatar.core.settings import Settings
from model_jobs.fakes import ScriptedWorker
from test_score_run import judges, writes_answer
from test_score_run import setup as setup_interviews
from test_score_run import step as score_step
from test_score_run import work as score_work

ROMAN = ["I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X"]


@pytest.fixture(autouse=True)
def fake_model(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(embedder_module, "make_embedder", FakeEmbedder)


def passage(book: int, n: int) -> str:
    words = " ".join(f"b{book}w{n}x{i}" for i in range(45))
    return f"Ada Example wrote about tools and patience. {words}."


def book_text() -> str:
    parts = ["*** START OF THE PROJECT GUTENBERG EBOOK NOTES OF ADA ***", ""]
    for book, name in ((1, "FIRST"), (2, "SECOND")):
        parts += [f"THE {name} BOOK", ""]
        for n in range(1, 11):
            parts += [f"{ROMAN[n - 1]}. {passage(book, n)}", ""]
    parts += ["THE THIRD BOOK", "", "I. Too short to ask about.", ""]
    parts += ["*** END OF THE PROJECT GUTENBERG EBOOK NOTES OF ADA ***"]
    return "\n".join(parts)


def own_book(tmp_path: Path) -> Settings:
    settings = make_avatar()
    file = tmp_path / "notes.txt"
    file.write_text(book_text(), encoding="utf-8")
    params = {
        "avatar_id": AVATAR,
        "file": str(file),
        "page_url": "https://www.gutenberg.org/ebooks/99999",
        "title": "Notes of Ada",
    }
    result, code = run("book own", params)
    assert code == 0, result.error
    return settings


def pick(**extra: object) -> Any:
    result, code = run("holdout pick", {"avatar_id": AVATAR, "unit": "passage", **extra})
    assert code == 0, result.error
    return result


def test_passage_hold_out_spreads_over_the_books_and_skips_short_ones(tmp_path: Path) -> None:
    settings = own_book(tmp_path)
    result = pick()
    assert result.data["candidates"] == 20 and result.data["picked"] == 2
    assert result.data["grouped_by"] == "book"
    assert result.data["per_year"] == {
        "1": {"candidates": 10, "picked": 1},
        "2": {"candidates": 10, "picked": 1},
    }
    saved = json.loads((settings.avatars_dir / AVATAR / HOLDOUT_FILE).read_text("utf-8"))
    assert saved["unit"] == "passage"
    assert held_out_unit(AVATAR, settings) == "passage"
    assert all("b3s" not in sid for sid in saved["source_ids"])
    again = run(
        "holdout pick", {"avatar_id": AVATAR, "unit": "passage", "replace": True}, dry_run=True
    )[0]
    assert again.data["source_ids"] == saved["source_ids"]


def test_talk_hold_out_refuses_a_book_and_passage_hold_out_needs_one(tmp_path: Path) -> None:
    own_book(tmp_path)
    talks, code = run("holdout pick", {"avatar_id": AVATAR})
    assert code != 0 and talks.error is not None and "no talk" in talks.error.message
    make_avatar("bo-sample")
    none, code = run("holdout pick", {"avatar_id": "bo-sample", "unit": "passage"})
    assert code != 0 and none.error is not None and "passage" in none.error.message


def test_statements_skip_hidden_passages(tmp_path: Path) -> None:
    settings = own_book(tmp_path)
    pick()
    hidden = held_out_ids(AVATAR, settings)
    result, code = run("statements build", {"avatar_id": AVATAR})
    assert code == 0, result.error
    path = settings.library_dir / AVATAR / "statements.jsonl"
    used = {json.loads(x)["source_id"] for x in path.read_text("utf-8").splitlines() if x}
    assert len(used) == 19 and not used & hidden


def asks(_id: str, inp: dict[str, Any]) -> dict[str, Any]:
    value = BookQuestionIn.model_validate(inp)
    if value.section == 1 and value.book == 1:
        return {"question": "What did you write about tools and patience?", "kind": "opinion"}
    copied = " ".join(value.passage.split()[7:13])
    return {"question": f"Why {copied}?", "kind": "fact"}


def test_questions_are_written_per_hidden_passage_with_the_passage_as_answer(
    tmp_path: Path,
) -> None:
    settings = own_book(tmp_path)
    pick(share=0.5, seed=3)
    hidden = held_out_ids(AVATAR, settings)
    a, code = run("score questions", {"avatar_id": AVATAR})
    assert code == 0, a.error
    assert a.data["batch_items"] == len(hidden) == 10
    assert load_batch(a.data["batch_id"], settings).kind == "book-question"
    folder = tmp_path / "work"
    folder.mkdir()
    ScriptedWorker(folder, asks).work_all(a.data["batch_id"])
    b, code = run("score questions", {"avatar_id": AVATAR})
    assert code == 0, b.error
    path = settings.library_dir / AVATAR / "score" / "questions.jsonl"
    rows = [json.loads(x) for x in path.read_text("utf-8").splitlines() if x]
    expected = 1 if any(sid.endswith("-b1s1") for sid in hidden) else 0
    assert b.data["kept"] == len(rows) == expected
    assert b.data["dropped_quotes_passage"] == 10 - expected
    for row in rows:
        assert row["mode"] == "book" and row["id"] == f"{row['source_id']}.q1"
        assert row["answer_text"].startswith("Ada Example wrote about tools")
        assert row["date"].endswith("-01-01")


def test_a_question_that_copies_six_words_is_a_quote() -> None:
    text = "Do not curse the broken tools, mend them before the evening comes."
    assert quotes_passage("Why mend them before the evening comes?", text)
    assert not quotes_passage("What do you do when your tools break?", text)


def test_book_questions_carry_their_own_method_and_an_old_year_works(tmp_path: Path) -> None:
    settings = setup_interviews()
    path = settings.library_dir / AVATAR / "score" / "questions.jsonl"
    rows = [
        json.loads(x) | {"mode": "book", "date": "0175-01-01"}
        for x in path.read_text("utf-8").splitlines()
        if x
    ]
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    a, _ = score_step({"build_id": "b1"})
    score_work(tmp_path, a.data["batch_id"], writes_answer)
    b, _ = score_step({"build_id": "b1"})
    score_work(tmp_path, b.data["batch_id"], judges)
    c, code = score_step({"build_id": "b1"})
    assert code == 0 and c.data["step"] == "C"
    shared = json.loads((settings.avatars_dir / AVATAR / "score.json").read_text("utf-8"))
    assert shared["method"] == BOOK_METHOD != SHARED_METHOD
    assert shared["method"].startswith("book-passages-v1")
