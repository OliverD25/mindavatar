import json
import shutil
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from mindavatar.core import doctor
from mindavatar.core.doctor import DoctorCheck, ToolError, find_js_runtime, run_doctor
from mindavatar.core.library import init_library
from mindavatar.core.settings import Settings
from mindavatar.doors.cli import app

TODAY = date(2026, 12, 15)
GB = 1024**3


class Machine:
    """A fake machine: which programs exist, what they print, how much disk is free."""

    def __init__(self, tmp_path: Path) -> None:
        self.programs: dict[str, str] = {
            "deno": "deno 2.1.4 (stable)",
            "ffmpeg": "ffmpeg version 7.1 Copyright",
            "nvidia-smi": "RTX 4090, 24564 MiB",
            "git": "git version 2.45.0",
        }
        self.outputs: dict[tuple[str, ...], str | ToolError] = {
            ("deno", "--version"): "deno 2.1.4 (stable)",
            ("node", "--version"): "v20.11.0",
            ("ffmpeg", "-version"): "ffmpeg version 7.1 Copyright",
            ("git", "--version"): "git version 2.45.0",
            ("git", "rev-parse", "--is-inside-work-tree"): "true",
            ("git", "config", "core.hooksPath"): "scripts/hooks",
        }
        self.gpu: str | ToolError = "NVIDIA RTX 4090, 24564 MiB"
        self.ytdlp = "2026.12.12"
        self.speech: str | Exception = "1.2.1"
        self.free = 200 * GB
        self.settings = Settings(library_dir=tmp_path / "lib", avatars_dir=tmp_path / "avatars")
        init_library(self.settings.library_dir, dry_run=False)

    def which(self, name: str) -> str | None:
        return f"/bin/{name}" if name in self.programs else None

    def run(self, args: list[str]) -> str:
        key = (Path(args[0]).name, *args[1:])
        if key[0] == "nvidia-smi":
            if isinstance(self.gpu, ToolError):
                raise self.gpu
            return self.gpu
        out = self.outputs.get(key, ToolError(f"{key[0]} exited with code 1"))
        if isinstance(out, ToolError):
            raise out
        return out


@pytest.fixture
def machine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Machine:
    m = Machine(tmp_path)
    monkeypatch.setattr(shutil, "which", m.which)
    monkeypatch.setattr(doctor, "run_first_line", m.run)
    monkeypatch.setattr(doctor, "_ytdlp_version", lambda: m.ytdlp)
    monkeypatch.setattr(doctor, "_free_bytes", lambda path: m.free)

    def speech() -> str:
        if isinstance(m.speech, Exception):
            raise m.speech
        return m.speech

    monkeypatch.setattr(doctor, "_load_speech_to_text", speech)
    return m


def _check(m: Machine, name: str) -> DoctorCheck:
    return next(c for c in run_doctor(m.settings, TODAY) if c.name == name)


def test_everything_fine(machine: Machine) -> None:
    checks = run_doctor(machine.settings, TODAY)
    assert {c.status for c in checks} == {"ok"}
    assert all(c.fix is None for c in checks)


def test_ytdlp_exact_borders(machine: Machine) -> None:
    machine.ytdlp = "2026.10.31"  # 45 days
    assert _check(machine, "yt-dlp").status == "ok"
    machine.ytdlp = "2026.10.30"  # 46 days
    assert _check(machine, "yt-dlp").status == "warn"
    machine.ytdlp = "2026.09.16"  # 90 days
    assert _check(machine, "yt-dlp").status == "warn"
    machine.ytdlp = "2026.09.15"  # 91 days
    check = _check(machine, "yt-dlp")
    assert check.status == "fail"
    assert check.fix == "Run: uv lock --upgrade-package yt-dlp && uv sync"


def test_ytdlp_cannot_be_imported(machine: Machine, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken() -> str:
        raise ImportError("no module")

    monkeypatch.setattr(doctor, "_ytdlp_version", broken)
    assert _check(machine, "yt-dlp").status == "fail"


def test_deno_is_preferred_over_node(machine: Machine) -> None:
    machine.programs["node"] = "x"
    runtime = find_js_runtime()
    assert runtime is not None
    assert (runtime.name, runtime.version) == ("deno", "2.1.4")


def test_node_20_is_enough_and_node_18_is_not(machine: Machine) -> None:
    del machine.programs["deno"]
    machine.programs["node"] = "x"
    runtime = find_js_runtime()
    assert runtime is not None
    assert (runtime.name, runtime.version) == ("node", "20.11.0")
    assert "node 20.11.0" in _check(machine, "js-runtime").detail
    machine.outputs[("node", "--version")] = "v18.19.0"
    assert find_js_runtime() is None
    check = _check(machine, "js-runtime")
    assert check.status == "fail"
    assert check.fix is not None


def test_no_js_runtime(machine: Machine) -> None:
    del machine.programs["deno"]
    assert find_js_runtime() is None


@pytest.mark.parametrize("name", ["ffmpeg", "git"])
def test_missing_program_fails(machine: Machine, name: str) -> None:
    del machine.programs[name]
    check = _check(machine, name)
    assert check.status == "fail"
    assert check.fix


def test_program_that_times_out_fails_with_reason(machine: Machine) -> None:
    machine.outputs[("ffmpeg", "-version")] = ToolError("ffmpeg did not answer within 10 seconds")
    check = _check(machine, "ffmpeg")
    assert check.status == "fail"
    assert "did not answer" in check.detail


def test_gpu_name_and_memory(machine: Machine) -> None:
    detail = _check(machine, "gpu").detail
    assert "NVIDIA RTX 4090" in detail
    assert "24564 MiB" in detail


def test_no_gpu_is_only_a_warning(machine: Machine) -> None:
    del machine.programs["nvidia-smi"]
    assert _check(machine, "gpu").status == "warn"


def test_gpu_query_that_hangs_is_a_warning(machine: Machine) -> None:
    machine.gpu = ToolError("nvidia-smi did not answer within 10 seconds")
    check = _check(machine, "gpu")
    assert check.status == "warn"
    assert "did not answer" in check.detail


def test_speech_to_text_ready(machine: Machine) -> None:
    check = _check(machine, "speech-to-text")
    assert check.status == "ok"
    assert "1.2.1" in check.detail


def test_speech_to_text_that_cannot_load_is_only_a_warning_with_a_fix(machine: Machine) -> None:
    machine.speech = OSError("cublas64_12.dll is missing")
    check = _check(machine, "speech-to-text")
    assert check.status == "warn"
    assert "cublas64_12.dll" in check.detail
    assert check.fix is not None and "nvidia-cudnn-cu12" in check.fix


def test_library_missing_fails(machine: Machine, tmp_path: Path) -> None:
    machine.settings = Settings(library_dir=tmp_path / "none", avatars_dir=tmp_path)
    check = _check(machine, "library")
    assert check.status == "fail"
    assert check.fix == "Run: uv run mindavatar library init --path library"


@pytest.mark.parametrize(
    ("free_gb", "status"),
    [(200, "ok"), (50, "ok"), (49, "warn"), (10, "warn"), (9, "fail")],
)
def test_disk_borders(machine: Machine, free_gb: int, status: str) -> None:
    machine.free = free_gb * GB
    assert _check(machine, "disk").status == status


def test_disk_of_missing_library_uses_nearest_parent(machine: Machine, tmp_path: Path) -> None:
    machine.settings = Settings(library_dir=tmp_path / "a" / "b", avatars_dir=tmp_path)
    assert _check(machine, "disk").status == "ok"


def test_commit_hook_variants(machine: Machine) -> None:
    assert _check(machine, "commit-hook").status == "ok"
    machine.outputs[("git", "config", "core.hooksPath")] = ToolError("exited with code 1")
    check = _check(machine, "commit-hook")
    assert (check.status, check.fix) == ("warn", "Run: uv run poe hooks")
    machine.outputs[("git", "rev-parse", "--is-inside-work-tree")] = ToolError("not a repo")
    check = _check(machine, "commit-hook")
    assert check.status == "ok"
    assert check.detail == "not inside a git checkout, nothing to guard"


def _run(m: Machine, tmp_path: Path) -> tuple[int, dict[str, Any]]:
    env = {"MINDAVATAR_LIBRARY": str(m.settings.library_dir)}
    result = CliRunner().invoke(app, ["doctor", "--json"], env=env)
    return result.exit_code, json.loads(result.output)


def test_command_with_warnings_only_exits_0(machine: Machine, tmp_path: Path) -> None:
    del machine.programs["nvidia-smi"]
    code, out = _run(machine, tmp_path)
    assert code == 0
    assert out["ok"] is True
    assert out["data"]["summary"] == {"ok": 8, "warn": 1, "fail": 0}


def test_command_with_a_failure_exits_2_with_the_full_list(
    machine: Machine, tmp_path: Path
) -> None:
    del machine.programs["ffmpeg"]
    code, out = _run(machine, tmp_path)
    assert code == 2
    assert out["ok"] is False
    assert "ffmpeg" in out["error"]["message"]
    assert len(out["data"]["checks"]) == 9
    assert out["data"]["summary"]["fail"] == 1


def test_real_doctor_returns_a_list_and_does_not_crash(tmp_path: Path) -> None:
    settings = Settings(library_dir=tmp_path / "lib", avatars_dir=tmp_path / "av")
    checks = run_doctor(settings)
    assert checks
    assert all(c.status in ("ok", "warn", "fail") for c in checks)
