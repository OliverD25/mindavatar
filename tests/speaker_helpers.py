import json
from pathlib import Path
from typing import Any

from helpers import AVATAR, run
from mindavatar.core.mindfile import TranscriptPiece
from mindavatar.core.settings import Settings
from mindavatar.core.speakers import speakers_dir
from model_jobs.fakes import ScriptedWorker
from quality_helpers import sentence, write_transcript

DEFAULT_DATES = {"a": "2020-01-10", "b": "2021-02-11", "c": "2022-03-12", "d": "2023-04-13"}


def unmarked(count: int, words: int = 8, piece_s: float = 10.0) -> list[TranscriptPiece]:
    return [
        TranscriptPiece(
            start_s=i * piece_s,
            end_s=(i + 1) * piece_s,
            text=sentence(i, words),
            speaker="unsure",
        )
        for i in range(count)
    ]


def video_id(source_id: str) -> str:
    return (source_id.replace("-", "_") + "XXXXXXXXXXX")[:11]


def add_source(
    settings: Settings,
    source_id: str,
    pieces: list[TranscriptPiece] | None,
    *,
    when: str | None = None,
    url: str | None = None,
    state: str = "transcribed",
) -> Path | None:
    _, code = run(
        "source add",
        {
            "avatar_id": AVATAR,
            "source_id": source_id,
            "kind": "youtube",
            "role": "own-words",
            "title": f"Talk {source_id}",
            "url": url or f"https://www.youtube.com/watch?v={video_id(source_id)}",
            "date": when or DEFAULT_DATES.get(source_id[0], "2024-03-05"),
            "talk_kind": "interview",
            "duration_s": 1800.0,
            "state": state,
        },
    )
    assert code == 0
    return None if pieces is None else write_transcript(settings, AVATAR, source_id, pieces)


def speakers(params: dict[str, Any] | None = None, *, dry_run: bool = False) -> Any:
    return run("source speakers", {"avatar_id": AVATAR, **(params or {})}, dry_run=dry_run)


def sources_snapshot(settings: Settings) -> dict[str, bytes]:
    base = settings.library_dir / AVATAR / "sources"
    return {p.relative_to(base).as_posix(): p.read_bytes() for p in base.rglob("*") if p.is_file()}


def library_snapshot(settings: Settings) -> dict[str, bytes]:
    base = settings.library_dir
    return {
        p.relative_to(base).as_posix(): p.read_bytes()
        for p in base.rglob("*")
        if p.is_file() and "_audit" not in p.relative_to(base).parts
    }


def half_and_half(_item_id: str, inp: dict[str, Any]) -> dict[str, Any]:
    """The first piece is `other`, the rest is `person`; a one-piece chunk is `other`."""
    first = inp["pieces"][0]["i"]
    last = inp["pieces"][-1]["i"]
    runs = [{"from_i": first, "to_i": first, "speaker": "other", "confidence": 0.9}]
    if last > first:
        runs.append({"from_i": first + 1, "to_i": last, "speaker": "person", "confidence": 0.8})
    return {"runs": runs}


def work(tmp_path: Path, batch_id: str, table: dict[str, Any] | None = None) -> None:
    table = table or {}
    worker = ScriptedWorker(
        tmp_path, lambda item_id, inp: table.get(item_id) or half_and_half(item_id, inp)
    )
    worker.work_all(batch_id)


def state_of(settings: Settings, folder: Path | None = None) -> dict[str, Any]:
    path = (folder or speakers_dir(settings, AVATAR)) / "state.json"
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


def transcript_rows(settings: Settings, source_id: str) -> list[dict[str, Any]]:
    path = settings.library_dir / AVATAR / "sources" / source_id / "transcript.jsonl"
    return [json.loads(x) for x in path.read_text(encoding="utf-8").split("\n") if x.strip()]
