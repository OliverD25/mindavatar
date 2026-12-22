from pathlib import Path

import pytest

from mindavatar.core.settings import LIBRARY_MARKER, load_settings


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    fake = tmp_path / "home"
    fake.mkdir()
    monkeypatch.setattr(Path, "home", lambda: fake)
    return fake


def test_env_wins(tmp_path: Path, home: Path) -> None:
    env = {"MINDAVATAR_LIBRARY": str(tmp_path / "lib"), "MINDAVATAR_AVATARS": str(tmp_path / "av")}
    settings = load_settings(cwd=tmp_path, env=env)
    assert settings.library_dir == tmp_path / "lib"
    assert settings.avatars_dir == tmp_path / "av"


def test_found_from_a_parent(tmp_path: Path, home: Path) -> None:
    root = tmp_path / "proj"
    (root / "library").mkdir(parents=True)
    (root / "library" / LIBRARY_MARKER).write_text("0\n")
    (root / "pyproject.toml").write_text('[project]\nname = "mindavatar"\n')
    deep = root / "a" / "b"
    deep.mkdir(parents=True)
    settings = load_settings(cwd=deep, env={})
    assert settings.library_dir == (root / "library").resolve()
    assert settings.avatars_dir == (root / "avatars").resolve()


def test_other_project_name_and_missing_marker_do_not_match(tmp_path: Path, home: Path) -> None:
    (tmp_path / "library").mkdir()
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "other"\n')
    settings = load_settings(cwd=tmp_path, env={})
    assert settings.library_dir == home / ".mindavatar" / "library"
    assert settings.avatars_dir == home / ".mindavatar" / "avatars"


def test_home_fallback(tmp_path: Path, home: Path) -> None:
    settings = load_settings(cwd=tmp_path, env={})
    assert settings.library_dir == home / ".mindavatar" / "library"
    assert settings.avatars_dir == home / ".mindavatar" / "avatars"
