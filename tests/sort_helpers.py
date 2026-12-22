import json
from pathlib import Path
from typing import Any

from helpers import AVATAR, run
from mindavatar.core.settings import Settings
from mindavatar.readers.youtube.find import Candidate, read_candidates
from mindavatar.readers.youtube.plan import find_dir
from model_jobs.fakes import ScriptedWorker

YES_FULL: dict[str, Any] = {
    "speaks": "yes",
    "kind": "keynote",
    "form": "full",
    "reason": "the title names the person and a summit",
}


def vid(number: int) -> str:
    return f"vid{number:08d}"


def cand(number: int, title: str = "", channel: str = "Example Summit", **fields: Any) -> Candidate:
    video_id = vid(number)
    return Candidate(
        video_id=video_id,
        url=f"https://www.youtube.com/watch?v={video_id}",
        title=title or f"Ada Example talk number {number}",
        channel=channel,
        duration_s=fields.pop("duration_s", 1800.0),
        found_by=["q"],
        first_seen="2026-12-15T10:00:00Z",
        **fields,
    )


def candidates_path(settings: Settings) -> Path:
    return find_dir(settings, AVATAR) / "candidates.jsonl"


def write_candidates(settings: Settings, candidates: list[Candidate]) -> None:
    path = candidates_path(settings)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = "".join(
        json.dumps(c.model_dump(mode="json"), ensure_ascii=False) + "\n" for c in candidates
    )
    path.write_text(text, encoding="utf-8", newline="\n")


def give_details(settings: Settings, details: dict[str, dict[str, Any]]) -> None:
    """Mark candidates as fetched; `details` adds or overrides fields per video id."""
    found = read_candidates(candidates_path(settings))
    for video_id, c in found.items():
        extra = details.get(video_id)
        for name, value in {
            "upload_date": "2020-05-01",
            "details_fetched_at": "2026-12-15T11:00:00Z",
        }.items():
            if getattr(c, name) is None:
                setattr(c, name, value)
        for name, value in (extra or {}).items():
            setattr(c, name, value)
    write_candidates(settings, list(found.values()))


def sort(params: dict[str, Any] | None = None, *, dry_run: bool = False) -> Any:
    return run("source sort", {"avatar_id": AVATAR, **(params or {})}, dry_run=dry_run)


def read_lines(path: Path) -> list[dict[str, Any]]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").split("\n") if x.strip()]


def verdicts_of(settings: Settings, folder: Path | None = None) -> dict[str, dict[str, Any]]:
    base = folder or find_dir(settings, AVATAR) / "sort"
    return {r["video_id"]: r for r in read_lines(base / "verdicts.jsonl")}


def snapshot(folder: Path) -> dict[str, bytes]:
    return {
        p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*") if p.is_file()
    }


def work(tmp_path: Path, batch_id: str, table: dict[str, dict[str, Any] | str]) -> None:
    worker = ScriptedWorker(tmp_path, lambda item_id, _input: table.get(item_id, YES_FULL))
    worker.work_all(batch_id)
