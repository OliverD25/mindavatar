import hashlib
import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from helpers import AVATAR
from mindavatar.core.mindfile import SourceMeta
from mindavatar.core.settings import Settings

Row = tuple[float, float, str, str]


def folder(settings: Settings, source_id: str) -> Path:
    return settings.library_dir / AVATAR / "sources" / source_id


def put(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def add_meta(
    settings: Settings,
    source_id: str,
    *,
    state: str,
    year: int,
    kind: str,
    method: str | None = None,
) -> None:
    meta = SourceMeta.model_validate(
        {
            "id": source_id,
            "kind": "youtube",
            "role": "own-words",
            "title": f"Made-up talk {source_id}",
            "url": f"https://example.com/{source_id}",
            "date": f"{year}-05-01",
            "date_precision": "day",
            "talk_kind": kind,
            "duration_s": 3600.0,
            "language": "en",
            "rights": "copyrighted",
            "state": state,
            "method": method,
        }
    )
    put(folder(settings, source_id) / "meta.json", meta.model_dump_json(exclude_none=True) + "\n")


def add_transcript(
    settings: Settings,
    source_id: str,
    rows: Sequence[Row],
    *,
    mark: str | None = None,
    marked: bool = False,
) -> str:
    text = "".join(
        json.dumps({"start_s": a, "end_s": b, "text": t, "speaker": s}) + "\n"
        for a, b, t, s in rows
    )
    put(folder(settings, source_id) / "transcript.jsonl", text)
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    if mark is not None:
        report: dict[str, Any] = {
            "words": 1,
            "minutes_covered": 1.0,
            "coverage": None,
            "words_per_minute": 1.0,
            "largest_gap_s": 0.0,
            "repeat_share": 0.0,
            "noise_share": 0.0,
            "common_word_share": None,
            "language_match": None,
            "mark": mark,
            "reasons": [],
        }
        saved = {"report": report, "measured_at": "2026-12-15T10:00:00.000Z"}
        put(
            folder(settings, source_id) / "quality.json",
            json.dumps(saved | {"transcript_sha256": digest}),
        )
    if marked:
        seconds = {"person": 0.0, "other": 0.0, "unsure": 0.0}
        speakers = {
            "source_id": source_id,
            "batch_id": "b-test",
            "transcript_sha256_before": "0" * 64,
            "transcript_sha256_after": digest,
            "pieces": len(rows),
            "chunks": 1,
            "chunk_problems": {},
            "seconds": seconds,
            "share": seconds,
            "marked_at": "2026-12-15T10:00:00.000Z",
        }
        put(folder(settings, source_id) / "speakers.json", json.dumps(speakers))
    return digest


def pieces(count: int, words: int, speaker: str, *, piece_s: float = 10.0) -> list[Row]:
    return [
        (i * piece_s, (i + 1) * piece_s, " ".join(f"w{i}x{j}" for j in range(words)), speaker)
        for i in range(count)
    ]


def put_lines(path: Path, rows: list[dict[str, Any]]) -> None:
    put(path, "".join(json.dumps(r) + "\n" for r in rows))
