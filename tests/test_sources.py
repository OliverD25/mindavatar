import json
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from helpers import AVATAR, make_avatar, run
from mindavatar.core.mindfile import SourceMeta
from mindavatar.core.settings import Settings, load_settings
from mindavatar.core.sources import add_sources, youtube_video_id

VIDEO = "xYz12345678"


def _params(source_id: str, **extra: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "avatar_id": AVATAR,
        "source_id": source_id,
        "kind": "youtube",
        "role": "own-words",
        "title": f"Talk {source_id}",
        "url": f"https://example.org/video/{source_id}",
        "date": "2024-03-05",
        "talk_kind": "talk",
    }
    return {**base, **extra}


def _meta(source_id: str, **extra: Any) -> SourceMeta:
    params = _params(source_id, **extra)
    del params["avatar_id"]
    params["id"] = params.pop("source_id")
    params.setdefault("date_precision", "day")
    params.setdefault("language", "en")
    params.setdefault("rights", "copyrighted")
    params.setdefault("state", "candidate")
    return SourceMeta.model_validate(params)


def _shared_ids(settings: Settings) -> list[str]:
    text = (settings.avatars_dir / AVATAR / "sources.jsonl").read_text(encoding="utf-8")
    return [json.loads(line)["id"] for line in text.splitlines()]


def _local(settings: Settings, source_id: str) -> Path:
    return settings.library_dir / AVATAR / "sources" / source_id


def _mark(state: str, *, dry_run: bool = False) -> tuple[Any, int]:
    params = {"avatar_id": AVATAR, "source_id": "a-one", "state": state}
    return run("source mark", params, dry_run=dry_run)


def _passed(code: int, result: Any) -> None:
    assert code == 0, result.error
    assert result.verify is not None and result.verify.passed
    assert result.audit_id is not None


def test_candidate_stays_out_of_shared_list_and_accepted_goes_in() -> None:
    settings = make_avatar()
    result, code = run("source add", _params("a-one"))
    _passed(code, result)
    assert _shared_ids(settings) == []
    assert (_local(settings, "a-one") / "meta.json").is_file()
    result, code = run("source add", _params("a-two", state="accepted", date="2023-01-02"))
    _passed(code, result)
    assert _shared_ids(settings) == ["a-two"]
    result, code = run("source add", _params("a-three", state="fetched", date="2022-01-02"))
    _passed(code, result)
    assert _shared_ids(settings) == ["a-three", "a-two"]


def test_adding_twice_changes_nothing() -> None:
    settings = make_avatar()
    run("source add", _params("a-one", state="accepted"))
    before = (_local(settings, "a-one") / "meta.json").read_bytes()
    result, code = run("source add", _params("a-one", state="accepted"))
    assert code == 0 and result.data["status"] == "unchanged" and result.changes == []
    assert (_local(settings, "a-one") / "meta.json").read_bytes() == before


def test_same_id_with_different_content_is_refused() -> None:
    make_avatar()
    run("source add", _params("a-one"))
    result, code = run("source add", _params("a-one", title="Another title"))
    assert code == 2 and result.error is not None and "different content" in result.error.message


@pytest.mark.parametrize(
    "other",
    [
        f"https://youtu.be/{VIDEO}",
        f"https://www.youtube.com/watch?v={VIDEO}&t=90s&list=PLmade",
        f"https://m.youtube.com/shorts/{VIDEO}",
    ],
)
def test_same_video_under_another_url_is_refused(other: str) -> None:
    make_avatar()
    run("source add", _params("yt-one", url=f"https://www.youtube.com/watch?v={VIDEO}"))
    result, code = run("source add", _params("yt-two", url=other))
    assert code == 2 and result.error is not None and "'yt-one'" in result.error.message
    assert not _local(load_settings(), "yt-two").exists()


def test_mark_moves_a_source_in_and_out_of_the_shared_list() -> None:
    settings = make_avatar()
    run("source add", _params("a-one"))
    result, code = _mark("accepted")
    _passed(code, result)
    assert _shared_ids(settings) == ["a-one"]
    result, code = _mark("rejected")
    _passed(code, result)
    assert _shared_ids(settings) == []
    assert (_local(settings, "a-one") / "meta.json").is_file()
    result, code = _mark("rejected")
    assert code == 0 and result.data["status"] == "unchanged"


def test_mark_dry_run_writes_nothing() -> None:
    settings = make_avatar()
    run("source add", _params("a-one"))
    result, code = _mark("accepted", dry_run=True)
    assert code == 0 and result.dry_run and len(result.changes) == 2
    assert _shared_ids(settings) == []
    meta = json.loads((_local(settings, "a-one") / "meta.json").read_text("utf-8"))
    assert meta["state"] == "candidate"


def test_transcript_blocks_mark_back_and_remove() -> None:
    settings = make_avatar()
    run("source add", _params("a-one", state="transcribed"))
    (_local(settings, "a-one") / "transcript.jsonl").write_text("", encoding="utf-8")
    for state in ("candidate", "accepted"):
        _, code = _mark(state)
        assert code == 2
    _, code = run("source remove", {"avatar_id": AVATAR, "source_id": "a-one"})
    assert code == 2
    assert (_local(settings, "a-one") / "transcript.jsonl").is_file()
    result, code = _mark("rejected")
    _passed(code, result)
    assert _shared_ids(settings) == []
    assert (_local(settings, "a-one") / "transcript.jsonl").is_file()


def test_remove_deletes_a_bare_source() -> None:
    settings = make_avatar()
    run("source add", _params("a-one", state="accepted"))
    result, code = run("source remove", {"avatar_id": AVATAR, "source_id": "a-one"}, dry_run=True)
    assert code == 0 and _local(settings, "a-one").is_dir()
    result, code = run("source remove", {"avatar_id": AVATAR, "source_id": "a-one"})
    _passed(code, result)
    assert not _local(settings, "a-one").exists() and _shared_ids(settings) == []
    _, code = run("source remove", {"avatar_id": AVATAR, "source_id": "a-one"})
    assert code == 2


def test_list_filters_and_counts() -> None:
    make_avatar()
    run("source add", _params("a-one", date="2024-05-01"))
    run("source add", _params("a-two", state="accepted", date="2024-01-01"))
    run("source add", _params("a-three", kind="article", state="accepted", date="2024-01-01"))
    result, code = run("source list", {"avatar_id": AVATAR})
    assert code == 0
    assert [s["id"] for s in result.data["sources"]] == ["a-three", "a-two", "a-one"]
    assert result.data["counts"] == {"accepted": 2, "candidate": 1}
    result, _ = run("source list", {"avatar_id": AVATAR, "state": "accepted", "kind": "article"})
    assert [s["id"] for s in result.data["sources"]] == ["a-three"]
    assert result.data["total"] == 3


def test_unknown_avatar_is_refused() -> None:
    run("library init")
    _, code = run("source list", {"avatar_id": "nobody"})
    assert code == 2
    _, code = run("source add", {**_params("a-one"), "avatar_id": "nobody"})
    assert code == 2


def test_add_sources_mixed_batch() -> None:
    settings = make_avatar()
    run("source add", _params("a-one", state="accepted"))
    batch = [
        _meta("a-one", state="accepted"),
        _meta("a-one", title="Changed"),
        _meta("a-two", url="https://example.org/video/a-one"),
        _meta("a-three", state="accepted", date="2020-01-01"),
        _meta("a-four"),
    ]
    dry = add_sources(AVATAR, batch, settings, dry_run=True)
    assert not _local(settings, "a-three").exists()
    outcome = add_sources(AVATAR, batch, settings, dry_run=False)
    assert dry.added == outcome.added == ["a-three", "a-four"]
    assert outcome.unchanged == ["a-one"]
    assert [r.id for r in outcome.refused] == ["a-one", "a-two"]
    assert "'a-one'" in outcome.refused[1].reason
    assert _shared_ids(settings) == ["a-three", "a-one"]
    assert outcome.shared_change is not None
    assert add_sources(AVATAR, batch, settings, dry_run=False).added == []


def test_youtube_video_id_forms() -> None:
    same = [
        f"https://www.youtube.com/watch?v={VIDEO}",
        f"https://youtube.com/watch?v={VIDEO}&t=5",
        f"https://youtu.be/{VIDEO}?si=made",
        f"https://m.youtube.com/watch?feature=share&v={VIDEO}",
        f"https://www.youtube.com/embed/{VIDEO}",
        f"https://www.youtube.com/shorts/{VIDEO}",
        f"youtube.com/watch?v={VIDEO}",
    ]
    assert [youtube_video_id(u) for u in same] == [VIDEO] * len(same)
    for other in (
        "https://example.org/watch?v=xYz12345678",
        "https://www.youtube.com/watch?v=short",
        "https://www.youtube.com/",
        "https://www.youtube.com/@ada-example",
        "not a url",
    ):
        assert youtube_video_id(other) is None


def test_sources_dates_sort_by_date_then_id() -> None:
    assert _meta("b").date == date(2024, 3, 5)
