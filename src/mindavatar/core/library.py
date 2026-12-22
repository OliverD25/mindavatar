import subprocess
from pathlib import Path

from pydantic import BaseModel

from mindavatar.core.audit import AUDIT_FOLDER
from mindavatar.core.commands import CommandFailed, CommandRefused
from mindavatar.core.settings import LIBRARY_MARKER

FORMAT_VERSION = "0"

GITIGNORE = """_audio/
*.mp3
*.m4a
*.wav
*.opus
*.webm
*.mp4
*.sqlite*
"""

README = "Private library of MindAvatar. Fetched texts. Never publish.\n"

_FALLBACK_IDENTITY = ["-c", "user.name=MindAvatar", "-c", "user.email=mindavatar@localhost"]


class LibraryStatus(BaseModel):
    path: str
    exists: bool
    is_library: bool
    git_clean: bool | None
    changed_files: int | None
    audit_uncommitted: bool | None
    remote_url: str | None
    ahead: int | None
    avatar_folders: int


class InitOutcome(BaseModel):
    path: str
    created: list[str]
    already_existed: bool


def _git(path: Path, *args: str) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            ["git", *args],
            cwd=path,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
    except FileNotFoundError as err:
        raise CommandFailed("git is not installed or not on PATH", hint="Install git.") from err


def _git_ok(path: Path, *args: str) -> str:
    done = _git(path, *args)
    if done.returncode != 0:
        raise CommandFailed(f"git {args[0]} failed: {done.stderr.strip()}")
    return done.stdout


def _files() -> dict[str, str]:
    return {
        LIBRARY_MARKER: FORMAT_VERSION + "\n",
        ".gitignore": GITIGNORE,
        "README.md": README,
    }


def init_library(path: Path, dry_run: bool) -> InitOutcome:
    if (path / LIBRARY_MARKER).is_file():
        return InitOutcome(path=str(path), created=[], already_existed=True)
    if path.exists() and (not path.is_dir() or any(path.iterdir())):
        raise CommandRefused(
            f"{path} is not empty and is not a library",
            hint=f"Pick an empty folder, or one that has a {LIBRARY_MARKER} file.",
        )
    created = [*_files(), ".git"]
    if dry_run:
        return InitOutcome(path=str(path), created=created, already_existed=False)

    path.mkdir(parents=True, exist_ok=True)
    for name, text in _files().items():
        (path / name).write_text(text, encoding="utf-8", newline="\n")
    _git_ok(path, "init", "-b", "main")
    _git_ok(path, "add", "--", *_files())
    has_identity = bool(_git(path, "config", "user.email").stdout.strip())
    identity = [] if has_identity else _FALLBACK_IDENTITY
    _git_ok(path, *identity, "commit", "-m", "Start the library", "--no-gpg-sign")
    return InitOutcome(path=str(path), created=created, already_existed=False)


def library_status(path: Path) -> LibraryStatus:
    exists = path.is_dir()
    is_library = exists and (path / LIBRARY_MARKER).is_file()
    folders = 0
    if exists:
        folders = sum(1 for p in path.iterdir() if p.is_dir() and not p.name.startswith((".", "_")))
    status = LibraryStatus(
        path=str(path),
        exists=exists,
        is_library=is_library,
        git_clean=None,
        changed_files=None,
        audit_uncommitted=None,
        remote_url=None,
        ahead=None,
        avatar_folders=folders,
    )
    if not is_library or not (path / ".git").exists():
        return status

    lines = _git_ok(path, "status", "--porcelain").splitlines()
    audit_prefix = f"{AUDIT_FOLDER}/"
    audit = [line for line in lines if line[3:].strip('"').startswith(audit_prefix)]
    changed = len(lines) - len(audit)
    status.changed_files = changed
    status.audit_uncommitted = bool(audit)
    status.git_clean = changed == 0
    remote = _git(path, "remote", "get-url", "origin")
    if remote.returncode == 0:
        status.remote_url = remote.stdout.strip()
        ahead = _git(path, "rev-list", "--count", "@{upstream}..HEAD")
        if ahead.returncode == 0:
            status.ahead = int(ahead.stdout.strip())
    return status
