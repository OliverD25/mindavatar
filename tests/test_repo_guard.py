import shutil
import subprocess
from pathlib import Path

import pytest

from mindavatar.core.repo_guard import find_violations, main

REPO_ROOT = Path(__file__).resolve().parent.parent


def bad(paths: list[str], root: Path) -> list[str]:
    return [v.path for v in find_violations(paths, root)]


def test_library_folder(tmp_path: Path) -> None:
    assert bad(["library/notes.txt", "docs/library/x.md"], tmp_path) == ["library/notes.txt"]


@pytest.mark.parametrize(
    "name", ["a.mp3", "a.M4A", "a.wav", "a.opus", "a.ogg", "a.flac", "a.webm", "a.mp4", "a.mkv"]
)
def test_media_extensions(name: str, tmp_path: Path) -> None:
    assert bad([f"docs/{name}", "docs/a.md"], tmp_path) == [f"docs/{name}"]


@pytest.mark.parametrize(
    "name", ["a.vtt", "a.srt", "a.epub", "a.mobi", "a.azw3", "a.sqlite", "a.sqlite3", "a.DB"]
)
def test_text_and_database_extensions(name: str, tmp_path: Path) -> None:
    assert bad([f"x/{name}", "x/a.py"], tmp_path) == [f"x/{name}"]


def test_reason_is_one_plain_sentence(tmp_path: Path) -> None:
    [v] = find_violations(["talk.mp3"], tmp_path)
    assert v.reason == "audio file: keep it in the library, never in this repo"


def test_source_files(tmp_path: Path) -> None:
    paths = [
        "avatars/x/sources/yt-1/transcript.jsonl",
        "avatars/x/sources/yt-1/meta.json",
        "tests/fixtures/avatars/x/sources/yt-1/transcript.jsonl",
        "avatars/x/meta.json",
        "avatars/x/sources/yt-1/notes.md",
    ]
    assert bad(paths, tmp_path) == paths[:2]


def test_statements_recipe_is_violation(tmp_path: Path) -> None:
    (tmp_path / "avatars" / "a").mkdir(parents=True)
    (tmp_path / "avatars" / "a" / "avatar.yaml").write_text("rights: recipe\n")
    assert bad(["avatars/a/statements.jsonl"], tmp_path) == ["avatars/a/statements.jsonl"]


def test_statements_without_manifest_is_violation(tmp_path: Path) -> None:
    assert bad(["avatars/a/statements.jsonl"], tmp_path) == ["avatars/a/statements.jsonl"]


def test_statements_public_domain_allowed(tmp_path: Path) -> None:
    (tmp_path / "avatars" / "a").mkdir(parents=True)
    (tmp_path / "avatars" / "a" / "avatar.yaml").write_text("id: a\nrights: public-domain\n")
    assert bad(["avatars/a/statements.jsonl"], tmp_path) == []
    assert bad(["avatars/a/deep/statements.jsonl", "statements.jsonl"], tmp_path) == [
        "avatars/a/deep/statements.jsonl",
        "statements.jsonl",
    ]


def test_statements_fixture_allowed(tmp_path: Path) -> None:
    assert bad(["tests/fixtures/a/statements.jsonl"], tmp_path) == []


def test_size_limit_and_uv_lock(tmp_path: Path) -> None:
    (tmp_path / "big.txt").write_bytes(b"x" * 1_000_001)
    (tmp_path / "ok.txt").write_bytes(b"x" * 1_000_000)
    (tmp_path / "uv.lock").write_bytes(b"x" * 1_500_000)
    assert bad(["big.txt", "ok.txt", "uv.lock", "missing.txt"], tmp_path) == ["big.txt"]


def test_main_exit_codes_in_temp_repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    if shutil.which("git") is None:
        pytest.skip("git is not available")
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    monkeypatch.chdir(tmp_path)
    (tmp_path / "ok.py").write_text("x = 1\n")
    subprocess.run(["git", "add", "ok.py"], cwd=tmp_path, check=True)
    assert main(["--staged"]) == 0
    (tmp_path / "talk.mp3").write_bytes(b"")
    subprocess.run(["git", "add", "talk.mp3"], cwd=tmp_path, check=True)
    assert main(["--staged"]) == 1


def test_tracked_files_of_this_repo_are_clean() -> None:
    if shutil.which("git") is None:
        pytest.skip("git is not available, so tracked files cannot be listed")
    out = subprocess.run(
        ["git", "ls-files"], cwd=REPO_ROOT, capture_output=True, text=True, encoding="utf-8"
    )
    if out.returncode != 0:
        pytest.skip("not inside a git checkout, so tracked files cannot be listed")
    violations = find_violations(out.stdout.splitlines(), REPO_ROOT)
    assert violations == [], "\n".join(f"{v.path}: {v.reason}" for v in violations)
