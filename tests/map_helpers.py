import json
from pathlib import Path
from typing import Any

from helpers import AVATAR, run
from mindavatar.core.settings import Settings
from model_jobs.fakes import ScriptedWorker


def add_talk(
    source_id: str,
    when: str,
    talk_kind: str = "interview",
    *,
    kind: str = "youtube",
    role: str = "own-words",
) -> None:
    _, code = run(
        "source add",
        {
            "avatar_id": AVATAR,
            "source_id": source_id,
            "kind": kind,
            "role": role,
            "title": f"Talk {source_id}",
            "url": f"https://example.org/{source_id}",
            "date": when,
            "talk_kind": talk_kind,
            "duration_s": 1800.0,
            "state": "transcribed",
        },
    )
    assert code == 0


def write_statements(settings: Settings, rows: list[dict[str, Any]]) -> None:
    path = settings.library_dir / AVATAR / "statements.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8", newline="\n")


def statement(source_id: str, n: int, start_s: float, text: str | None = None) -> dict[str, Any]:
    return {
        "id": f"{source_id}-s{n}",
        "source_id": source_id,
        "date": "2020-01-01",
        "start_s": start_s,
        "text": text or f"Ada Example says made-up thing number {n} about small tools.",
        "topics": [],
    }


def build(params: dict[str, Any] | None = None, *, dry_run: bool = False) -> Any:
    return run("map build", {"avatar_id": AVATAR, **(params or {})}, dry_run=dry_run)


def digest_answer(_item_id: str, inp: dict[str, Any]) -> dict[str, Any]:
    first = inp["statements"][0]["start_s"]
    cite = {"source_id": inp["source_id"], "start_s": first}
    return {
        "beliefs": [{"text": f"Small tools win ({inp['source_id']}).", "cites": [cite]}],
        "mental_models": [{"text": "Starts from the smallest tool.", "cites": [cite]}],
        "style": [{"text": "Short plain sentences.", "cites": [cite]}],
        "topics": [{"text": "Tools", "cites": [cite]}],
    }


def echo_lines(_item_id: str, inp: dict[str, Any]) -> dict[str, Any]:
    """Turns each input entry into one bullet that keeps its tokens."""
    return {"lines": ["- " + e.split(" | ")[-1].removeprefix("- ") for e in inp["entries"]]}


def work(tmp_path: Path, batch_id: str, answer: Any) -> int:
    folder = tmp_path / "work"
    folder.mkdir(exist_ok=True)
    return ScriptedWorker(folder, answer).work_all(batch_id)
