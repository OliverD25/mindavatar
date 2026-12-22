import hashlib
import json
import random
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from mindavatar.core.ask import ask
from mindavatar.core.audit import format_time, now_utc
from mindavatar.core.commands import CommandRefused
from mindavatar.core.index.embedder import Embedder
from mindavatar.core.label import LABEL
from mindavatar.core.mindfile.models import Score
from mindavatar.core.model.batches import (
    JobItem,
    batch_status,
    create_batch,
    load_batch,
    read_items,
    read_results,
)
from mindavatar.core.score import answer_kinds as answer_kinds  # noqa: F401  (registers the kinds)
from mindavatar.core.score.answer_kinds import (
    SCORE_ANSWER_KIND,
    SCORE_JUDGE_KIND,
    ScoreAnswerIn,
    ScoreAnswerOut,
    ScoreJudgeIn,
    ScoreJudgeOut,
    sourced_from,
)
from mindavatar.core.score.book_questions import BOOK_MODE
from mindavatar.core.score.numbers import report_text, summarize
from mindavatar.core.score.questions import QUESTIONS_FILE, score_dir
from mindavatar.core.settings import Settings
from mindavatar.core.sources import require_avatar
from mindavatar.core.speakers import write_text

RUNS_FOLDER = "runs"
STATE_FILE = "state.json"
NO_MAP_SUFFIX = "-nomap"
NO_STATEMENTS_SUFFIX = "-nostatements"
SHARED_METHOD = (
    "questions from hidden talks; a judge compared each answer with the real one "
    "on position, reasoning and facts"
)
# Written questions about hidden passages of the person's own book; not comparable with
# scores from interview questions.
BOOK_METHOD = (
    "book-passages-v1: written questions about hidden passages of the person's own book; "
    "a judge compared each answer with the passage on position, reasoning and facts"
)
_BUILD_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


class ScoreState(BaseModel):
    build_id: str
    started: str
    no_map: bool
    no_statements: bool = False
    seed: int
    answer_batch_id: str | None = None
    judge_batch_id: str | None = None
    finished: bool = False


@dataclass
class ScoreOutcome:
    step: str
    next_step: str
    data: dict[str, Any]
    files_written: list[Path]


def map_hash(avatar_id: str, settings: Settings) -> str:
    folder = settings.avatars_dir / avatar_id / "map"
    digest = hashlib.sha256()
    if folder.is_dir():
        for path in sorted(p for p in folder.rglob("*") if p.is_file()):
            digest.update(path.relative_to(folder).as_posix().encode())
            digest.update(path.read_bytes())
    return digest.hexdigest()[:8]


def make_build_id(
    avatar_id: str,
    settings: Settings,
    given: str | None,
    no_map: bool,
    no_statements: bool = False,
) -> str:
    base = given or f"{map_hash(avatar_id, settings)}-{now_utc():%Y%m%d}"
    if not _BUILD_ID.match(base):
        raise CommandRefused(
            f"bad build id {base!r}", hint="use letters, digits, dot, dash and underscore"
        )
    if no_map and not base.endswith(NO_MAP_SUFFIX):
        base += NO_MAP_SUFFIX
    if no_statements and not base.endswith(NO_STATEMENTS_SUFFIX):
        base += NO_STATEMENTS_SUFFIX
    return base


def clean_answer(text: str) -> str:
    """The label is not part of the scored text."""
    return text.replace(LABEL, "").strip() or "(no answer)"


def read_questions(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        raise CommandRefused("there are no hidden questions yet", hint="run score questions first")
    text = path.read_text(encoding="utf-8")
    rows = [json.loads(x) for x in text.split("\n") if x.strip()]
    if not rows:
        raise CommandRefused("the questions file is empty", hint="run score questions again")
    return rows


class ScoreRunner:
    def __init__(
        self,
        avatar_id: str,
        settings: Settings,
        embedder: Embedder,
        *,
        batch_id: str | None,
        build_id: str | None,
        no_map: bool,
        new: bool,
        no_statements: bool = False,
        dry: bool,
    ) -> None:
        require_avatar(avatar_id, settings)
        self.avatar_id = avatar_id
        self.settings = settings
        self.embedder = embedder
        self.batch_id = batch_id
        self.new = new
        self.dry = dry
        self.root = score_dir(avatar_id, settings)
        self.build_id = make_build_id(avatar_id, settings, build_id, no_map, no_statements)
        self.folder = self.root / RUNS_FOLDER / self.build_id
        self.no_map = no_map
        self.no_statements = no_statements
        self.state = self._load()
        self.written: list[Path] = []

    def _fresh(self) -> ScoreState:
        seed = int(hashlib.sha256(self.build_id.encode()).hexdigest()[:8], 16)
        return ScoreState(
            build_id=self.build_id,
            started=format_time(now_utc()),
            no_map=self.no_map,
            no_statements=self.no_statements,
            seed=seed,
        )

    def _load(self) -> ScoreState:
        path = self.folder / STATE_FILE
        if path.is_file():
            return ScoreState.model_validate_json(path.read_text(encoding="utf-8"))
        return self._fresh()

    def _put(self, path: Path, text: str) -> None:
        if self.dry:
            return
        write_text(path, text)
        self.written.append(path)

    def _save(self) -> None:
        self._put(self.folder / STATE_FILE, self.state.model_dump_json() + "\n")

    def run(self) -> ScoreOutcome:
        if self.state.finished and not self.new:
            score = json.loads((self.folder / "score.json").read_text(encoding="utf-8"))
            if not self._shared_path().exists():
                self._share(score)
            return self._outcome(
                "done",
                "This build is scored. Run avatar score with new to score it again.",
                score | {"finished": True},
            )
        if self.state.finished:
            self.state = self._fresh()
        waiting = self.state.judge_batch_id or self.state.answer_batch_id
        if self.batch_id is not None and self.batch_id != waiting:
            raise CommandRefused(
                f"batch {self.batch_id} is not the batch this step waits for"
                f" ({waiting or 'none yet'})",
                hint="run avatar score without batch_id to see what is next",
            )
        if waiting is None:
            step, (data, nxt) = "A", self._step_a()
        else:
            status = batch_status(load_batch(waiting, self.settings))
            if status.pending or status.errors:
                step, (data, nxt) = "wait", self._wait(waiting, status.pending, status.errors)
            elif self.state.judge_batch_id is None:
                step, (data, nxt) = "B", self._step_b()
            else:
                step, (data, nxt) = "C", self._step_c()
        if self.dry:
            nxt = f"This was a dry run: step {step} would run. Nothing was written."
        return self._outcome(step, nxt, data)

    def _share(self, score: dict[str, Any]) -> None:
        # A deliberately worse build never becomes the avatar's shown score.
        if not score["questions"] or self.no_map or self.no_statements:
            return
        shared = Score(
            format_version=0,
            date=score["date"],
            questions=score["questions"],
            score=round(score["overall"] / 100, 4),
            method=BOOK_METHOD if self._book_mode() else SHARED_METHOD,
            build=self.build_id,
        )
        self._put(self._shared_path(), shared.model_dump_json(indent=2) + "\n")

    def _book_mode(self) -> bool:
        return any(row.get("mode") == BOOK_MODE for row in self._questions())

    def _shared_path(self) -> Path:
        return self.settings.avatars_dir / self.avatar_id / "score.json"

    def _outcome(self, step: str, nxt: str, data: dict[str, Any]) -> ScoreOutcome:
        data = data | {
            "step": step,
            "next_step": nxt,
            "build_id": self.build_id,
            "score_folder": str(self.folder),
        }
        return ScoreOutcome(step, nxt, data, sorted(set(self.written)))

    def _wait(self, batch_id: str, pending: int, errors: int) -> tuple[dict[str, Any], str]:
        text = f"A worker must finish batch {batch_id} ({pending} items left"
        if errors:
            text += f", {errors} with an error that needs a new answer"
        return {"batch_id": batch_id, "pending": pending, "errors": errors}, (
            text + "); then run avatar score again."
        )

    def _questions(self) -> list[dict[str, Any]]:
        return read_questions(self.root / QUESTIONS_FILE)

    def _step_a(self) -> tuple[dict[str, Any], str]:
        items: list[JobItem] = []
        for row in self._questions():
            # Never a word said after the talk. A book is dated as one year, so the cut
            # would hide nothing, and a year before 1000 is not a search year.
            as_of = None if row.get("mode") == BOOK_MODE else int(row["date"][:4])
            found = ask(
                self.avatar_id,
                row["question"],
                self.settings,
                self.embedder,
                as_of=as_of,
                use_map=not self.no_map,
                use_statements=not self.no_statements,
            )
            value = ScoreAnswerIn(
                question_id=row["id"],
                question=row["question"],
                date=row["date"],
                brief=found["brief"],
                sourced=sourced_from(found),
            )
            items.append(JobItem(item_id=row["id"], input=value.model_dump(mode="json")))
        batch = create_batch(
            SCORE_ANSWER_KIND,
            items,
            self.avatar_id,
            f"answers of build {self.build_id} for {self.avatar_id}",
            self.settings,
            self.dry,
        )
        self.state.answer_batch_id = batch.batch_id
        self._save()
        data = {
            "batch_id": batch.batch_id,
            "batch_items": len(items),
            "no_map": self.no_map,
            "no_statements": self.no_statements,
        }
        return data, f"A worker must work batch {batch.batch_id}; then run avatar score again."

    def _step_b(self) -> tuple[dict[str, Any], str]:
        batch = load_batch(self.state.answer_batch_id or "", self.settings)
        results = read_results(batch)
        by_id = {r["id"]: r for r in self._questions()}
        answers: dict[str, str] = {}
        for item in read_items(batch):
            out = results.get(item.item_id)
            if isinstance(out, ScoreAnswerOut) and item.item_id in by_id:
                answers[item.item_id] = clean_answer(out.answer)
        self._put(
            self.folder / "answers.jsonl",
            "".join(
                json.dumps({"id": i, "answer": a}, ensure_ascii=False) + "\n"
                for i, a in answers.items()
            ),
        )
        # The judge never gets the build id, the map or the brief: only the three texts below.
        # The order is shuffled so that no pattern of the build shows in it.
        ids = list(answers)
        random.Random(self.state.seed).shuffle(ids)
        items = [
            JobItem(
                item_id=i,
                input=ScoreJudgeIn(
                    question_id=i,
                    question=by_id[i]["question"],
                    real_answer=by_id[i]["answer_text"],
                    avatar_answer=answers[i],
                ).model_dump(mode="json"),
            )
            for i in ids
        ]
        judge = create_batch(
            SCORE_JUDGE_KIND,
            items,
            self.avatar_id,
            f"judge of {len(items)} answers for {self.avatar_id}",
            self.settings,
            self.dry,
        )
        self.state.judge_batch_id = judge.batch_id
        self._save()
        data = {"batch_id": judge.batch_id, "batch_items": len(items), "answers": len(answers)}
        return data, f"A worker must work batch {judge.batch_id}; then run avatar score again."

    def _step_c(self) -> tuple[dict[str, Any], str]:
        batch = load_batch(self.state.judge_batch_id or "", self.settings)
        results = read_results(batch)
        by_id = {r["id"]: r for r in self._questions()}
        rows: list[dict[str, Any]] = []
        notes: list[dict[str, Any]] = []
        for question_id in sorted(by_id):
            out = results.get(question_id)
            if not isinstance(out, ScoreJudgeOut):
                continue
            rows.append(
                {
                    "id": question_id,
                    "kind": by_id[question_id]["kind"],
                    "position": out.position,
                    "reasoning": out.reasoning,
                    "facts": out.facts,
                }
            )
            notes.append({"id": question_id, "note": out.note})
        score: dict[str, Any] = {
            "build_id": self.build_id,
            "date": now_utc().date().isoformat(),
            "no_map": self.no_map,
            "no_statements": self.no_statements,
        } | summarize(rows)
        stored = score | {"per_question": rows}
        self._put(self.folder / "judgements.jsonl", _jsonl(notes))
        self._put(
            self.folder / "score.json", json.dumps(stored, ensure_ascii=False, indent=2) + "\n"
        )
        self._put(self.folder / "report.md", report_text(score, rows))
        self._share(score)
        self.state.finished = True
        self._save()
        return (
            score,
            f"Build {self.build_id} scored {score['overall']} of 100 on {len(rows)} questions.",
        )


def _jsonl(rows: list[dict[str, Any]]) -> str:
    return "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)
