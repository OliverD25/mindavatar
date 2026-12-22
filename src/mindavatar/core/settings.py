import os
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

LIBRARY_MARKER = ".mindavatar-library"


@dataclass(frozen=True)
class Settings:
    library_dir: Path
    avatars_dir: Path


def _is_mindavatar_project(pyproject: Path) -> bool:
    try:
        data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return False
    return bool(data.get("project", {}).get("name") == "mindavatar")


def _find_library(start: Path) -> Path | None:
    for folder in (start, *start.parents):
        if (folder / "library" / LIBRARY_MARKER).is_file():
            return folder / "library"
    return None


def _find_avatars(start: Path) -> Path | None:
    for folder in (start, *start.parents):
        if _is_mindavatar_project(folder / "pyproject.toml"):
            return folder / "avatars"
    return None


def load_settings(cwd: Path | None = None, env: Mapping[str, str] | None = None) -> Settings:
    start = (cwd if cwd is not None else Path.cwd()).resolve()
    values = os.environ if env is None else env
    home = Path.home() / ".mindavatar"

    library = values.get("MINDAVATAR_LIBRARY")
    avatars = values.get("MINDAVATAR_AVATARS")
    return Settings(
        library_dir=Path(library) if library else (_find_library(start) or home / "library"),
        avatars_dir=Path(avatars) if avatars else (_find_avatars(start) or home / "avatars"),
    )
