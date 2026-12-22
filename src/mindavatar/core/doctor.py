import importlib
import re
import shutil
import subprocess
from datetime import date
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from mindavatar.core.settings import LIBRARY_MARKER, Settings

Status = Literal["ok", "warn", "fail"]

TIMEOUT_SECONDS = 10
YTDLP_WARN_DAYS = 45
YTDLP_FAIL_DAYS = 90
DISK_OK_GB = 50
DISK_WARN_GB = 10
_GB = 1024**3
MIN_NODE_MAJOR = 20


class DoctorCheck(BaseModel):
    name: str
    status: Status
    detail: str
    fix: str | None = None


class JsRuntime(BaseModel):
    name: Literal["deno", "node"]
    path: str
    version: str


class ToolError(Exception):
    pass


def run_first_line(args: list[str]) -> str:
    """The one place that starts a program; tests replace it."""
    try:
        done = subprocess.run(
            args, capture_output=True, text=True, timeout=TIMEOUT_SECONDS, check=False
        )
    except subprocess.TimeoutExpired as err:
        raise ToolError(f"{args[0]} did not answer within {TIMEOUT_SECONDS} seconds") from err
    except OSError as err:
        raise ToolError(f"{args[0]} could not start: {err}") from err
    if done.returncode != 0:
        raise ToolError(f"{args[0]} exited with code {done.returncode}")
    lines = done.stdout.strip().splitlines()
    if not lines:
        raise ToolError(f"{args[0]} printed nothing")
    return lines[0].strip()


def _ytdlp_version() -> str:
    return str(importlib.import_module("yt_dlp.version").__version__)


def _free_bytes(path: Path) -> int:
    return shutil.disk_usage(path).free


def _version_number(line: str) -> str:
    match = re.search(r"\d+(?:\.\d+)+", line)
    return match.group(0) if match else line


def find_js_runtime() -> JsRuntime | None:
    deno = shutil.which("deno")
    if deno:
        try:
            return JsRuntime(
                name="deno", path=deno, version=_version_number(run_first_line([deno, "--version"]))
            )
        except ToolError:
            pass
    node = shutil.which("node")
    if node:
        try:
            version = _version_number(run_first_line([node, "--version"]))
        except ToolError:
            return None
        if int(version.split(".")[0]) >= MIN_NODE_MAJOR:
            return JsRuntime(name="node", path=node, version=version)
    return None


def _check_ytdlp(today: date) -> DoctorCheck:
    fix = "Run: uv lock --upgrade-package yt-dlp && uv sync"
    try:
        version = _ytdlp_version()
    except Exception as err:
        return DoctorCheck(
            name="yt-dlp", status="fail", detail=f"yt-dlp cannot be imported: {err}.", fix=fix
        )
    match = re.match(r"(\d{4})\.(\d{2})\.(\d{2})", version)
    if not match:
        return DoctorCheck(
            name="yt-dlp",
            status="fail",
            detail=f"yt-dlp version {version} has no date in it.",
            fix=fix,
        )
    try:
        age = (today - date(*(int(part) for part in match.groups()))).days
    except ValueError:
        return DoctorCheck(
            name="yt-dlp",
            status="fail",
            detail=f"yt-dlp version {version} is not a real date.",
            fix=fix,
        )
    detail = f"yt-dlp {version} is {age} days old."
    if age <= YTDLP_WARN_DAYS:
        return DoctorCheck(name="yt-dlp", status="ok", detail=detail)
    status: Status = "warn" if age <= YTDLP_FAIL_DAYS else "fail"
    return DoctorCheck(name="yt-dlp", status=status, detail=detail, fix=fix)


def _check_js_runtime() -> DoctorCheck:
    runtime = find_js_runtime()
    if runtime:
        return DoctorCheck(
            name="js-runtime",
            status="ok",
            detail=f"{runtime.name} {runtime.version} found at {runtime.path}.",
        )
    return DoctorCheck(
        name="js-runtime",
        status="fail",
        detail="Neither deno nor node 20 or newer is on PATH, so YouTube extraction will fail.",
        fix="Install deno (https://deno.com) or node 20 or newer, then open a new terminal.",
    )


def _check_program(name: str, version_args: list[str], fix: str) -> DoctorCheck:
    path = shutil.which(name)
    if not path:
        return DoctorCheck(name=name, status="fail", detail=f"{name} is not on PATH.", fix=fix)
    try:
        line = run_first_line([path, *version_args])
    except ToolError as err:
        return DoctorCheck(name=name, status="fail", detail=f"{err}.", fix=fix)
    return DoctorCheck(name=name, status="ok", detail=line)


def _check_gpu() -> DoctorCheck:
    fix = "Install the NVIDIA driver, or accept slow speech-to-text on the CPU."
    path = shutil.which("nvidia-smi")
    if not path:
        return DoctorCheck(
            name="gpu",
            status="warn",
            detail="nvidia-smi is not on PATH: no NVIDIA GPU, so speech-to-text runs on the CPU.",
            fix=fix,
        )
    query = "--query-gpu=name,memory.total"
    try:
        line = run_first_line([path, query, "--format=csv,noheader"])
    except ToolError as err:
        return DoctorCheck(
            name="gpu", status="warn", detail=f"{err}; speech-to-text runs on the CPU.", fix=fix
        )
    name, _, memory = line.partition(",")
    return DoctorCheck(
        name="gpu", status="ok", detail=f"{name.strip()} with {memory.strip() or 'unknown'} memory."
    )


def _load_speech_to_text() -> str:
    """Import faster-whisper and load the CUDA libraries it needs; return its version."""
    from mindavatar.readers.audio.transcribe import make_cuda_libraries_findable

    make_cuda_libraries_findable()
    whisper = importlib.import_module("faster_whisper")
    ctranslate2 = importlib.import_module("ctranslate2")
    if ctranslate2.get_cuda_device_count() < 1:
        raise RuntimeError("CTranslate2 sees no CUDA device")
    importlib.import_module("faster_whisper.transcribe")
    return str(whisper.__version__)


def _check_speech_to_text() -> DoctorCheck:
    try:
        version = _load_speech_to_text()
    except Exception as err:
        return DoctorCheck(
            name="speech-to-text",
            status="warn",
            detail=f"faster-whisper cannot use the GPU: {err}.",
            fix="Run: uv sync. On Windows the CUDA 12 libraries come from the nvidia-cublas-cu12 "
            "and nvidia-cudnn-cu12 packages; also check the NVIDIA driver (see the gpu check).",
        )
    return DoctorCheck(
        name="speech-to-text", status="ok", detail=f"faster-whisper {version} can use the GPU."
    )


def _check_library(settings: Settings) -> DoctorCheck:
    if (settings.library_dir / LIBRARY_MARKER).is_file():
        return DoctorCheck(
            name="library", status="ok", detail=f"Library found at {settings.library_dir}."
        )
    return DoctorCheck(
        name="library",
        status="fail",
        detail=f"No library at {settings.library_dir}.",
        fix="Run: uv run mindavatar library init --path library",
    )


def _check_disk(settings: Settings) -> DoctorCheck:
    folder = settings.library_dir
    while not folder.exists() and folder != folder.parent:
        folder = folder.parent
    try:
        free_gb = _free_bytes(folder) / _GB
    except OSError as err:
        return DoctorCheck(
            name="disk", status="warn", detail=f"Free space of {folder} is unknown: {err}."
        )
    detail = f"{free_gb:.1f} GB free on the drive of {folder}."
    if free_gb >= DISK_OK_GB:
        return DoctorCheck(name="disk", status="ok", detail=detail)
    status: Status = "warn" if free_gb >= DISK_WARN_GB else "fail"
    return DoctorCheck(
        name="disk",
        status=status,
        detail=detail,
        fix="Free disk space or point MINDAVATAR_LIBRARY to a bigger drive.",
    )


def _check_commit_hook() -> DoctorCheck:
    git = shutil.which("git")
    inside = False
    if git:
        try:
            inside = run_first_line([git, "rev-parse", "--is-inside-work-tree"]) == "true"
        except ToolError:
            inside = False
    if not inside:
        return DoctorCheck(
            name="commit-hook", status="ok", detail="not inside a git checkout, nothing to guard"
        )
    assert git
    try:
        hooks = run_first_line([git, "config", "core.hooksPath"])
    except ToolError:
        hooks = ""
    if hooks == "scripts/hooks":
        return DoctorCheck(
            name="commit-hook", status="ok", detail="core.hooksPath is scripts/hooks."
        )
    return DoctorCheck(
        name="commit-hook",
        status="warn",
        detail=f"core.hooksPath is {hooks or 'not set'}, so the commit guard is off.",
        fix="Run: uv run poe hooks",
    )


def run_doctor(settings: Settings, today: date | None = None) -> list[DoctorCheck]:
    return [
        _check_ytdlp(today or date.today()),
        _check_js_runtime(),
        _check_program("ffmpeg", ["-version"], "Install ffmpeg and put it on PATH."),
        _check_gpu(),
        _check_speech_to_text(),
        _check_program("git", ["--version"], "Install git and put it on PATH."),
        _check_library(settings),
        _check_disk(settings),
        _check_commit_hook(),
    ]
