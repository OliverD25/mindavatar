"""Hard guard: fetched content must never be committed to this repo."""

import argparse
import subprocess
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

import yaml

MAX_BYTES = 1_000_000

EXTENSION_REASONS = {
    **dict.fromkeys(
        (".mp3", ".m4a", ".wav", ".opus", ".ogg", ".flac"),
        "audio file: keep it in the library, never in this repo",
    ),
    **dict.fromkeys(
        (".webm", ".mp4", ".mkv"),
        "video file: keep it in the library, never in this repo",
    ),
    **dict.fromkeys(
        (".vtt", ".srt"),
        "caption file: keep it in the library, never in this repo",
    ),
    **dict.fromkeys(
        (".epub", ".mobi", ".azw3"),
        "book file: keep it in the library, never in this repo",
    ),
    **dict.fromkeys(
        (".sqlite", ".sqlite3", ".db"),
        "database file: the search index belongs in the library, never in this repo",
    ),
}


@dataclass(frozen=True)
class Violation:
    path: str
    reason: str


def _is_public_domain(avatar_dir: Path) -> bool:
    try:
        data = yaml.safe_load((avatar_dir / "avatar.yaml").read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return False
    return isinstance(data, dict) and data.get("rights") == "public-domain"


def _reason(path: str, repo_root: Path) -> str | None:
    pure = PurePosixPath(path)
    parts = pure.parts
    in_fixtures = parts[:2] == ("tests", "fixtures")

    if parts[0] == "library":
        return "library file: the library is private and never goes into this repo"
    ext_reason = EXTENSION_REASONS.get(pure.suffix.lower())
    if ext_reason:
        return ext_reason
    if pure.name in ("transcript.jsonl", "meta.json") and "sources" in parts[:-1]:
        if not in_fixtures:
            return "fetched source file: keep it in the library, never in this repo"
    if pure.name == "statements.jsonl" and not in_fixtures:
        is_avatar_file = len(parts) == 3 and parts[0] == "avatars"
        if not (is_avatar_file and _is_public_domain(repo_root / "avatars" / parts[1])):
            return (
                "statements file: full texts are shared only for a public-domain avatar "
                "(avatar.yaml says rights: public-domain); otherwise keep it in the library"
            )
    file = repo_root / path
    if path != "uv.lock" and file.is_file() and file.stat().st_size > MAX_BYTES:
        return "file larger than 1 MB: large data belongs in the library, never in this repo"
    return None


def find_violations(paths: Iterable[str], repo_root: Path) -> list[Violation]:
    found = []
    for path in paths:
        reason = _reason(path, repo_root)
        if reason:
            found.append(Violation(path, reason))
    return found


def _git_lines(repo_root: Path, *args: str) -> list[str]:
    out = subprocess.run(
        ["git", "-c", "core.quotepath=off", *args],
        cwd=repo_root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    ).stdout
    return [line for line in out.splitlines() if line]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="repo_guard", description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--tracked", action="store_true", help="check all tracked files")
    mode.add_argument("--staged", action="store_true", help="check files staged for commit")
    args = parser.parse_args(argv)

    top = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True, check=True
    ).stdout.strip()
    root = Path(top)
    if args.tracked:
        paths = _git_lines(root, "ls-files")
    else:
        paths = _git_lines(root, "diff", "--cached", "--name-only", "--diff-filter=ACMR")
    violations = find_violations(paths, root)
    for v in violations:
        print(f"{v.path}: {v.reason}")
    return 1 if violations else 0


if __name__ == "__main__":
    sys.exit(main())
