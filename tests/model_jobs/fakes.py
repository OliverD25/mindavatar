import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from mindavatar.core.describe import default_registry
from mindavatar.core.execute import execute
from mindavatar.core.model.kinds import JobKind
from mindavatar.core.result import CommandResult


class EchoIn(BaseModel):
    text: str


class EchoOut(BaseModel):
    echo: str


ECHO = JobKind(
    name="echo-test",
    instructions="Copy the text of the item into the echo field.",
    input_model=EchoIn,
    output_model=EchoOut,
    model_hint="cheap",
)


def run(name: str, params: dict[str, Any], *, dry_run: bool = False) -> tuple[CommandResult, int]:
    registry = default_registry()
    return execute(registry, registry.get(name), params, door="cli", dry_run=dry_run)


class FakeWorker:
    """Does what the model-worker skill does, with echo outputs, through the real commands."""

    def __init__(self, batch_id: str, work_dir: Path) -> None:
        self.batch_id = batch_id
        self.work_dir = work_dir
        self.rounds = 0

    def work(self, limit: int = 20) -> int:
        result, _ = run("job next", {"batch_id": self.batch_id, "limit": limit})
        assert result.ok
        data = result.data
        lines = [
            json.dumps({"item_id": i["item_id"], "output": {"echo": i["input"]["text"]}})
            for i in data["items"]
        ]
        if lines:
            self.rounds += 1
            path = self.work_dir / f"round-{self.rounds}.jsonl"
            path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
            done, code = run(
                "job submit",
                {"batch_id": self.batch_id, "results_file": str(path), "worker": "fake"},
            )
            assert code == 0
            assert len(done.data["accepted"]) == len(lines)
        remaining: int = data["remaining"]
        return remaining


Answer = Callable[[str, dict[str, Any]], dict[str, Any] | str]


class ScriptedWorker:
    """Works every pending item of a batch through the real job commands.

    `answer(item_id, input)` returns the output, or a string, which is submitted as an error.
    """

    def __init__(self, work_dir: Path, answer: Answer) -> None:
        self.work_dir = work_dir
        self.answer = answer
        self.rounds = 0

    def work_all(self, batch_id: str) -> int:
        done = 0
        while True:
            result, _ = run("job next", {"batch_id": batch_id, "limit": 100})
            assert result.ok
            items = result.data["items"]
            if not items:
                return done
            lines = []
            for item in items:
                reply = self.answer(item["item_id"], item["input"])
                key = "error" if isinstance(reply, str) else "output"
                lines.append(json.dumps({"item_id": item["item_id"], key: reply}))
            self.rounds += 1
            path = self.work_dir / f"scripted-{batch_id}-{self.rounds}.jsonl"
            path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
            _, code = run(
                "job submit", {"batch_id": batch_id, "results_file": str(path), "worker": "fake"}
            )
            assert code == 0
            done += len(lines)
