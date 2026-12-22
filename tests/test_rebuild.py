import json
from pathlib import Path
from typing import Any

import pytest

from helpers import AVATAR, make_avatar, run
from index_helpers import FakeEmbedder
from mindavatar.core import rebuild_commands
from mindavatar.core.index import embedder as embedder_module
from mindavatar.core.rebuild_text import RECIPE_BATCH
from mindavatar.core.recipe import speaker_at
from mindavatar.core.settings import Settings
from mindavatar.readers.youtube import youtube_commands
from mindavatar.readers.youtube.client import (
    CaptionLine,
    CaptionTrack,
    NoCaptions,
    VideoUnavailable,
)
from quality_helpers import sentence

GOOD, SILENT, GONE, UNMARKED = "aaaaaaaaaa1", "bbbbbbbbbb2", "cccccccccc3", "dddddddddd4"


def test_midpoint_takes_the_last_range_that_started_and_has_not_ended() -> None:
    ranges: list[Any] = [(0.0, 10.0, "other"), (12.0, 20.0, "person"), (20.0, 30.0, "other")]
    assert speaker_at(ranges, 5.0) == "other"
    assert speaker_at(ranges, 10.0) == "other"  # the end itself still belongs to the range
    assert speaker_at(ranges, 11.0) == "unsure"  # between two ranges
    assert speaker_at(ranges, 12.0) == "person"
    assert speaker_at(ranges, 20.0) == "other"  # the later range wins where two touch
    assert speaker_at(ranges, 31.0) == "unsure"  # after the last range
    assert speaker_at(ranges, -1.0) == "unsure"  # before the first range
    assert speaker_at([], 3.0) == "unsure"


def track(video_id: str) -> CaptionTrack:
    lines = [
        CaptionLine(start_s=i * 10.0, end_s=i * 10.0 + 10, text=sentence(i, 20)) for i in range(12)
    ]
    return CaptionTrack(
        video_id=video_id, language="en", origin="manual", lines=lines, raw='{"events": []}'
    )


class FakeClient:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def captions(self, video_id: str) -> CaptionTrack:
        self.calls.append(video_id)
        if video_id == SILENT:
            raise NoCaptions("no captions")
        if video_id == GONE:
            raise VideoUnavailable("Video unavailable")
        return track(video_id)

    def __getattr__(self, name: str) -> Any:
        raise AssertionError(f"a rebuild never calls {name}")


def source(sid: str, kind: str = "youtube", day: int = 1) -> dict[str, Any]:
    url = (
        f"https://www.youtube.com/watch?v={sid.removeprefix('yt-')}"
        if kind == "youtube"
        else f"https://example.org/{sid}"
    )
    return {
        "id": sid,
        "kind": kind,
        "role": "own-words",
        "title": f"Ada Example talks with Bo Sample {sid}",
        "url": url,
        "date": f"2020-01-0{day}",
        "date_precision": "day",
        "publisher": "Bo Sample",
        "talk_kind": "interview",
        "duration_s": 120.0,
        "language": "en",
        "rights": "copyrighted",
    }


def write_recipe(settings: Settings) -> Path:
    root = settings.avatars_dir / AVATAR
    rows = [
        source(f"yt-{GOOD}", day=1),
        source(f"yt-{SILENT}", day=2),
        source(f"yt-{GONE}", day=3),
        source(f"yt-{UNMARKED}", day=4),
        source("written-2020-01-05", kind="article", day=5),
    ]
    text = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)
    (root / "sources.jsonl").write_text(text, encoding="utf-8", newline="\n")
    ranges = {
        "format_version": 0,
        "source_id": f"yt-{GOOD}",
        "ranges": [[0.0, 60.0, "other"], [60.0, 120.0, "person"]],
    }
    (root / "speakers.jsonl").write_text(json.dumps(ranges) + "\n", encoding="utf-8")
    return root


def no_page(url: str) -> str:
    raise OSError(f"no network in tests: {url}")


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeClient:
    client = FakeClient()
    monkeypatch.setattr(youtube_commands, "make_client", lambda: client)
    monkeypatch.setattr(embedder_module, "make_embedder", FakeEmbedder)
    monkeypatch.setattr(rebuild_commands, "fetch_page", no_page)
    return client


def library_files(settings: Settings) -> list[str]:
    folder = settings.library_dir / AVATAR
    if not folder.is_dir():
        return []
    return sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file())


def test_full_rebuild_marks_builds_and_leaves_the_recipe_as_it_came(fake: FakeClient) -> None:
    settings = make_avatar()
    root = write_recipe(settings)
    recipe_before = (root / "sources.jsonl").read_bytes()
    result, code = run("avatar rebuild", {"avatar_id": AVATAR})
    assert code == 0, result
    data = result.data
    assert data["sources_in_recipe"] == 5
    assert data["youtube"] == 4 and data["not_youtube"] == 1
    assert list(data["text_not_read"]) == ["written-2020-01-05"]  # its page could not be read
    assert data["registered"] == 5
    assert (data["fetched"], data["no_captions"], data["unavailable"]) == (2, 1, 1)
    assert data["marked"] == 1
    assert data["fetched_without_ranges"] == [f"yt-{UNMARKED}"]
    assert data["statements"] >= 1 and data["index_statements"] == data["statements"]
    assert data["recipe_files_restored"] == ["sources.jsonl"]  # the gone video was dropped
    assert (root / "sources.jsonl").read_bytes() == recipe_before
    assert result.verify is not None and result.verify.passed

    folder = settings.library_dir / AVATAR / "sources" / f"yt-{GOOD}"
    marks = json.loads((folder / "speakers.json").read_text(encoding="utf-8"))
    assert marks["batch_id"] == RECIPE_BATCH
    assert marks["share"]["person"] == pytest.approx(0.5)
    rows = [json.loads(x) for x in (folder / "transcript.jsonl").read_text("utf-8").splitlines()]
    assert {r["speaker"] for r in rows if r["end_s"] <= 60} == {"other"}
    assert {r["speaker"] for r in rows if r["start_s"] >= 60} == {"person"}
    statements = (settings.library_dir / AVATAR / "statements.jsonl").read_text("utf-8")
    assert all(json.loads(x)["start_s"] >= 60 for x in statements.splitlines())

    calls = len(fake.calls)
    result, code = run("avatar rebuild", {"avatar_id": AVATAR})
    assert code == 0 and len(fake.calls) == calls  # a second run fetches nothing again
    assert result.data["statements"] == data["statements"]


def test_a_library_that_already_holds_the_avatar_is_never_rebuilt(fake: FakeClient) -> None:
    settings = make_avatar()
    write_recipe(settings)
    folder = settings.library_dir / AVATAR / "sources" / f"yt-{GOOD}"
    folder.mkdir(parents=True)
    (folder / "transcript.jsonl").write_text("{}\n", encoding="utf-8")
    result, code = run("avatar rebuild", {"avatar_id": AVATAR})
    assert code != 0 and result.error is not None and "never writes over it" in result.error.message
    assert fake.calls == []


def test_dry_run_writes_nothing(fake: FakeClient) -> None:
    settings = make_avatar()
    write_recipe(settings)
    result, code = run("avatar rebuild", {"avatar_id": AVATAR}, dry_run=True)
    assert code == 0
    assert result.data["would_register"] == 5 and result.data["would_fetch"] == 5
    assert fake.calls == [] and library_files(settings) == []


def test_a_trial_stays_in_its_own_folder(fake: FakeClient) -> None:
    settings = make_avatar()
    root = write_recipe(settings)
    before = {p.name: p.read_bytes() for p in root.iterdir() if p.is_file()}
    result, code = run("avatar rebuild", {"avatar_id": AVATAR, "limit": 1})
    assert code == 0, result
    assert result.data["trial_folder"] and result.data["registered"] == 1
    assert fake.calls == [GOOD]
    assert all(f.startswith("_rebuild-trial-") for f in library_files(settings))
    assert result.data["statements"] >= 1
    assert {p.name: p.read_bytes() for p in root.iterdir() if p.is_file()} == before


def test_limit_below_one_is_refused(fake: FakeClient) -> None:
    make_avatar()
    _, code = run("avatar rebuild", {"avatar_id": AVATAR, "limit": 0})
    assert code != 0
