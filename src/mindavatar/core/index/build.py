import os
import sqlite3
from collections.abc import Sequence
from pathlib import Path

import numpy as np
from pydantic import BaseModel

from mindavatar.core.audit import format_time, now_utc
from mindavatar.core.index.embedder import BATCH_SIZE, Embedder
from mindavatar.core.index.inputs import (
    PassageRow,
    StatementRow,
    held_out_source_ids,
    index_path,
    read_avatar_sources,
    read_passages,
    read_statements,
)
from mindavatar.core.index.weights import effective_kind
from mindavatar.core.settings import Settings
from mindavatar.core.sources import require_avatar

SCHEMA = """
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE statements (
    id TEXT NOT NULL, source_id TEXT NOT NULL, title TEXT NOT NULL, url TEXT NOT NULL,
    date TEXT NOT NULL, start_s REAL, talk_kind TEXT NOT NULL, text TEXT NOT NULL,
    vec BLOB NOT NULL
);
CREATE VIRTUAL TABLE statements_fts USING fts5(text, tokenize='unicode61 remove_diacritics 2');
CREATE TABLE passages (
    id TEXT NOT NULL, book_id TEXT NOT NULL, book_title TEXT NOT NULL, author TEXT NOT NULL,
    chapter TEXT NOT NULL, position INTEGER NOT NULL, date TEXT NOT NULL, text TEXT NOT NULL,
    vec BLOB NOT NULL
);
CREATE VIRTUAL TABLE passages_fts USING fts5(text, tokenize='unicode61 remove_diacritics 2');
"""


class BuildPlan(BaseModel):
    statements_total: int
    statements_indexed: int
    held_out_skipped: int
    without_source: int
    passages: int
    path: str


class Plan:
    def __init__(self, statements: list[StatementRow], passages: list[PassageRow], path: Path):
        self.statements = statements
        self.passages = passages
        self.path = path
        self.total = 0
        self.held_out = 0
        self.without_source = 0

    def summary(self) -> BuildPlan:
        return BuildPlan(
            statements_total=self.total,
            statements_indexed=len(self.statements),
            held_out_skipped=self.held_out,
            without_source=self.without_source,
            passages=len(self.passages),
            path=str(self.path),
        )


def plan_build(avatar_id: str, settings: Settings) -> tuple[Plan, dict[str, tuple[str, str, str]]]:
    """What would go into the index. Also returns title, url and talk kind per source."""
    require_avatar(avatar_id, settings)
    sources = read_avatar_sources(settings, avatar_id)
    held_out = held_out_source_ids(settings, avatar_id)
    everything = read_statements(settings, avatar_id)
    kept = [s for s in everything if s.source_id not in held_out]
    plan = Plan(kept, read_passages(settings, avatar_id), index_path(settings, avatar_id))
    plan.total = len(everything)
    plan.held_out = len(everything) - len(kept)
    info: dict[str, tuple[str, str, str]] = {}
    for sid in {s.source_id for s in kept}:
        source = sources.get(sid)
        if source is None:
            plan.without_source += 1
            continue
        info[sid] = (source.title, source.url, effective_kind(source.title, source.talk_kind))
    return plan, info


def _encode(embedder: Embedder, texts: Sequence[str]) -> np.ndarray:
    parts = [embedder.encode(texts[i : i + BATCH_SIZE]) for i in range(0, len(texts), BATCH_SIZE)]
    if not parts:
        return np.zeros((0, embedder.dim), dtype=np.float32)
    return np.vstack(parts)


def _blob(vector: np.ndarray) -> bytes:
    return vector.astype(np.float16).tobytes()


def _write(plan: Plan, info: dict[str, tuple[str, str, str]], embedder: Embedder, to: Path) -> None:
    db = sqlite3.connect(to)
    try:
        db.executescript(SCHEMA)
        svec = _encode(embedder, [s.text for s in plan.statements])
        for i, s in enumerate(plan.statements):
            title, url, kind = info.get(s.source_id, (s.source_id, "", s.talk_kind or "other"))
            cursor = db.execute(
                "INSERT INTO statements VALUES (?,?,?,?,?,?,?,?,?)",
                (s.id, s.source_id, title, url, s.date, s.start_s, kind, s.text, _blob(svec[i])),
            )
            db.execute(
                "INSERT INTO statements_fts(rowid, text) VALUES (?, ?)", (cursor.lastrowid, s.text)
            )
        pvec = _encode(embedder, [p.text for p in plan.passages])
        for i, p in enumerate(plan.passages):
            cursor = db.execute(
                "INSERT INTO passages VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    p.id,
                    p.book_id,
                    p.book_title,
                    p.author,
                    p.chapter,
                    p.position,
                    p.date,
                    p.text,
                    _blob(pvec[i]),
                ),  # fmt: skip
            )
            db.execute(
                "INSERT INTO passages_fts(rowid, text) VALUES (?, ?)", (cursor.lastrowid, p.text)
            )
        meta = {
            "embedder": embedder.name,
            "dim": str(embedder.dim),
            "built_at": format_time(now_utc()),
            "statements": str(len(plan.statements)),
            "passages": str(len(plan.passages)),
        }
        db.executemany("INSERT INTO meta VALUES (?, ?)", meta.items())
        db.commit()
    finally:
        db.close()


def build_index(plan: Plan, info: dict[str, tuple[str, str, str]], embedder: Embedder) -> Path:
    """Write the index to a temporary file, then replace the old one in one step."""
    target = plan.path
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_name(f"{target.name}.tmp-{os.getpid()}")
    temp.unlink(missing_ok=True)
    try:
        _write(plan, info, embedder, temp)
        os.replace(temp, target)
    finally:
        temp.unlink(missing_ok=True)
    return target
