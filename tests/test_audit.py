import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import anyio
import pytest
from mcp import Client
from pydantic import BaseModel

from mindavatar.core import execute as execute_module
from mindavatar.core.audit import AuditRecord, mask_secrets, read_audit
from mindavatar.core.commands import (
    Command,
    CommandContext,
    CommandRefused,
    NoParams,
    Registry,
)
from mindavatar.core.describe import default_registry
from mindavatar.core.execute import execute
from mindavatar.core.library import GITIGNORE
from mindavatar.core.result import Change, CommandResult, Verify
from mindavatar.core.settings import Settings, load_settings
from mindavatar.doors.mcp import build_server

ID_PATTERN = re.compile(r"^a_\d{8}_[0-9a-f]{8}$")


class EditParams(BaseModel):
    name: str
    api_token: str = ""
    mode: str = "ok"


def _edit(params: EditParams, ctx: CommandContext) -> CommandResult:
    if params.mode == "refuse":
        raise CommandRefused("a rule said no")
    change = Change.model_validate(
        {"entity": "thing", "id": params.name, "field": "name", "from": "a", "to": "b"}
    )
    return CommandResult(changes=[change])


def _read(params: NoParams, ctx: CommandContext) -> CommandResult:
    return CommandResult(data=["x"])


def _verify_pass(params: EditParams, ctx: CommandContext) -> Verify:
    return Verify(passed=True, checks=3)


def _verify_fail(params: EditParams, ctx: CommandContext) -> Verify:
    return Verify(passed=False, checks=3)


def _registry() -> Registry:
    registry = default_registry()
    registry.register(Command("thing edit", "Edit.", "medium", True, EditParams, _edit))
    registry.register(Command("thing read", "Read.", "low", False, NoParams, _read))
    registry.register(
        Command("thing good", "Good.", "medium", True, EditParams, _edit, _verify_pass)
    )
    registry.register(Command("thing bad", "Bad.", "medium", True, EditParams, _edit, _verify_fail))
    return registry


def _library(tmp_path: Path) -> Settings:
    library = tmp_path / "lib"
    library.mkdir()
    return Settings(library_dir=library, avatars_dir=tmp_path / "avatars")


def _month() -> str:
    return datetime.now(UTC).strftime("%Y-%m")


def _run(
    name: str, params: dict[str, Any], settings: Settings, *, dry_run: bool = False
) -> tuple[CommandResult, int]:
    registry = _registry()
    return execute(
        registry, registry.get(name), params, door="cli", dry_run=dry_run, settings=settings
    )


def test_record_shape_and_id(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MINDAVATAR_ACTOR", "agent:s1")
    settings = _library(tmp_path)
    result, code = _run("thing edit", {"name": "n"}, settings)
    assert code == 0
    assert result.audit_id is not None and ID_PATTERN.match(result.audit_id)
    raw = (settings.library_dir / "_audit" / f"{_month()}.jsonl").read_bytes()
    assert raw.endswith(b"\n") and b"\r" not in raw
    line = json.loads(raw.decode("utf-8"))
    assert set(line) == {
        "audit_id", "time", "actor", "door", "action", "inputs", "ok", "changes", "verify", "error"
    }  # fmt: skip
    assert line["audit_id"] == result.audit_id
    assert re.match(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$", line["time"])
    assert (line["actor"], line["door"], line["action"]) == ("agent:s1", "cli", "thing.edit")
    assert line["ok"] is True and line["error"] is None and line["verify"] is None
    assert line["changes"][0]["from"] == "a"
    [record] = read_audit(settings.library_dir, _month())
    assert isinstance(record, AuditRecord) and record.audit_id == result.audit_id


def test_actor_defaults_to_unknown(tmp_path: Path) -> None:
    settings = _library(tmp_path)
    _run("thing edit", {"name": "n"}, settings)
    [record] = read_audit(settings.library_dir, _month())
    assert record.actor == "user:unknown"


def test_secrets_are_masked(tmp_path: Path) -> None:
    settings = _library(tmp_path)
    _run("thing edit", {"name": "n", "api_token": "hunter2"}, settings)
    [record] = read_audit(settings.library_dir, _month())
    assert record.inputs == {"name": "n", "api_token": "***"}
    masked = mask_secrets({"Password": "x", "a": {"My_Key": "y", "ok": 1}, "l": [{"secret": 1}]})
    assert masked == {"Password": "***", "a": {"My_Key": "***", "ok": 1}, "l": [{"secret": "***"}]}


def test_refused_changing_command_is_audited(tmp_path: Path) -> None:
    settings = _library(tmp_path)
    result, code = _run("thing edit", {"name": "n", "mode": "refuse"}, settings)
    assert code == 2 and result.audit_id is not None
    [record] = read_audit(settings.library_dir, _month())
    assert record.ok is False and record.error is not None
    assert record.error["message"] == "a rule said no"


def test_read_command_and_dry_run_write_nothing(tmp_path: Path) -> None:
    settings = _library(tmp_path)
    read, _ = _run("thing read", {}, settings)
    dry, _ = _run("thing edit", {"name": "n"}, settings, dry_run=True)
    assert read.audit_id is None and dry.audit_id is None
    assert dry.dry_run is True
    assert not (settings.library_dir / "_audit").exists()


def test_missing_library_gives_null_audit_id(tmp_path: Path) -> None:
    settings = Settings(library_dir=tmp_path / "nope", avatars_dir=tmp_path)
    result, code = _run("thing edit", {"name": "n"}, settings)
    assert code == 0 and result.audit_id is None and result.warnings == []
    assert not (tmp_path / "nope").exists()


def test_unwritable_audit_keeps_the_result_and_warns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(library_dir: Path, record: AuditRecord) -> str:
        raise OSError("disk is read-only")

    monkeypatch.setattr(execute_module, "write_audit", broken)
    result, code = _run("thing edit", {"name": "n"}, _library(tmp_path))
    assert code == 0 and result.ok and len(result.changes) == 1
    assert result.audit_id is None
    assert len(result.warnings) == 1 and "audit line could not be written" in result.warnings[0]


def test_post_verify_passing(tmp_path: Path) -> None:
    settings = _library(tmp_path)
    result, code = _run("thing good", {"name": "n"}, settings)
    assert code == 0 and result.ok
    assert result.verify == Verify(passed=True, checks=3)
    [record] = read_audit(settings.library_dir, _month())
    assert record.verify == {"passed": True, "checks": 3}


def test_post_verify_failing_keeps_the_changes(tmp_path: Path) -> None:
    settings = _library(tmp_path)
    result, code = _run("thing bad", {"name": "n"}, settings)
    assert code == 2 and not result.ok
    assert result.error is not None and "WAS made" in result.error.message
    assert len(result.changes) == 1 and result.verify == Verify(passed=False, checks=3)
    [record] = read_audit(settings.library_dir, _month())
    assert record.ok is False


def test_post_verify_skipped_for_dry_run(tmp_path: Path) -> None:
    result, code = _run("thing bad", {"name": "n"}, _library(tmp_path), dry_run=True)
    assert code == 0 and result.verify is None


def test_init_writes_one_line_into_the_new_library(tmp_path: Path) -> None:
    settings = load_settings()
    registry = default_registry()
    command = registry.get("library init")
    result, code = execute(registry, command, {}, door="cli", settings=settings)
    assert code == 0 and result.audit_id is not None
    [record] = read_audit(settings.library_dir, _month())
    assert record.audit_id == result.audit_id and record.action == "library.init"
    assert len(record.changes) > 0

    again, code = execute(registry, command, {}, door="cli", settings=settings)
    assert code == 0 and again.changes == [] and again.audit_id is not None
    records = read_audit(settings.library_dir, _month())
    assert len(records) == 2 and records[1].changes == []


def test_init_dry_run_changes_nothing(tmp_path: Path) -> None:
    settings = load_settings()
    registry = default_registry()
    result, code = execute(
        registry, registry.get("library init"), {}, door="cli", dry_run=True, settings=settings
    )
    assert code == 0 and result.dry_run is True and result.audit_id is None
    assert not settings.library_dir.exists()


def test_library_gitignore_keeps_the_audit_log() -> None:
    patterns = [p.strip() for p in GITIGNORE.splitlines() if p.strip()]
    assert not any(p.lstrip("/").startswith(("_audit", "*.jsonl", "_*")) for p in patterns)
    assert "_audit/2026-12.jsonl" not in patterns


def test_mcp_returns_the_same_audit_field_as_the_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _library(tmp_path)

    async def run() -> dict[str, Any]:
        async with Client(build_server(_registry())) as client:
            out = await client.call_tool("thing_edit", {"name": "n"})
            assert out.structured_content is not None
            return dict(out.structured_content)

    monkeypatch.setenv("MINDAVATAR_LIBRARY", str(settings.library_dir))
    payload = anyio.run(run)
    assert ID_PATTERN.match(payload["audit_id"])
    [record] = read_audit(settings.library_dir, _month())
    assert record.audit_id == payload["audit_id"] and record.door == "mcp"
