import re
import sqlite3
from pathlib import Path
from typing import Literal

import numpy as np
from pydantic import BaseModel

from mindavatar.core.answer import SourceRef
from mindavatar.core.commands import CommandRefused
from mindavatar.core.index.embedder import Embedder
from mindavatar.core.index.inputs import held_out_source_ids, index_path
from mindavatar.core.index.weights import weight_for
from mindavatar.core.settings import Settings
from mindavatar.core.sources import require_avatar

# How many hits each of the two rankings (words, meaning) hands to the fusion.
POOL = 100
# Reciprocal rank fusion constant; 60 is the value from the original paper.
RRF_K = 60


class Scores(BaseModel):
    rrf: float
    bm25: float | None
    cosine: float
    weight: float
    final: float


class Hit(BaseModel):
    kind: Literal["statement", "book-fact"]
    id: str
    text: str
    date: str
    scores: Scores
    # statements
    source_id: str | None = None
    title: str | None = None
    talk_kind: str | None = None
    start_s: float | None = None
    link: str | None = None
    # book facts
    book_id: str | None = None
    author: str | None = None
    chapter: str | None = None
    position: int | None = None


class SearchResult(BaseModel):
    statements: list[Hit]
    book_facts: list[Hit]


def _fts_query(text: str) -> str | None:
    words = re.findall(r"\w+", text.lower())
    return " OR ".join(f'"{w}"' for w in dict.fromkeys(words)) or None


def _open(path: Path) -> sqlite3.Connection:
    if not path.is_file():
        raise CommandRefused(f"no index at {path}", hint="run 'mindavatar index build' first")
    return sqlite3.connect(path)


def _rank(
    db: sqlite3.Connection,
    table: str,
    query: str,
    qvec: np.ndarray,
    as_of: str | None,
    banned: set[str],
    weights: dict[int, float],
) -> list[tuple[int, Scores]]:
    """Fuse the word ranking and the meaning ranking of one table."""
    has_source = table == "statements"
    rows = db.execute(
        f"SELECT rowid, date, {'source_id' if has_source else '1'}, vec FROM {table}"
    ).fetchall()
    ok = [r for r in rows if (as_of is None or r[1] <= as_of) and r[2] not in banned]
    if not ok:
        return []
    allowed = {r[0] for r in ok}
    matrix = np.stack([np.frombuffer(r[3], dtype=np.float16) for r in ok]).astype(np.float32)
    cosine = matrix @ qvec
    by_row = {r[0]: float(c) for r, c in zip(ok, cosine, strict=True)}
    dense = sorted(by_row, key=lambda row: (-by_row[row], row))[:POOL]

    bm25: dict[int, float] = {}
    match = _fts_query(query)
    if match is not None:
        found = db.execute(
            f"SELECT rowid, bm25({table}_fts) FROM {table}_fts WHERE {table}_fts MATCH ? "
            f"ORDER BY bm25({table}_fts), rowid",
            (match,),
        ).fetchall()
        # A lower bm25 is a better match. Filtering here, after the match, keeps the
        # query simple; the table is a few tens of thousands of rows.
        bm25 = {row: float(score) for row, score in found if row in allowed}
    words = list(bm25)[:POOL]

    fused: dict[int, float] = {}
    for ranking in (words, dense):
        for position, row in enumerate(ranking, start=1):
            fused[row] = fused.get(row, 0.0) + 1.0 / (RRF_K + position)
    out: list[tuple[int, Scores]] = []
    for row, rrf in fused.items():
        weight = weights.get(row, 1.0)
        out.append(
            (
                row,
                Scores(
                    rrf=rrf,
                    bm25=bm25.get(row),
                    cosine=by_row[row],
                    weight=weight,
                    final=rrf * weight,
                ),
            )
        )
    out.sort(key=lambda item: (-item[1].final, item[0]))
    return out


def search(
    avatar_id: str,
    query: str,
    settings: Settings,
    embedder: Embedder,
    *,
    as_of: int | None = None,
    limit: int = 10,
    books: bool = False,
) -> SearchResult:
    """Ranked statements of the person, and, only with books=True, ranked book facts.

    Book facts are returned in their own list and are never mixed into the statements.
    """
    require_avatar(avatar_id, settings)
    if limit < 1:
        raise CommandRefused("limit must be 1 or more")
    if as_of is not None and not 1000 <= as_of <= 9999:
        raise CommandRefused(f"as-of '{as_of}' is not a year", hint="write four digits, 2016")
    cutoff = f"{as_of}-12-31" if as_of is not None else None
    db = _open(index_path(settings, avatar_id))
    try:
        meta = dict(db.execute("SELECT key, value FROM meta").fetchall())
        if meta.get("embedder") != embedder.name:
            raise CommandRefused(
                f"the index was built with {meta.get('embedder')}, not {embedder.name}",
                hint="run 'mindavatar index build' again",
            )
        qvec = embedder.encode([query])[0]
        # Checked again here, not only at build time: a hold-out made after the build
        # must still keep its talks out of every answer.
        banned = held_out_source_ids(settings, avatar_id)
        return SearchResult(
            statements=_statements(db, query, qvec, cutoff, banned, limit),
            book_facts=_book_facts(db, query, qvec, cutoff, limit) if books else [],
        )
    finally:
        db.close()


def _statements(
    db: sqlite3.Connection,
    query: str,
    qvec: np.ndarray,
    cutoff: str | None,
    banned: set[str],
    limit: int,
) -> list[Hit]:
    kinds = {r[0]: weight_for(r[1]) for r in db.execute("SELECT rowid, talk_kind FROM statements")}
    hits: list[Hit] = []
    for row, scores in _rank(db, "statements", query, qvec, cutoff, banned, kinds)[:limit]:
        sid, title, url, day, start, kind, text, id_ = db.execute(
            "SELECT source_id, title, url, date, start_s, talk_kind, text, id "
            "FROM statements WHERE rowid = ?",
            (row,),
        ).fetchone()
        ref = SourceRef(
            source_id=sid,
            url=url,
            title=title,
            date=day,
            seconds=None if start is None else int(start),
        )
        hits.append(
            Hit(
                kind="statement",
                id=id_,
                text=text,
                date=day,
                scores=scores,
                source_id=sid,
                title=title,
                talk_kind=kind,
                start_s=start,
                link=ref.link() if url else None,
            )
        )
    return hits


def _book_facts(
    db: sqlite3.Connection, query: str, qvec: np.ndarray, cutoff: str | None, limit: int
) -> list[Hit]:
    hits: list[Hit] = []
    for row, scores in _rank(db, "passages", query, qvec, cutoff, set(), {})[:limit]:
        id_, book_id, title, author, chapter, position, day, text = db.execute(
            "SELECT id, book_id, book_title, author, chapter, position, date, text "
            "FROM passages WHERE rowid = ?",
            (row,),
        ).fetchone()
        hits.append(
            Hit(
                kind="book-fact",
                id=id_,
                text=text,
                date=day,
                scores=scores,
                book_id=book_id,
                title=title,
                author=author,
                chapter=chapter,
                position=position,
            )
        )
    return hits
