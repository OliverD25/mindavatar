import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from mindavatar.core.library import init_library, library_status
from mindavatar.doors.cli import app


@pytest.fixture(autouse=True)
def no_global_git(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    empty = tmp_path / "gitconfig"
    empty.write_text("")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(empty))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")


def _git(path: Path, *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=path, capture_output=True, text=True, check=True)
    return done.stdout


def _run(tmp_path: Path, *args: str) -> tuple[int, dict[str, Any]]:
    env = {"MINDAVATAR_LIBRARY": str(tmp_path / "lib")}
    result = CliRunner().invoke(app, [*args, "--json"], env=env)
    return result.exit_code, json.loads(result.output)


def test_init_creates_files_and_one_commit(tmp_path: Path) -> None:
    lib = tmp_path / "lib"
    outcome = init_library(lib, dry_run=False)
    assert outcome.already_existed is False
    assert (lib / ".mindavatar-library").read_text() == "0\n"
    assert "_audio/" in (lib / ".gitignore").read_text()
    assert "*.sqlite*" in (lib / ".gitignore").read_text()
    assert "Never publish." in (lib / "README.md").read_text()
    assert _git(lib, "rev-list", "--count", "HEAD").strip() == "1"
    assert _git(lib, "branch", "--show-current").strip() == "main"


def test_second_run_changes_nothing(tmp_path: Path) -> None:
    lib = tmp_path / "lib"
    init_library(lib, dry_run=False)
    again = init_library(lib, dry_run=False)
    assert again.already_existed is True
    assert again.created == []
    assert _git(lib, "rev-list", "--count", "HEAD").strip() == "1"


def test_dry_run_creates_nothing(tmp_path: Path) -> None:
    lib = tmp_path / "lib"
    outcome = init_library(lib, dry_run=True)
    assert ".mindavatar-library" in outcome.created
    assert not lib.exists()


def test_non_empty_folder_is_refused(tmp_path: Path) -> None:
    lib = tmp_path / "lib"
    lib.mkdir()
    (lib / "stuff.txt").write_text("x")
    code, payload = _run(tmp_path, "library", "init")
    assert code == 2
    assert payload["ok"] is False
    assert not (lib / ".mindavatar-library").exists()


def test_status_of_a_fresh_library(tmp_path: Path) -> None:
    lib = tmp_path / "lib"
    init_library(lib, dry_run=False)
    (lib / "ada").mkdir()
    status = library_status(lib)
    assert status.is_library and status.exists
    assert status.git_clean is True
    assert status.changed_files == 0
    assert status.remote_url is None
    assert status.ahead is None
    assert status.avatar_folders == 1
    (lib / "new.txt").write_text("x")
    assert library_status(lib).changed_files == 1


def test_status_of_a_missing_folder(tmp_path: Path) -> None:
    status = library_status(tmp_path / "none")
    assert not status.exists and not status.is_library
    assert status.git_clean is None


def test_commands_through_the_cli(tmp_path: Path) -> None:
    code, init = _run(tmp_path, "library", "init")
    assert code == 0
    assert init["changes"]
    code, status = _run(tmp_path, "library", "status")
    assert code == 0
    assert init["audit_id"]
    assert status["data"]["changed_files"] == 0
    assert status["data"]["audit_uncommitted"] is True
    assert status["data"]["git_clean"] is True
    assert status["data"]["remote_url"] is None


def test_status_reports_the_audit_folder_separately(tmp_path: Path) -> None:
    lib = tmp_path / "lib"
    init_library(lib, dry_run=False)
    assert library_status(lib).audit_uncommitted is False
    (lib / "_audit").mkdir()
    (lib / "_audit" / "2026-12.jsonl").write_text("{}\n")
    status = library_status(lib)
    assert status.audit_uncommitted is True
    assert status.git_clean is True and status.changed_files == 0
    (lib / "new.txt").write_text("x")
    status = library_status(lib)
    assert status.git_clean is False and status.changed_files == 1
    assert status.audit_uncommitted is True


def test_init_at_another_path_audits_into_that_library(tmp_path: Path) -> None:
    other = tmp_path / "other"
    code, init = _run(tmp_path, "library", "init", "--path", str(other))
    assert code == 0 and init["audit_id"]
    assert "audit_library" not in init
    lines = (next((other / "_audit").glob("*.jsonl"))).read_text().splitlines()
    assert json.loads(lines[0])["audit_id"] == init["audit_id"]
    assert not (tmp_path / "lib").exists()
