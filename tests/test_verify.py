import json
import shutil
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from mindavatar.core.describe import default_registry
from mindavatar.core.settings import Settings
from mindavatar.core.verify import MAX_QUOTED_CHARS_PER_SOURCE, verify_avatar
from mindavatar.core.verify_report import VerifyReport
from mindavatar.doors.cli import app

FIXTURES = Path(__file__).parent / "fixtures"
ID = "ada-example"


@pytest.fixture
def work(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Settings:
    avatars, library = tmp_path / "avatars", tmp_path / "library"
    shutil.copytree(FIXTURES / "avatars", avatars)
    shutil.copytree(FIXTURES / "library", library)
    monkeypatch.setenv("MINDAVATAR_AVATARS", str(avatars))
    monkeypatch.setenv("MINDAVATAR_LIBRARY", str(library))
    return Settings(library_dir=library, avatars_dir=avatars)


def _failed(report: VerifyReport) -> dict[str, str]:
    return {c.name: c.message for c in report.failed}


def _edit(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new), encoding="utf-8", newline="\n")


def test_fixture_passes_with_no_failures() -> None:
    settings = Settings(library_dir=FIXTURES / "library", avatars_dir=FIXTURES / "avatars")
    report = verify_avatar(ID, settings)
    assert report.passed
    assert [c.status for c in report.checks].count("fail") == 0
    assert all(c.status == "pass" for c in report.checks)


def test_quote_with_missing_source(work: Settings) -> None:
    _edit(
        work.avatars_dir / ID / "quotes.jsonl",
        '"source_id": "art-slow-work"',
        '"source_id": "nope"',
    )
    failed = _failed(verify_avatar(ID, work))
    assert "unknown source 'nope'" in failed["quote-sources-exist"]
    assert "quotes.jsonl:2" in failed["quote-sources-exist"]


def test_quote_from_about_source(work: Settings) -> None:
    _edit(
        work.avatars_dir / ID / "quotes.jsonl",
        '"source_id": "art-slow-work"',
        '"source_id": "about-ada-profile"',
    )
    failed = _failed(verify_avatar(ID, work))
    assert "role 'about'" in failed["quote-sources-own-words"]


def test_map_citation_to_unknown_source(work: Settings) -> None:
    _edit(work.avatars_dir / ID / "map" / "style.md", "[src:art-slow-work]", "[src:ghost]")
    failed = _failed(verify_avatar(ID, work))
    assert "style.md:3" in failed["map-citations-exist"]
    assert "'ghost'" in failed["map-citations-exist"]


def test_wrong_label(work: Settings) -> None:
    _edit(work.avatars_dir / ID / "avatar.yaml", "Not approved by them.", "Approved.")
    failed = _failed(verify_avatar(ID, work))
    assert "label" in failed["label-is-fixed"]
    assert "avatar.yaml" in failed["label-is-fixed"]


def test_statements_in_shared_part_of_recipe_avatar(work: Settings) -> None:
    shutil.copy(work.library_dir / ID / "statements.jsonl", work.avatars_dir / ID)
    failed = _failed(verify_avatar(ID, work))
    assert "public-domain" in failed["statements-only-public-domain"]


def test_quotes_over_the_character_limit(work: Settings) -> None:
    line = {
        "id": "q-big",
        "source_id": "yt-aB3dE5fG7hI",
        "date": "2024-03-05",
        "text": "x" * 300,
        "topics": [],
    }
    with (work.avatars_dir / ID / "quotes.jsonl").open("a", encoding="utf-8", newline="\n") as f:
        for n in range(5):
            f.write(json.dumps({**line, "id": f"q-big-{n}"}) + "\n")
    failed = _failed(verify_avatar(ID, work))
    assert str(MAX_QUOTED_CHARS_PER_SOURCE) in failed["copyrighted-quote-limit"]
    assert "yt-aB3dE5fG7hI" in failed["copyrighted-quote-limit"]


def test_quote_not_in_any_statement(work: Settings) -> None:
    _edit(
        work.avatars_dir / ID / "quotes.jsonl",
        "Slow is how I check my work.",
        "Slow is how I check.",
    )
    failed = _failed(verify_avatar(ID, work))
    assert "q-002" in failed["quotes-in-statements"]


def test_quote_match_ignores_whitespace(work: Settings) -> None:
    _edit(
        work.avatars_dir / ID / "quotes.jsonl",
        "Slow is how I check my work.",
        "Slow is  how I\\ncheck my work.",
    )
    assert verify_avatar(ID, work).passed


def test_folder_name_differs_from_id(work: Settings) -> None:
    _edit(work.avatars_dir / ID / "avatar.yaml", "id: ada-example", "id: ada-other")
    failed = _failed(verify_avatar(ID, work))
    assert "'ada-other'" in failed["folder-matches-id"]


def test_source_url_and_counts(work: Settings) -> None:
    _edit(
        work.avatars_dir / ID / "sources.jsonl", "https://example.org/articles/slow-work", "ftp://x"
    )
    _edit(work.avatars_dir / ID / "avatar.yaml", "sources: 3", "sources: 9")
    failed = _failed(verify_avatar(ID, work))
    assert "http" in failed["source-urls"]
    assert "counts.sources is 9" in failed["counts-match"]


def test_local_part_problems(work: Settings) -> None:
    local = work.library_dir / ID
    shutil.move(local / "sources" / "art-slow-work", local / "sources" / "other-folder")
    _edit(
        local / "statements.jsonl",
        '"source_id": "yt-aB3dE5fG7hI", "date": "2024-03-05", "start_s": 1500',
        '"source_id": "gone", "date": "2024-03-05", "start_s": 1500',
    )
    failed = _failed(verify_avatar(ID, work))
    assert "other-folder" in failed["local-folders-match-meta"]
    assert "statements.jsonl:5" in failed["local-statements-sources"]


def test_no_local_part_is_skipped_not_failed(work: Settings) -> None:
    shutil.rmtree(work.library_dir / ID)
    report = verify_avatar(ID, work)
    assert report.passed
    skipped = {c.name for c in report.checks if c.status == "skipped"}
    assert skipped == {
        "local-loads",
        "local-folders-match-meta",
        "local-statements-sources",
        "quotes-in-statements",
    }


def test_unloadable_shared_part_fails_once_and_skips_the_rest(work: Settings) -> None:
    (work.avatars_dir / ID / "quotes.jsonl").write_text("{bad", encoding="utf-8")
    report = verify_avatar(ID, work)
    assert "shared-loads" in _failed(report)
    assert "quotes.jsonl:1" in _failed(report)["shared-loads"]
    assert {c.status for c in report.checks if c.name == "quote-sources-exist"} == {"skipped"}


def _cli(*args: str) -> tuple[int, dict[str, Any]]:
    result = CliRunner().invoke(app, [*args, "--json"])
    return result.exit_code, json.loads(result.output)


def test_cli_verify_passes_for_a_good_copy(work: Settings) -> None:
    code, payload = _cli("avatar", "verify", "--avatar-id", ID)
    assert code == 0
    assert payload["ok"] is True
    assert payload["verify"]["passed"] is True
    assert payload["verify"]["checks"] == len(payload["data"])


def test_cli_verify_refuses_a_broken_copy_and_keeps_the_checks(work: Settings) -> None:
    _edit(work.avatars_dir / ID / "map" / "style.md", "[src:art-slow-work]", "[src:ghost]")
    code, payload = _cli("avatar", "verify", "--avatar-id", ID)
    assert code == 2
    assert payload["ok"] is False
    assert payload["verify"]["passed"] is False
    statuses = {c["name"]: c["status"] for c in payload["data"]}
    assert statuses["map-citations-exist"] == "fail"
    assert statuses["shared-loads"] == "pass"


def test_cli_verify_unknown_avatar_is_refused_with_a_hint(work: Settings) -> None:
    code, payload = _cli("avatar", "verify", "--avatar-id", "nobody")
    assert code == 2
    assert payload["error"]["hint"]


def test_avatar_commands_are_in_the_registry() -> None:
    names = {c.name for c in default_registry().all()}
    assert {"avatar list", "avatar verify"} <= names


def test_list_shows_the_fixture_and_survives_a_broken_folder(work: Settings) -> None:
    broken = work.avatars_dir / "broken"
    broken.mkdir()
    code, payload = _cli("avatar", "list")
    assert code == 0
    entries = {e["id"]: e for e in payload["data"]}
    ada = entries[ID]
    assert (ada["name"], ada["rights"], ada["sources"], ada["quotes"]) == (
        "Ada Example",
        "recipe",
        3,
        3,
    )
    assert ada["has_score"] is False
    assert ada["local_part"] is True
    assert "error" in entries["broken"]
