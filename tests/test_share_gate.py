import json
from pathlib import Path
from typing import Any

import pytest
import yaml

from helpers import AVATAR, make_avatar, run
from index_helpers import source
from mindavatar.core.settings import Settings
from mindavatar.core.share_gate import check_avatar

REPO_AVATARS = Path(__file__).resolve().parents[1] / "avatars"
TRANSCRIPT = "so what I always tell the team is that we start small " * 20
SCORE = {
    "format_version": 0,
    "date": "2026-12-16",
    "questions": 3,
    "score": 0.4,
    "method": "held-out questions",
    "build": "b1",
}


def record(title: str) -> dict[str, Any]:
    talk = source("aaaaaaaaaaa", title, "interview", "2022-05-01")
    return talk.model_dump(mode="json")


def jsonl(*rows: dict[str, Any]) -> str:
    return "".join(json.dumps(r) + "\n" for r in rows)


def complete() -> tuple[Settings, Path]:
    settings = make_avatar()
    root = settings.avatars_dir / AVATAR
    (root / "sources.jsonl").write_text(jsonl(record("Talk")), encoding="utf-8")
    (root / "score.json").write_text(json.dumps(SCORE), encoding="utf-8")
    (root / "map" / "beliefs.md").write_text(
        "# Beliefs\n\n2022-05-01 | interview | Start small. [src:aaaaaaaaaaa@5]\n",
        encoding="utf-8",
    )
    return settings, root


def quote(text: str, source_id: str = "aaaaaaaaaaa") -> dict[str, Any]:
    return {"id": "q1", "source_id": source_id, "date": "2022-05-01", "text": text}


def failed(settings: Settings) -> list[str]:
    return [c.name for c in check_avatar(AVATAR, settings).failed]


def test_complete_recipe_avatar_passes() -> None:
    settings, _ = complete()
    result, code = run("avatar check", {"avatar_id": AVATAR})
    assert code == 0 and result.verify is not None and result.verify.checks == 5
    assert all(c["status"] == "pass" for c in result.data)
    assert result.changes == []


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("transcript.jsonl", jsonl({"text": "hello"})),
        ("statements.jsonl", jsonl({"text": "hello"})),
        ("map/beliefs.md", f"# Beliefs\n\n{TRANSCRIPT}\n"),
        ("map/style.md", "# Style\n\n" + "a few plain words here\n" * 40),
        ("map/style.md", "x" * 301 + " [src:aaaaaaaaaaa]\n"),
        ("sources.jsonl", jsonl(record(TRANSCRIPT))),
        ("holdout.json", json.dumps({"source_ids": ["we start small and wait"]})),
        ("quotes.jsonl", jsonl(quote("word " * 51))),
        ("quotes.jsonl", jsonl(quote("a short line", "nowhere"))),
    ],
)
def test_full_text_is_refused(name: str, text: str) -> None:
    settings, root = complete()
    (root / name).write_text(text, encoding="utf-8")
    result, code = run("avatar check", {"avatar_id": AVATAR})
    assert code != 0 and result.error is not None
    assert failed(settings) == ["no-full-text"]


def edit_manifest(root: Path, **values: Any) -> None:
    path = root / "avatar.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8")) | values
    path.write_text(yaml.safe_dump(data), encoding="utf-8")


def test_each_missing_point_is_named() -> None:
    settings, root = complete()
    (root / "score.json").unlink()
    assert failed(settings) == ["fidelity-score"]
    (root / "score.json").write_text(json.dumps(SCORE | {"questions": 0}), encoding="utf-8")
    edit_manifest(root, label="Bo Sample says so", public_figure_note=" ")
    assert failed(settings) == ["fidelity-score", "label", "public-figure"]
    (root / "sources.jsonl").write_text("", encoding="utf-8")
    assert "source-list" in failed(settings)


def test_public_domain_allows_full_text_only_for_public_domain_sources() -> None:
    settings, root = complete()
    edit_manifest(root, rights="public-domain")
    (root / "statements.jsonl").write_text(jsonl({"text": TRANSCRIPT}), encoding="utf-8")
    assert failed(settings) == ["no-full-text"]
    old = record("Talk") | {"rights": "public-domain"}
    (root / "sources.jsonl").write_text(jsonl(old), encoding="utf-8")
    assert failed(settings) == []


def test_every_scored_or_unscored_avatar_in_the_repo_passes_the_rest() -> None:
    """A missing score is allowed here: an avatar may be in the repo before it is scored."""
    settings = Settings(library_dir=REPO_AVATARS.parent / "library", avatars_dir=REPO_AVATARS)
    for folder in sorted(p for p in REPO_AVATARS.iterdir() if p.is_dir()):
        checks = check_avatar(folder.name, settings).failed
        if not (folder / "score.json").exists():
            checks = [c for c in checks if c.name != "fidelity-score"]
        assert checks == [], folder.name
