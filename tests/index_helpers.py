import hashlib
import json
import re
from collections.abc import Sequence
from typing import Any

import numpy as np

from helpers import AVATAR
from mindavatar.core.index.embedder import Vectors
from mindavatar.core.mindfile import Source
from mindavatar.core.settings import Settings


class FakeEmbedder:
    """Hashes each word into one of 64 slots. No model, no torch."""

    name = "fake-hash"
    dim = 64

    def __init__(self) -> None:
        self.warnings: list[str] = []

    def encode(self, texts: Sequence[str]) -> Vectors:
        out = np.zeros((len(texts), self.dim), dtype=np.float32)
        for row, text in enumerate(texts):
            for word in re.findall(r"\w+", text.lower()):
                slot = int(hashlib.md5(word.encode()).hexdigest(), 16) % self.dim
                out[row, slot] += 1.0
        norms = np.linalg.norm(out, axis=1, keepdims=True)
        return (out / np.where(norms == 0, 1.0, norms)).astype(np.float32)


class BrokenEmbedder(FakeEmbedder):
    def encode(self, texts: Sequence[str]) -> Vectors:
        raise RuntimeError("the GPU fell over")


def source(sid: str, title: str, kind: str, when: str) -> Source:
    return Source.model_validate(
        {
            "id": sid,
            "kind": "youtube",
            "role": "own-words",
            "title": title,
            "url": f"https://www.youtube.com/watch?v={sid}",
            "date": when,
            "date_precision": "day",
            "talk_kind": kind,
            "language": "en",
            "rights": "copyrighted",
        }
    )


def write_sources(settings: Settings, sources: list[Source]) -> None:
    folder = settings.avatars_dir / AVATAR
    (folder / "sources.jsonl").write_text(
        "".join(s.model_dump_json() + "\n" for s in sources), encoding="utf-8"
    )


def statement(
    sid: str, source_id: str, when: str, text: str, start: float = 60.0
) -> dict[str, Any]:
    return {
        "id": sid,
        "source_id": source_id,
        "date": when,
        "start_s": start,
        "end_s": start + 5,
        "text": text,
        "topics": [],
    }


def write_statements(settings: Settings, rows: list[dict[str, Any]]) -> None:
    folder = settings.library_dir / AVATAR
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "statements.jsonl").write_text(
        "".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8"
    )


def write_book(
    settings: Settings, book_id: str, texts: list[str], when: str = "2020-06-01"
) -> None:
    folder = settings.library_dir / AVATAR / "books" / book_id
    folder.mkdir(parents=True)
    info = {"book_id": book_id, "title": "Small Tools", "author": "Bo Writer", "date": when}
    (folder / "book.json").write_text(json.dumps(info), encoding="utf-8")
    lines = [
        {"id": f"{book_id}-p{i}", "book_id": book_id, "chapter": "One", "position": i, "text": t}
        for i, t in enumerate(texts, start=1)
    ]
    (folder / "passages.jsonl").write_text(
        "".join(json.dumps(r) + "\n" for r in lines), encoding="utf-8"
    )


def write_holdout(settings: Settings, source_ids: list[str]) -> None:
    path = settings.avatars_dir / AVATAR / "holdout.json"
    path.write_text(
        json.dumps(
            {
                "format_version": 0,
                "picked_at": "2026-12-16",
                "seed": 1,
                "share": 0.1,
                "source_ids": source_ids,
            }
        ),
        encoding="utf-8",
    )
