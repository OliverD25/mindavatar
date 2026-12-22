import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import yaml
from typer.testing import CliRunner

from helpers import AVATAR, make_avatar, run
from mindavatar.core.audit import read_audit
from mindavatar.core.settings import Settings
from mindavatar.doors.cli import app
from mindavatar.readers.youtube import youtube_commands
from mindavatar.readers.youtube.client import (
    CaptionTrack,
    ClientError,
    RateLimited,
    SearchHit,
    VideoDetails,
    VideoUnavailable,
    YtDlpClient,
)
from mindavatar.readers.youtube.find import find_candidates, read_candidates
from mindavatar.readers.youtube.plan import find_dir, load_plan, plan_path

NOW = datetime(2026, 12, 15, 10, 0, 0, tzinfo=UTC)
QUERIES = ["Ada Example interview", "Ada Example keynote", "Ada Example talk"]
V1, V2, V3, V4 = "aaaaaaaaaa1", "bbbbbbbbbb2", "cccccccccc3", "dddddddddd4"


class FakeYouTubeClient:
    def __init__(self) -> None:
        self.hits: dict[str, list[SearchHit]] = {}
        self.errors: dict[str, Exception] = {}
        self.search_calls: list[tuple[str, bool]] = []
        self.details_calls: list[str] = []
        self.rate_limit_on_details_call: int | None = None
        self.unavailable: set[str] = set()

    def search(self, query: str, limit: int, by_date: bool) -> list[SearchHit]:
        self.search_calls.append((query, by_date))
        if query in self.errors:
            raise self.errors[query]
        return self.hits.get(query, [])

    def channel_search(self, channel_url: str, query: str, limit: int) -> list[SearchHit]:
        self.search_calls.append((f"{channel_url}|{query}", False))
        return []

    def playlist(self, url: str, limit: int) -> list[SearchHit]:
        self.search_calls.append((url, False))
        return []

    def captions(self, video_id: str) -> CaptionTrack:
        raise ClientError("not used by the finder")

    def download_audio(self, video_id: str, dest_dir: Path) -> Path:
        raise ClientError("not used by the finder")

    def details(self, video_id: str) -> VideoDetails:
        self.details_calls.append(video_id)
        if self.rate_limit_on_details_call == len(self.details_calls):
            raise RateLimited("HTTP Error 429")
        if video_id in self.unavailable:
            raise VideoUnavailable("Private video")
        return VideoDetails(
            video_id=video_id,
            url=f"https://www.youtube.com/watch?v={video_id}",
            title=f"Talk {video_id}",
            upload_date={V1: "2020-05-01", V2: "2019-01-02", V3: "2021-07-08"}.get(video_id),
            duration_s=1800.0,
            auto_caption_languages=["en"],
        )


def hit(video_id: str) -> SearchHit:
    return SearchHit(video_id=video_id, title=f"Talk {video_id}", channel="Made Up", duration_s=60)


def make_fake() -> FakeYouTubeClient:
    fake = FakeYouTubeClient()
    fake.hits = {
        QUERIES[0]: [hit(V1), hit(V2)],
        QUERIES[1]: [hit(V1), hit(V3)],
        QUERIES[2]: [hit(V1)],
    }
    return fake


def setup(tmp_path: Path) -> Settings:
    settings = make_avatar()
    plan: dict[str, Any] = {
        "name": "Ada Example",
        "queries": ["{name} interview", "{name} keynote", "{name} talk"],
    }
    plan |= {"year_queries": False, "first_year": 2020, "last_year": 2026}
    path = plan_path(settings, AVATAR)
    path.parent.mkdir(parents=True)
    path.write_text(yaml.safe_dump(plan), encoding="utf-8", newline="\n")
    return settings


def find(
    settings: Settings, client: FakeYouTubeClient, *, now: datetime = NOW, **kwargs: Any
) -> Any:
    options: dict[str, Any] = {
        "limit": None,
        "new_only": False,
        "with_details": True,
        "dry_run": False,
    }
    return find_candidates(AVATAR, settings, client, now=now, **(options | kwargs))


def snapshot(folder: Path) -> dict[str, bytes]:
    return {
        p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*") if p.is_file()
    }


def test_default_plan_from_the_avatar_name_and_never_overwritten(tmp_path: Path) -> None:
    settings = make_avatar()
    plan = load_plan(settings, AVATAR, NOW, create=True)
    assert plan.name == "Ada Example" and "{name} interview" in plan.queries
    assert (plan.first_year, plan.last_year, plan.max_per_query) == (2007, 2026, 100)
    assert plan.year_queries and plan.channels == [] and plan.playlists == []
    path = plan_path(settings, AVATAR)
    path.write_text(path.read_text(encoding="utf-8") + "# mine\n", encoding="utf-8", newline="\n")
    before = path.read_bytes()
    load_plan(settings, AVATAR, NOW, create=True)
    assert path.read_bytes() == before


def test_one_video_found_by_three_queries_is_one_candidate(tmp_path: Path) -> None:
    settings = setup(tmp_path)
    find(settings, make_fake(), with_details=False)
    found = read_candidates(find_dir(settings, AVATAR) / "candidates.jsonl")
    assert sorted(found) == [V1, V2, V3]
    assert found[V1].found_by == QUERIES
    assert found[V1].details_fetched_at is None and found[V1].upload_date is None


def test_full_run_writes_searches_candidates_and_log(tmp_path: Path) -> None:
    settings = setup(tmp_path)
    outcome = find(settings, make_fake())
    folder = find_dir(settings, AVATAR)
    assert len(list((folder / "searches").glob("*.json"))) == 3
    lines = (folder / "candidates.jsonl").read_text(encoding="utf-8").splitlines()
    rows = [json.loads(line) for line in lines]
    assert [r["video_id"] for r in rows] == [V2, V1, V3]
    assert all(r["details_fetched_at"] and r["unavailable_reason"] is None for r in rows)
    [log] = [json.loads(x) for x in (folder / "find-log.jsonl").read_text("utf-8").splitlines()]
    assert (log["searches_run"], log["new_ids"], log["details_fetched"]) == (3, 3, 3)
    assert log["stopped"] == "finished"
    assert outcome.candidates_total == 3 and not outcome.stopped_early
    assert b"\r" not in (folder / "candidates.jsonl").read_bytes()


def test_second_full_run_makes_no_requests(tmp_path: Path) -> None:
    settings = setup(tmp_path)
    find(settings, make_fake())
    second = make_fake()
    outcome = find(settings, second)
    assert second.search_calls == [] and second.details_calls == []
    assert outcome.searches_skipped == 3 and outcome.searches_run == 0


def test_no_searches_fetches_only_missing_details(tmp_path: Path) -> None:
    settings = setup(tmp_path)
    find(settings, make_fake(), with_details=False)
    second = make_fake()
    outcome = find(settings, second, new_only=True, run_searches=False)
    assert second.search_calls == []
    assert sorted(second.details_calls) == [V1, V2, V3]
    assert outcome.searches_run == 0 and outcome.new_ids == 0


def test_rate_limit_keeps_progress_refuses_and_the_next_run_continues(tmp_path: Path) -> None:
    settings = setup(tmp_path)
    fake = make_fake()
    fake.rate_limit_on_details_call = 3
    result, code = run_with(fake, {"avatar_id": AVATAR})
    assert code == 2 and result.error is not None
    assert result.error.message == (
        "YouTube asked us to slow down. Nothing is lost; run the same command again later."
    )
    found = read_candidates(find_dir(settings, AVATAR) / "candidates.jsonl")
    assert len([c for c in found.values() if c.details_fetched_at]) == 2
    assert result.data["stopped_early"] is True
    again = make_fake()
    result, code = run_with(again, {"avatar_id": AVATAR})
    assert code == 0, result.error
    assert again.search_calls == [] and again.details_calls == [V3]
    assert result.data["with_details"] == 3


def test_unavailable_video_is_noted_and_the_run_goes_on(tmp_path: Path) -> None:
    settings = setup(tmp_path)
    fake = make_fake()
    fake.unavailable = {V2}
    outcome = find(settings, fake)
    found = read_candidates(find_dir(settings, AVATAR) / "candidates.jsonl")
    assert found[V2].unavailable_reason == "Private video"
    assert found[V2].details_fetched_at is None
    assert found[V1].details_fetched_at and found[V3].details_fetched_at
    assert outcome.unavailable == 1
    again = make_fake()
    find(settings, again)
    assert again.details_calls == []


def test_three_failed_searches_in_a_row_stop_the_run(tmp_path: Path) -> None:
    settings = setup(tmp_path)
    fake = make_fake()
    fake.errors = {q: ClientError("boom") for q in QUERIES}
    outcome = find(settings, fake)
    assert outcome.stop_reason == "errors" and len(outcome.errors) == 3


def test_new_only_adds_only_unseen_ids(tmp_path: Path) -> None:
    settings = setup(tmp_path)
    find(settings, make_fake())
    fake = make_fake()
    fake.hits[QUERIES[0]] = [hit(V1), hit(V4)]
    outcome = find(settings, fake, new_only=True)
    assert [c[1] for c in fake.search_calls] == [True, True, True]
    assert outcome.new_ids == 1 and fake.details_calls == [V4]
    found = read_candidates(find_dir(settings, AVATAR) / "candidates.jsonl")
    assert sorted(found) == [V1, V2, V3, V4]
    assert found[V1].found_by == QUERIES


def test_trial_writes_only_under_trial_and_leaves_the_full_result(tmp_path: Path) -> None:
    settings = setup(tmp_path)
    find(settings, make_fake())
    folder = find_dir(settings, AVATAR)
    before = snapshot(folder)
    fake = make_fake()
    outcome = find(settings, fake, limit=2, now=datetime(2026, 12, 16, 9, 8, 7, tzinfo=UTC))
    assert len(fake.search_calls) == 2 and len(fake.details_calls) == 2
    after = snapshot(folder)
    trial = {k: v for k, v in after.items() if k.startswith("_trial-20261216-090807/")}
    assert {k: v for k, v in after.items() if k not in trial} == before
    assert "_trial-20261216-090807/candidates.jsonl" in trial
    assert "_trial-20261216-090807/find-log.jsonl" in trial
    assert outcome.candidates_total == 3 and outcome.with_details == 2


def test_trial_with_no_plan_file_does_not_create_one(tmp_path: Path) -> None:
    settings = make_avatar()
    find(settings, FakeYouTubeClient(), limit=1, with_details=False)
    assert not plan_path(settings, AVATAR).exists()


def test_dry_run_makes_no_call_and_writes_nothing(tmp_path: Path) -> None:
    settings = setup(tmp_path)
    fake = make_fake()
    before = snapshot(settings.library_dir)
    result, code = run_with(fake, {"avatar_id": AVATAR}, dry_run=True)
    assert code == 0 and result.dry_run and result.audit_id is None
    assert fake.search_calls == [] and fake.details_calls == []
    assert result.data["would_run"] == QUERIES
    assert snapshot(settings.library_dir) == before


def run_with(
    fake: FakeYouTubeClient, params: dict[str, Any], *, dry_run: bool = False
) -> tuple[Any, int]:
    original = youtube_commands.make_client
    youtube_commands.make_client = lambda: fake
    try:
        return run("source find", params, dry_run=dry_run)
    finally:
        youtube_commands.make_client = original


def test_command_through_the_cli_with_json_and_an_audit_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = setup(tmp_path)
    monkeypatch.setattr(youtube_commands, "make_client", make_fake)
    result = CliRunner().invoke(app, ["source", "find", "--avatar-id", AVATAR, "--json"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["ok"] is True and payload["action"] == "source.find"
    assert payload["data"]["new_this_run"] == 3 and payload["data"]["with_details"] == 3
    assert payload["verify"] is None and payload["audit_id"]
    assert {c["id"] for c in payload["changes"]} >= {
        f"{AVATAR}/find/candidates.jsonl",
        f"{AVATAR}/find/find-log.jsonl",
    }
    month = datetime.now(UTC).strftime("%Y-%m")
    [record] = [r for r in read_audit(settings.library_dir, month) if r.action == "source.find"]
    assert record.ok and record.inputs["avatar_id"] == AVATAR


def test_source_find_is_described() -> None:
    result = CliRunner().invoke(app, ["describe", "--json"])
    names = [c["name"] for c in json.loads(result.output)["data"]]
    assert "source find" in names


@pytest.mark.skipif(os.environ.get("MINDAVATAR_LIVE") != "1", reason="needs the network")
def test_live_search_and_details() -> None:
    client = YtDlpClient()
    hits = client.search("NVIDIA keynote", 3, by_date=False)
    assert len(hits) == 3
    details = client.details(hits[0].video_id)
    assert details.title and details.duration_s


def test_automatic_captions_keep_only_the_original_language() -> None:
    from mindavatar.readers.youtube.client import _languages

    raw: dict[str, list[str]] = {"en-orig": [], "en": [], "fr": [], "de": []}
    assert _languages(raw, original_only=True) == ["en"]
    assert _languages({"fr": [], "de": []}, original_only=True) == ["de", "fr"]
    assert _languages({"en": [], "live_chat": []}, original_only=False) == ["en"]
