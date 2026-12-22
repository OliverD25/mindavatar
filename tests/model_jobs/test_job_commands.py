import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import anyio
from mcp import Client
from typer.testing import CliRunner

from mindavatar.core.audit import read_audit
from mindavatar.core.describe import default_registry
from mindavatar.core.model.batches import (
    JobItem,
    batch_status,
    create_batch,
    load_batch,
    read_results,
)
from mindavatar.core.model.kinds import KindRegistry
from mindavatar.core.settings import Settings
from mindavatar.doors.cli import app
from mindavatar.doors.mcp import build_server
from model_jobs.fakes import EchoOut, FakeWorker, run

JOB_COMMANDS = {"job list", "job show", "job next", "job submit"}


def _batch(settings: Settings, count: int = 3) -> str:
    items = [JobItem(item_id=f"i{n}", input={"text": f"t{n}"}) for n in range(count)]
    return create_batch("echo-test", items, "jensen-huang", "note", settings, False).batch_id


def _file(tmp_path: Path, *lines: dict[str, Any]) -> str:
    path = tmp_path / "results.jsonl"
    path.write_text("".join(json.dumps(x) + "\n" for x in lines), encoding="utf-8", newline="\n")
    return str(path)


def _month() -> str:
    return datetime.now(UTC).strftime("%Y-%m")


def test_the_job_commands_are_registered() -> None:
    names = {c.name for c in default_registry().all()}
    assert JOB_COMMANDS <= names


def test_list_and_show(fresh_kinds: KindRegistry, settings: Settings) -> None:
    batch_id = _batch(settings)
    listed, code = run("job list", {})
    assert code == 0
    row = listed.data[0]
    assert (row["batch_id"], row["kind"], row["avatar_id"], row["note"]) == (
        batch_id,
        "echo-test",
        "jensen-huang",
        "note",
    )
    assert row["status"] == {"total": 3, "done": 0, "errors": 0, "pending": 3, "skipped": 0}
    shown, code = run("job show", {"batch_id": batch_id})
    assert code == 0
    assert shown.data["model_hint"] == "cheap"
    assert "echo field" in shown.data["instructions"]
    assert "echo" in shown.data["output_schema"]["properties"]
    assert "text" in shown.data["input_schema"]["properties"]


def test_show_refuses_unknown_batch(fresh_kinds: KindRegistry, settings: Settings) -> None:
    result, code = run("job show", {"batch_id": "b_20260101_00000000"})
    assert code == 2
    assert result.error is not None
    assert "no batch" in result.error.message


def test_next_gives_items_and_remaining(fresh_kinds: KindRegistry, settings: Settings) -> None:
    batch_id = _batch(settings, 5)
    result, _ = run("job next", {"batch_id": batch_id, "limit": 2})
    assert result.data["items"] == [
        {"item_id": "i0", "input": {"text": "t0"}},
        {"item_id": "i1", "input": {"text": "t1"}},
    ]
    assert result.data["remaining"] == 3
    _, code = run("job next", {"batch_id": batch_id, "limit": 0})
    assert code == 2


def test_next_offset_gives_a_slice_that_does_not_move(
    fresh_kinds: KindRegistry, settings: Settings, tmp_path: Path
) -> None:
    batch_id = _batch(settings, 6)
    first, _ = run("job next", {"batch_id": batch_id, "limit": 2, "offset": 2})
    assert [i["item_id"] for i in first.data["items"]] == ["i2", "i3"]
    results = tmp_path / "r.jsonl"
    results.write_text(
        '{"item_id": "i0", "output": {"echo": "t0"}}\n', encoding="utf-8", newline="\n"
    )
    run("job submit", {"batch_id": batch_id, "results_file": str(results)})
    again, _ = run("job next", {"batch_id": batch_id, "limit": 2, "offset": 2})
    assert again.data["items"] == first.data["items"]
    _, code = run("job next", {"batch_id": batch_id, "offset": -1})
    assert code == 2


def test_submit_writes_an_audit_line(
    fresh_kinds: KindRegistry, settings: Settings, tmp_path: Path
) -> None:
    batch_id = _batch(settings)
    file = _file(
        tmp_path, {"item_id": "i0", "output": {"echo": "a"}}, {"item_id": "nope", "error": "x"}
    )
    result, code = run("job submit", {"batch_id": batch_id, "results_file": file, "worker": "w"})
    assert code == 0
    assert result.data["accepted"] == ["i0"]
    assert result.data["rejected"][0]["item_id"] == "nope"
    assert result.audit_id is not None
    records = read_audit(settings.library_dir, _month())
    assert [r.action for r in records] == ["job.submit"]
    assert records[0].inputs["worker"] == "w"


def test_submit_dry_run_writes_nothing(
    fresh_kinds: KindRegistry, settings: Settings, tmp_path: Path
) -> None:
    batch_id = _batch(settings)
    file = _file(tmp_path, {"item_id": "i0", "output": {"echo": "a"}})
    result, code = run("job submit", {"batch_id": batch_id, "results_file": file}, dry_run=True)
    assert code == 0
    assert result.dry_run
    assert result.data["accepted"] == ["i0"]
    assert read_audit(settings.library_dir, _month()) == []
    batch_dir = settings.library_dir / "_jobs" / batch_id
    assert (batch_dir / "results.jsonl").read_text(encoding="utf-8") == ""


def test_submit_refuses_when_every_item_is_rejected(
    fresh_kinds: KindRegistry, settings: Settings, tmp_path: Path
) -> None:
    batch_id = _batch(settings)
    file = _file(tmp_path, {"item_id": "i0", "output": {"bad": 1}}, {"item_id": "zz", "error": "x"})
    result, code = run("job submit", {"batch_id": batch_id, "results_file": file})
    assert code == 2
    assert not result.ok
    assert len(result.data["rejected"]) == 2


def test_submit_reports_broken_lines_and_accepts_an_empty_file(
    fresh_kinds: KindRegistry, settings: Settings, tmp_path: Path
) -> None:
    batch_id = _batch(settings)
    path = tmp_path / "r.jsonl"
    path.write_text('not json\n{"item_id": "i0", "output": {"echo": "a"}}\n', encoding="utf-8")
    result, code = run("job submit", {"batch_id": batch_id, "results_file": str(path)})
    assert code == 0
    assert result.data["rejected"][0]["reason"].startswith("line 1")
    empty = tmp_path / "empty.jsonl"
    empty.write_text("", encoding="utf-8")
    result, code = run("job submit", {"batch_id": batch_id, "results_file": str(empty)})
    assert code == 0
    assert result.data == {"accepted": [], "rejected": []}
    _, code = run("job submit", {"batch_id": batch_id, "results_file": str(tmp_path / "none")})
    assert code == 2


def test_fake_worker_drives_45_items_in_three_rounds(
    fresh_kinds: KindRegistry, settings: Settings, tmp_path: Path
) -> None:
    batch_id = _batch(settings, 45)
    worker = FakeWorker(batch_id, tmp_path)
    remaining = [worker.work(), worker.work(), worker.work()]
    assert remaining == [25, 5, 0]
    assert worker.rounds == 3
    loaded = load_batch(batch_id, settings)
    status = batch_status(loaded)
    assert (status.done, status.pending) == (45, 0)
    assert read_results(loaded)["i44"] == EchoOut(echo="t44")


def test_commands_through_the_cli(
    fresh_kinds: KindRegistry, settings: Settings, tmp_path: Path
) -> None:
    runner = CliRunner()
    batch_id = _batch(settings)
    listed = runner.invoke(app, ["job", "list", "--json"])
    assert json.loads(listed.output)["data"][0]["batch_id"] == batch_id
    shown = runner.invoke(app, ["job", "show", "--batch-id", batch_id, "--json"])
    assert json.loads(shown.output)["data"]["model_hint"] == "cheap"
    nxt = runner.invoke(app, ["job", "next", "--batch-id", batch_id, "--limit", "1", "--json"])
    assert json.loads(nxt.output)["data"]["remaining"] == 2
    file = _file(tmp_path, {"item_id": "i0", "output": {"echo": "a"}})
    args = ["job", "submit", "--batch-id", batch_id, "--results-file", file, "--json"]
    sub = runner.invoke(app, args)
    assert sub.exit_code == 0
    assert json.loads(sub.output)["data"]["accepted"] == ["i0"]
    bad = runner.invoke(app, ["job", "show", "--batch-id", "b_20260101_00000000", "--json"])
    assert bad.exit_code == 2


def test_mcp_lists_the_job_tools() -> None:
    async def go() -> set[str]:
        registry = default_registry()
        async with Client(build_server(registry)) as client:
            tools = {t.name for t in (await client.list_tools()).tools}
        expected = {c.mcp_tool for c in registry.all() if c.name.startswith("job ")}
        assert expected
        return tools & expected

    found = anyio.run(go)
    assert found == {c.mcp_tool for c in default_registry().all() if c.name.startswith("job ")}
