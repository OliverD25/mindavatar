from typing import Any

import yaml

from helpers import AVATAR, make_avatar, run
from mindavatar.core.settings import Settings
from mindavatar.core.sources import record_fetch
from mindavatar.core.verify import verify_avatar


def _add(source_id: str, **extra: Any) -> dict[str, Any]:
    return {
        "avatar_id": AVATAR,
        "source_id": source_id,
        "kind": "youtube",
        "role": "own-words",
        "title": f"Talk {source_id}",
        "url": f"https://example.org/video/{source_id}",
        "date": "2024-03-05",
        "talk_kind": "talk",
        **extra,
    }


def _manifest(settings: Settings) -> dict[str, Any]:
    text = (settings.avatars_dir / AVATAR / "avatar.yaml").read_text(encoding="utf-8")
    data: dict[str, Any] = yaml.safe_load(text)
    return data


def _with_counts(settings: Settings, sources: int = 0) -> list[str]:
    path = settings.avatars_dir / AVATAR / "avatar.yaml"
    data = _manifest(settings)
    data["counts"] = {"sources": sources, "statements": 0}
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8", newline="\n")
    return list(data)


def _counts_ok(settings: Settings) -> None:
    report = verify_avatar(AVATAR, settings)
    assert report.passed, report
    shared = (settings.avatars_dir / AVATAR / "sources.jsonl").read_text(encoding="utf-8")
    assert _manifest(settings)["counts"]["sources"] == len(shared.splitlines())


def test_every_source_change_keeps_counts_true() -> None:
    settings = make_avatar()
    keys = _with_counts(settings)
    result, code = run("source add", _add("a-one", state="accepted"))
    assert code == 0, result.error
    assert [c.field for c in result.changes] == ["state", "sources.jsonl", "counts.sources"]
    _counts_ok(settings)
    assert _manifest(settings)["counts"] == {"sources": 1, "statements": 0}
    assert list(_manifest(settings)) == keys

    result, code = run("source add", _add("a-two", date="2023-01-01"))
    assert code == 0 and "counts.sources" not in [c.field for c in result.changes]

    result, code = run(
        "source mark", {"avatar_id": AVATAR, "source_id": "a-two", "state": "fetched"}
    )
    assert code == 0 and result.changes[-1].field == "counts.sources"
    assert _manifest(settings)["counts"]["sources"] == 2
    _counts_ok(settings)

    result, code = run(
        "source mark", {"avatar_id": AVATAR, "source_id": "a-two", "state": "rejected"}
    )
    assert code == 0, result.error
    _counts_ok(settings)

    result, code = run("source remove", {"avatar_id": AVATAR, "source_id": "a-two"})
    assert code == 0, result.error
    _counts_ok(settings)
    assert _manifest(settings)["counts"]["sources"] == 1


def test_dry_run_leaves_the_manifest_alone() -> None:
    settings = make_avatar()
    _with_counts(settings)
    before = (settings.avatars_dir / AVATAR / "avatar.yaml").read_bytes()
    result, code = run("source add", _add("a-one", state="accepted"), dry_run=True)
    assert code == 0 and result.changes[-1].field == "counts.sources"
    assert (settings.avatars_dir / AVATAR / "avatar.yaml").read_bytes() == before


def test_an_avatar_without_counts_gets_none() -> None:
    settings = make_avatar()
    result, code = run("source add", _add("a-one", state="accepted"))
    assert code == 0, result.error
    assert "counts" not in _manifest(settings)
    assert "counts.sources" not in [c.field for c in result.changes]


def test_record_fetch_keeps_counts_true() -> None:
    settings = make_avatar()
    _with_counts(settings)
    run("source add", _add("a-one"))
    record_fetch(AVATAR, "a-one", "fetched", "captions", None, settings)
    _counts_ok(settings)
    assert _manifest(settings)["counts"]["sources"] == 1
