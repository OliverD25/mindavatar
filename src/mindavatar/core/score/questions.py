import json
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from mindavatar.core.audit import format_time, now_utc
from mindavatar.core.commands import CommandRefused
from mindavatar.core.holdout import held_out_ids, held_out_unit
from mindavatar.core.mindfile import TranscriptPiece
from mindavatar.core.model.batches import (
    Batch,
    batch_status,
    create_batch,
    load_batch,
    read_items,
    read_results,
)
from mindavatar.core.score import kinds as kinds  # noqa: F401  (registers the job kind)
from mindavatar.core.score.book_questions import BOOK_QUESTION_KIND, book_items, book_rows
from mindavatar.core.score.kinds import QA_PAIRS_KIND, Pair, QaPairsOut
from mindavatar.core.score.windows import window_items
from mindavatar.core.settings import Settings
from mindavatar.core.sources import read_library_sources, require_avatar
from mindavatar.core.speakers import (
    TRANSCRIPT_FILE,
    read_pieces,
    source_folder,
    word_count,
    write_text,
)
from mindavatar.readers.youtube.plan import avatar_name

MIN_ANSWER_WORDS = 40
MIN_QUESTIONS = 100
SAME_MOMENT_S = 2.0  # two pairs this close in time are one question seen in two windows
TIME_SLACK_S = 0.5
STATE_FILE = "questions-state.json"
QUESTIONS_FILE = "questions.jsonl"


class QuestionsState(BaseModel):
    started: str
    batch_id: str | None = None
    finished: bool = False
    kept: int = 0


@dataclass
class QuestionsOutcome:
    step: str
    next_step: str
    data: dict[str, Any]
    files_written: list[Path]


def score_dir(avatar_id: str, settings: Settings) -> Path:
    return settings.library_dir / avatar_id / "score"


def answer_text(pieces: Sequence[TranscriptPiece], start_s: float, end_s: float) -> tuple[str, int]:
    """The person's own pieces that start inside the answer times. Never from the model."""
    chosen = [
        p.text.strip()
        for p in pieces
        if p.speaker == "person" and start_s - TIME_SLACK_S <= p.start_s < end_s + TIME_SLACK_S
    ]
    text = " ".join(chosen)
    return text, word_count(text)


def _valid_times(pair: Pair) -> bool:
    return bool(pair.q_start_s <= pair.answer_start_s < pair.answer_end_s)


def _same_question(a: dict[str, Any], b: dict[str, Any]) -> bool:
    return bool(
        abs(a["answer_start_s"] - b["answer_start_s"]) <= SAME_MOMENT_S
        or abs(a["q_start_s"] - b["q_start_s"]) <= SAME_MOMENT_S
    )


def merge_duplicates(rows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    """Overlapping windows can find the same pair twice; keep the one with the longer answer."""
    kept: list[dict[str, Any]] = []
    for row in sorted(rows, key=lambda r: (r["source_id"], r["answer_start_s"])):
        last = kept[-1] if kept else None
        if last is not None and last["source_id"] == row["source_id"] and _same_question(last, row):
            if word_count(row["answer_text"]) > word_count(last["answer_text"]):
                kept[-1] = row
            continue
        kept.append(row)
    return kept, len(rows) - len(kept)


class QuestionsBuilder:
    def __init__(
        self,
        avatar_id: str,
        settings: Settings,
        *,
        batch_id: str | None,
        new: bool,
        dry: bool,
    ) -> None:
        require_avatar(avatar_id, settings)
        self.avatar_id = avatar_id
        self.settings = settings
        self.batch_id = batch_id
        self.new = new
        self.dry = dry
        self.root = score_dir(avatar_id, settings)
        self.state = self._load()
        self.written: list[Path] = []

    def _load(self) -> QuestionsState:
        path = self.root / STATE_FILE
        if path.is_file():
            return QuestionsState.model_validate_json(path.read_text(encoding="utf-8"))
        return QuestionsState(started=format_time(now_utc()))

    def _put(self, path: Path, text: str) -> None:
        if self.dry:
            return
        write_text(path, text)
        self.written.append(path)

    def _save(self) -> None:
        self._put(self.root / STATE_FILE, self.state.model_dump_json() + "\n")

    def run(self) -> QuestionsOutcome:
        if self.state.finished and not self.new:
            return self._outcome(
                "done",
                "The questions are written. Run score questions with new to make them again.",
                {"finished": True, "kept": self.state.kept},
            )
        if self.state.finished:
            self.state = QuestionsState(started=format_time(now_utc()))
        waiting = self.state.batch_id
        if self.batch_id is not None and self.batch_id != waiting:
            raise CommandRefused(
                f"batch {self.batch_id} is not the batch this step waits for"
                f" ({waiting or 'none yet'})",
                hint="run score questions without batch_id to see what is next",
            )
        if waiting is None:
            step, (data, nxt) = "A", self._step_a()
        else:
            status = batch_status(load_batch(waiting, self.settings))
            if status.pending or status.errors:
                step, (data, nxt) = "wait", self._wait(waiting, status.pending, status.errors)
            else:
                step, (data, nxt) = "B", self._step_b()
        if self.dry:
            nxt = f"This was a dry run: step {step} would run. Nothing was written."
        return self._outcome(step, nxt, data)

    def _outcome(self, step: str, nxt: str, data: dict[str, Any]) -> QuestionsOutcome:
        data = data | {"step": step, "next_step": nxt, "score_folder": str(self.root)}
        return QuestionsOutcome(step, nxt, data, sorted(set(self.written)))

    def _wait(self, batch_id: str, pending: int, errors: int) -> tuple[dict[str, Any], str]:
        text = f"A worker must finish batch {batch_id} ({pending} items left"
        if errors:
            text += f", {errors} with an error that needs a new answer"
        return {"batch_id": batch_id, "pending": pending, "errors": errors}, (
            text + "); then run score questions again."
        )

    def _step_a(self) -> tuple[dict[str, Any], str]:
        held = sorted(held_out_ids(self.avatar_id, self.settings))
        if not held:
            raise CommandRefused(
                "there are no hidden talks for this avatar",
                hint="run holdout pick first",
            )
        person = avatar_name(self.settings, self.avatar_id)
        if held_out_unit(self.avatar_id, self.settings) == "passage":
            return self._book_step_a(person, held)
        metas = read_library_sources(self.avatar_id, self.settings)
        items = []
        missing: list[str] = []
        for sid in held:
            path = source_folder(self.settings, self.avatar_id, sid) / TRANSCRIPT_FILE
            if sid not in metas or not path.is_file():
                missing.append(sid)
                continue
            meta = metas[sid]
            items += window_items(person, sid, meta.title, meta.date.isoformat(), read_pieces(path))
        if not items:
            raise CommandRefused(
                "no hidden talk has a transcript",
                hint="fetch and transcribe the hidden talks first",
            )
        batch = create_batch(
            QA_PAIRS_KIND,
            items,
            self.avatar_id,
            f"questions from hidden talks for {self.avatar_id}",
            self.settings,
            self.dry,
        )
        self.state.batch_id = batch.batch_id
        self._save()
        data = {
            "batch_id": batch.batch_id,
            "batch_items": len(items),
            "talks": len(held) - len(missing),
            "talks_without_transcript": missing,
        }
        return data, f"A worker must work batch {batch.batch_id}; then run score questions again."

    def _book_step_a(self, person: str, held: list[str]) -> tuple[dict[str, Any], str]:
        items, missing = book_items(person, self.avatar_id, held, self.settings)
        if not items:
            raise CommandRefused(
                "no hidden passage has its section text",
                hint="run book own for the person's own book first",
            )
        batch = create_batch(
            BOOK_QUESTION_KIND,
            items,
            self.avatar_id,
            f"questions about hidden book passages for {self.avatar_id}",
            self.settings,
            self.dry,
        )
        self.state.batch_id = batch.batch_id
        self._save()
        data = {
            "batch_id": batch.batch_id,
            "batch_items": len(items),
            "passages": len(items),
            "passages_without_text": missing,
        }
        return data, f"A worker must work batch {batch.batch_id}; then run score questions again."

    def _book_step_b(self, batch: Batch) -> tuple[dict[str, Any], str]:
        held = held_out_ids(self.avatar_id, self.settings)
        rows, counts = book_rows(batch, self.avatar_id, held, self.settings)
        self._put(self.root / QUESTIONS_FILE, _jsonl(rows))
        self.state.finished = True
        self.state.kept = len(rows)
        self._save()
        data = {
            "kept": len(rows),
            "mode": "book",
            "questions_read": counts["answered"],
            "dropped_not_hidden": counts["not_hidden"],
            "dropped_quotes_passage": counts["quotes_passage"],
        }
        return data, (
            f"{len(rows)} questions about hidden passages are written to the local library."
        )

    def _step_b(self) -> tuple[dict[str, Any], str]:
        batch = load_batch(self.state.batch_id or "", self.settings)
        if batch.kind == BOOK_QUESTION_KIND:
            return self._book_step_b(batch)
        results = read_results(batch)
        metas = read_library_sources(self.avatar_id, self.settings)
        held = held_out_ids(self.avatar_id, self.settings)
        pieces: dict[str, list[TranscriptPiece]] = {}
        rows: list[dict[str, Any]] = []
        counts = {"pairs": 0, "bad_times": 0, "short_answer": 0, "not_hidden": 0}
        for item in read_items(batch):
            out = results.get(item.item_id)
            sid = item.input["source_id"]
            if not isinstance(out, QaPairsOut):
                continue
            if sid not in held or sid not in metas:
                counts["not_hidden"] += len(out.pairs)
                continue
            if sid not in pieces:
                folder = source_folder(self.settings, self.avatar_id, sid)
                pieces[sid] = read_pieces(folder / TRANSCRIPT_FILE)
            for pair in out.pairs:
                counts["pairs"] += 1
                if not _valid_times(pair):
                    counts["bad_times"] += 1
                    continue
                text, words = answer_text(pieces[sid], pair.answer_start_s, pair.answer_end_s)
                if words < MIN_ANSWER_WORDS:
                    counts["short_answer"] += 1
                    continue
                rows.append(
                    {
                        "source_id": sid,
                        "date": metas[sid].date.isoformat(),
                        "question": pair.question.strip(),
                        "q_start_s": pair.q_start_s,
                        "answer_start_s": pair.answer_start_s,
                        "answer_end_s": pair.answer_end_s,
                        "answer_text": text,
                        "kind": pair.kind,
                    }
                )
        rows, duplicates = merge_duplicates(rows)
        numbers: dict[str, int] = defaultdict(int)
        lines = []
        for row in rows:
            numbers[row["source_id"]] += 1
            ordered = {"id": f"{row['source_id']}.q{numbers[row['source_id']]}"} | row
            lines.append(json.dumps(ordered, ensure_ascii=False))
        self._put(self.root / QUESTIONS_FILE, "".join(line + "\n" for line in lines))
        self.state.finished = True
        self.state.kept = len(rows)
        self._save()
        data = {
            "kept": len(rows),
            "pairs_read": counts["pairs"],
            "dropped_bad_times": counts["bad_times"],
            "dropped_short_answer": counts["short_answer"],
            "dropped_not_hidden": counts["not_hidden"],
            "duplicates_removed": duplicates,
            "talks_with_questions": len(numbers),
            "enough": len(rows) >= MIN_QUESTIONS,
            "minimum": MIN_QUESTIONS,
        }
        nxt = (
            "The questions are written to the local library."
            if len(rows) >= MIN_QUESTIONS
            else f"Only {len(rows)} questions; the stage needs {MIN_QUESTIONS}. "
            "Run score questions with new, or hide more talks."
        )
        return data, nxt


def _jsonl(rows: list[dict[str, Any]]) -> str:
    return "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)
