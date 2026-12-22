import json
import os
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from helpers import AVATAR, make_avatar, run
from mindavatar.core.audit import read_audit
from mindavatar.core.mindfile import SourceMeta, TranscriptPiece
from mindavatar.core.settings import Settings
from mindavatar.core.sources import add_sources
from mindavatar.core.verify import verify_avatar
from mindavatar.doors.cli import app
from mindavatar.readers.youtube import youtube_commands
from mindavatar.readers.youtube.captions import (
    FetchOutcome,
    fetch_captions,
    pieces_from_track,
)
from mindavatar.readers.youtube.client import (
    CaptionChoice,
    CaptionLine,
    CaptionTrack,
    CaptionWord,
    ClientError,
    NoCaptions,
    RateLimited,
    SearchHit,
    VideoDetails,
    VideoUnavailable,
    YtDlpClient,
    choose_caption,
    track_from_json3,
)

NOW = datetime(2026, 12, 15, 10, 0, 0, tzinfo=UTC)
V1, V2, V3, V4 = "aaaaaaaaaa1", "bbbbbbbbbb2", "cccccccccc3", "dddddddddd4"
DAYS = {V1: 1, V2: 2, V3: 3, V4: 4}


def entry(url: str) -> list[dict[str, str]]:
    return [{"ext": "vtt", "url": url}, {"ext": "json3", "url": url}]


def test_manual_original_language_wins() -> None:
    info = {
        "language": "en",
        "subtitles": {"en": entry("https://x/manual-en"), "de": entry("https://x/manual-de")},
        "automatic_captions": {"en-orig": entry("https://x/auto-orig")},
    }
    assert choose_caption(info) == CaptionChoice("en", "manual", "https://x/manual-en")


def test_regional_manual_track_matches_the_language() -> None:
    info = {"language": "en", "subtitles": {"en-GB": entry("https://x/gb")}}
    assert choose_caption(info) == CaptionChoice("en-GB", "manual", "https://x/gb")


def test_automatic_original_track_comes_next() -> None:
    info = {
        "language": "en",
        "subtitles": {"de": entry("https://x/manual-de")},
        "automatic_captions": {
            "en-orig": entry("https://x/auto-orig"),
            "en": entry("https://x/auto-en"),
            "fr": entry("https://x/auto-fr?tlang=fr"),
        },
    }
    assert choose_caption(info) == CaptionChoice("en", "auto", "https://x/auto-orig")


def test_plain_original_key_is_used_without_an_orig_key() -> None:
    info = {"language": "en", "automatic_captions": {"en": entry("https://x/auto-en")}}
    assert choose_caption(info) == CaptionChoice("en", "auto", "https://x/auto-en")


def test_a_translated_track_is_never_chosen() -> None:
    translated = {"fr": entry("https://x/a?tlang=fr"), "en": entry("https://x/a?tlang=en")}
    with pytest.raises(NoCaptions):
        choose_caption({"language": "en", "automatic_captions": translated})
    with pytest.raises(NoCaptions):
        choose_caption({"automatic_captions": {"fr": entry("https://x/a?tlang=fr")}})


def test_unknown_language_prefers_english_then_the_first_track() -> None:
    both = {"subtitles": {"de": entry("https://x/de"), "en": entry("https://x/en")}}
    assert choose_caption(both).language == "en"
    only_german = {"subtitles": {"de": entry("https://x/de"), "fr": entry("https://x/fr")}}
    assert choose_caption(only_german).language == "de"


def test_nothing_usable_gives_no_captions() -> None:
    with pytest.raises(NoCaptions):
        choose_caption({})
    with pytest.raises(NoCaptions):
        choose_caption({"language": "en", "subtitles": {"de": entry("https://x/de")}})
    with pytest.raises(NoCaptions):
        choose_caption({"subtitles": {"en": [{"ext": "vtt", "url": "https://x/en"}]}})


def test_json3_with_word_offsets() -> None:
    raw = json.dumps(
        {
            "events": [
                {"wWinId": 1},
                {
                    "tStartMs": 0,
                    "dDurationMs": 2000,
                    "segs": [{"utf8": "hello"}, {"utf8": " world", "tOffsetMs": 500}],
                },
                {"tStartMs": 2000, "dDurationMs": 10, "segs": [{"utf8": "\n"}]},
                {
                    "tStartMs": 2500,
                    "dDurationMs": 1000,
                    "segs": [{"utf8": "again", "tOffsetMs": 0}],
                },
            ]
        }
    )
    track = track_from_json3(V1, CaptionChoice("en", "auto", "https://x"), raw)
    assert [(w.start_s, w.text) for w in track.words] == [
        (0.0, "hello"),
        (0.5, "world"),
        (2.5, "again"),
    ]
    assert [(x.start_s, x.end_s, x.text) for x in track.lines] == [
        (0.0, 2.0, "hello world"),
        (2.5, 3.5, "again"),
    ]
    assert track.raw == raw and track.origin == "auto" and track.language == "en"


def test_json3_tv_captions_cut_into_two_letter_segments_give_whole_words() -> None:
    # TV-style captions: a segment is two letters, not a word (found in 9 real tracks, 2026-12-15).
    segs = [
        {"utf8": ">>"},
        {"utf8": "> ", "tOffsetMs": 33},
        {"utf8": "WE", "tOffsetMs": 66},
        {"utf8": "'R", "tOffsetMs": 100},
        {"utf8": "E ", "tOffsetMs": 133},
        {"utf8": "TE", "tOffsetMs": 200},
        {"utf8": "ST", "tOffsetMs": 233},
        {"utf8": "IN", "tOffsetMs": 266},
        {"utf8": "G.", "tOffsetMs": 300},
    ]
    raw = json.dumps({"events": [{"tStartMs": 1000, "dDurationMs": 2000, "segs": segs}]})
    track = track_from_json3(V1, CaptionChoice("en", "manual", "https://x"), raw)
    assert [(w.start_s, w.text) for w in track.words] == [
        (1.0, ">>>"),
        (1.066, "WE'RE"),
        (1.2, "TESTING."),
    ]
    assert [p.text for p in pieces_from_track(track)] == ["WE'RE TESTING."]


def test_json3_a_word_repeated_inside_one_segment_is_kept() -> None:
    raw = json.dumps(
        {
            "events": [
                {
                    "tStartMs": 0,
                    "dDurationMs": 900,
                    "segs": [{"utf8": "no no", "tOffsetMs": 0}, {"utf8": " yes", "tOffsetMs": 500}],
                }
            ]
        }
    )
    track = track_from_json3(V1, CaptionChoice("en", "auto", "https://x"), raw)
    assert [(w.start_s, w.text) for w in track.words] == [(0.0, "no"), (0.001, "no"), (0.5, "yes")]
    assert [p.text for p in pieces_from_track(track)] == ["no no yes"]


def test_json3_without_offsets_has_lines_only() -> None:
    raw = json.dumps(
        {"events": [{"tStartMs": 1000, "dDurationMs": 500, "segs": [{"utf8": "Hi."}]}]}
    )
    track = track_from_json3(V1, CaptionChoice("en", "manual", "https://x"), raw)
    assert track.words == [] and len(track.lines) == 1


def test_json3_that_is_not_json_is_a_client_error() -> None:
    with pytest.raises(ClientError):
        track_from_json3(V1, CaptionChoice("en", "auto", "https://x"), "<html>")


def words_track(specs: list[tuple[float, str]], origin: str = "auto") -> CaptionTrack:
    return CaptionTrack.model_validate(
        {
            "video_id": V1,
            "language": "en",
            "origin": origin,
            "words": [CaptionWord(start_s=s, text=t) for s, t in specs],
            "raw": "{}",
        }
    )


def lines_track(specs: list[tuple[float, float, str]], origin: str = "auto") -> CaptionTrack:
    return CaptionTrack.model_validate(
        {
            "video_id": V1,
            "language": "en",
            "origin": origin,
            "lines": [CaptionLine(start_s=s, end_s=e, text=t) for s, e, t in specs],
            "raw": "{}",
        }
    )


def assert_ordered(pieces: list[TranscriptPiece]) -> None:
    for piece in pieces:
        assert piece.end_s > piece.start_s and piece.speaker == "unsure"
    for before, after in zip(pieces, pieces[1:], strict=False):
        assert after.start_s >= before.end_s


def test_a_pause_of_one_second_splits_the_piece() -> None:
    track = words_track([(0, "a"), (0.4, "b"), (0.8, "c"), (3.0, "d"), (3.4, "e")])
    pieces = pieces_from_track(track)
    assert [p.text for p in pieces] == ["a b c", "d e"]
    assert pieces[1].start_s == 3.0
    assert_ordered(pieces)


def test_a_short_gap_does_not_split() -> None:
    pieces = pieces_from_track(words_track([(0, "a"), (0.9, "b"), (1.8, "c")]))
    assert [p.text for p in pieces] == ["a b c"]


def test_sentence_end_splits_only_after_eight_seconds() -> None:
    specs = [(i * 0.5, f"w{i + 1}" + ("." if i + 1 in (11, 17) else "")) for i in range(40)]
    pieces = pieces_from_track(words_track(specs))
    assert len(pieces) == 2
    assert pieces[0].text.startswith("w1 ") and pieces[0].text.endswith(
        "w11. w12 w13 w14 w15 w16 w17."
    )
    assert pieces[1].text.startswith("w18 ")
    assert_ordered(pieces)


def test_a_piece_never_passes_thirty_seconds() -> None:
    specs = [(i * 0.5, f"w{i}") for i in range(200)]
    pieces = pieces_from_track(words_track(specs))
    assert len(pieces) >= 3
    assert all(p.end_s - p.start_s <= 30.0 for p in pieces)
    assert " ".join(p.text for p in pieces) == " ".join(t for _, t in specs)
    assert_ordered(pieces)


def test_rolling_lines_lose_their_repeats() -> None:
    track = lines_track(
        [(0, 2, "one two"), (1.5, 4, "one two three four"), (3.5, 6, "three four five")]
    )
    pieces = pieces_from_track(track)
    assert [p.text for p in pieces] == ["one two three four five"]
    assert_ordered(pieces)


def test_manual_lines_keep_a_real_repeat() -> None:
    track = lines_track([(0, 1, "Yes."), (1.2, 2, "Yes.")], origin="manual")
    assert [p.text for p in pieces_from_track(track)] == ["Yes. Yes."]


def test_tags_and_speaker_marks_are_removed() -> None:
    specs = [(0, "[Music]"), (0.5, ">>"), (1, "Hello"), (1.5, "[Applause]"), (2, "there.")]
    assert [p.text for p in pieces_from_track(words_track(specs))] == ["Hello there."]
    lines = lines_track([(0, 3, ">> [Music] Hello   there.")], origin="manual")
    assert [p.text for p in pieces_from_track(lines)] == ["Hello there."]


def test_empty_track_gives_no_pieces() -> None:
    assert pieces_from_track(words_track([(0, "[Music]")])) == []


def meta(video_id: str, state: str = "accepted") -> SourceMeta:
    return SourceMeta.model_validate(
        {
            "id": f"yt-{video_id}",
            "kind": "youtube",
            "role": "own-words",
            "title": f"Talk {video_id}",
            "url": f"https://www.youtube.com/watch?v={video_id}",
            "date": date(2020, 1, DAYS[video_id]),
            "date_precision": "day",
            "talk_kind": "talk",
            "duration_s": 600,
            "language": "en",
            "rights": "copyrighted",
            "state": state,
        }
    )


def make_track(video_id: str, origin: str = "auto") -> CaptionTrack:
    specs = [(i * 0.5, f"{video_id[:3]}{i}") for i in range(20)]
    return words_track(specs, origin).model_copy(
        update={"video_id": video_id, "raw": json.dumps({"events": [], "id": video_id})}
    )


class FakeClient:
    def __init__(self) -> None:
        self.results: dict[str, CaptionTrack | Exception] = {v: make_track(v) for v in DAYS}
        self.calls: list[str] = []
        self.rate_limit_on_call: int | None = None

    def search(self, query: str, limit: int, by_date: bool) -> list[SearchHit]:
        raise AssertionError("the fetch never searches")

    def channel_search(self, channel_url: str, query: str, limit: int) -> list[SearchHit]:
        raise AssertionError("the fetch never searches")

    def playlist(self, url: str, limit: int) -> list[SearchHit]:
        raise AssertionError("the fetch never searches")

    def details(self, video_id: str) -> VideoDetails:
        raise AssertionError("the fetch never asks for details")

    def download_audio(self, video_id: str, dest_dir: Path) -> Path:
        raise AssertionError("the fetch never downloads audio")

    def captions(self, video_id: str) -> CaptionTrack:
        self.calls.append(video_id)
        if self.rate_limit_on_call == len(self.calls):
            raise RateLimited("HTTP Error 429")
        result = self.results[video_id]
        if isinstance(result, Exception):
            raise result
        return result


def setup(videos: tuple[str, ...] = (V1, V2, V3, V4)) -> Settings:
    settings = make_avatar()
    outcome = add_sources(AVATAR, [meta(v) for v in videos], settings, dry_run=False)
    assert not outcome.refused
    return settings


def fetch(settings: Settings, client: FakeClient, **kwargs: Any) -> FetchOutcome:
    options: dict[str, Any] = {"limit": None, "source_id": None, "dry_run": False, "now": NOW}
    return fetch_captions(AVATAR, settings, client, **(options | kwargs))


def source_dir(settings: Settings, video_id: str) -> Path:
    return settings.library_dir / AVATAR / "sources" / f"yt-{video_id}"


def read_meta(settings: Settings, video_id: str) -> dict[str, Any]:
    text = (source_dir(settings, video_id) / "meta.json").read_text(encoding="utf-8")
    result: dict[str, Any] = json.loads(text)
    return result


def snapshot(*folders: Path) -> dict[str, bytes]:
    return {str(p): p.read_bytes() for folder in folders for p in folder.rglob("*") if p.is_file()}


def test_full_fetch_writes_raw_transcript_and_state() -> None:
    settings = setup()
    outcome = fetch(settings, FakeClient())
    assert outcome.fetched == 4 and outcome.waiting == 0 and outcome.auto == 4
    for video_id in (V1, V2, V3, V4):
        folder = source_dir(settings, video_id)
        raw = json.loads((folder / "captions.raw.json").read_text(encoding="utf-8"))
        assert raw["id"] == video_id
        rows = (folder / "transcript.jsonl").read_text(encoding="utf-8").split("\n")
        pieces = [json.loads(r) for r in rows if r]
        assert pieces and all(p["speaker"] == "unsure" for p in pieces)
        saved = read_meta(settings, video_id)
        assert saved["state"] == "fetched" and saved["method"] == "captions"
        assert saved["fetched_at"] == "2026-12-15T10:00:00Z"
        assert b"\r" not in (folder / "transcript.jsonl").read_bytes()
    assert outcome.pieces == 4 and round(outcome.seconds) > 0


def test_oldest_source_is_fetched_first() -> None:
    settings = setup()
    fake = FakeClient()
    fetch(settings, fake)
    assert fake.calls == [V1, V2, V3, V4]


def test_no_captions_and_unavailable_set_states_and_the_run_goes_on() -> None:
    settings = setup()
    fake = FakeClient()
    fake.results[V1] = NoCaptions("none")
    fake.results[V2] = VideoUnavailable("Private video")
    outcome = fetch(settings, fake)
    assert (outcome.no_captions, outcome.unavailable, outcome.fetched) == (1, 1, 2)
    assert outcome.unavailable_reasons == {f"yt-{V2}": "Private video"}
    assert read_meta(settings, V1)["state"] == "no-captions"
    assert not (source_dir(settings, V1) / "transcript.jsonl").exists()
    assert read_meta(settings, V2)["state"] == "rejected"
    assert read_meta(settings, V3)["state"] == "fetched"
    shared = (settings.avatars_dir / AVATAR / "sources.jsonl").read_text(encoding="utf-8")
    assert f"yt-{V2}" not in shared and f"yt-{V1}" in shared


def test_manual_and_automatic_captions_are_counted() -> None:
    settings = setup((V1, V2))
    fake = FakeClient()
    fake.results[V1] = make_track(V1, "manual")
    outcome = fetch(settings, fake)
    assert (outcome.manual, outcome.auto) == (1, 1)


def test_three_other_errors_in_a_row_stop_the_run() -> None:
    settings = setup()
    fake = FakeClient()
    fake.results = {v: ClientError("boom") for v in DAYS}
    outcome = fetch(settings, fake)
    assert outcome.stop_reason == "errors" and len(outcome.errors) == 3
    assert fake.calls == [V1, V2, V3]
    assert read_meta(settings, V1)["state"] == "accepted"


def run_with(fake: FakeClient, params: dict[str, Any], *, dry_run: bool = False) -> tuple[Any, int]:
    original = youtube_commands.make_client
    youtube_commands.make_client = lambda: fake
    try:
        return run("source fetch", params, dry_run=dry_run)
    finally:
        youtube_commands.make_client = original


def test_rate_limit_keeps_progress_refuses_and_the_next_run_continues() -> None:
    settings = setup()
    fake = FakeClient()
    fake.rate_limit_on_call = 3
    result, code = run_with(fake, {"avatar_id": AVATAR})
    assert code == 2 and result.error is not None
    assert result.error.message == (
        "YouTube asked us to slow down. Nothing is lost; run the same command again later."
    )
    assert result.data["stopped_early"] is True and result.data["fetched"] == 2
    assert read_meta(settings, V1)["state"] == read_meta(settings, V2)["state"] == "fetched"
    assert read_meta(settings, V3)["state"] == "accepted"
    again = FakeClient()
    result, code = run_with(again, {"avatar_id": AVATAR})
    assert code == 0, result.error
    assert again.calls == [V3, V4] and result.data["fetched"] == 2


def test_rebuild_makes_transcripts_again_from_the_saved_captions_without_a_fetch() -> None:
    settings = setup()
    fetch(settings, FakeClient())
    segs = [{"utf8": "ma"}, {"utf8": "de", "tOffsetMs": 100}, {"utf8": " up.", "tOffsetMs": 200}]
    raw = json.dumps({"events": [{"tStartMs": 0, "dDurationMs": 900, "segs": segs}]})
    for video_id in (V1, V2):
        (source_dir(settings, video_id) / "captions.raw.json").write_text(raw, encoding="utf-8")
    (source_dir(settings, V2) / "speakers.json").write_text("{}", encoding="utf-8")
    before = snapshot(source_dir(settings, V1))
    fake = FakeClient()
    result, code = run_with(fake, {"avatar_id": AVATAR, "rebuild": True}, dry_run=True)
    assert code == 0 and result.data["rebuilt_sources"] == [f"yt-{V1}"]
    assert snapshot(source_dir(settings, V1)) == before
    result, code = run_with(fake, {"avatar_id": AVATAR, "rebuild": True})
    assert code == 0, result.error
    assert fake.calls == []
    assert result.data["looked_at"] == 4 and result.data["rebuilt"] == 1
    assert result.data["skipped_speakers_marked"] == [f"yt-{V2}"]
    assert result.data["skipped_no_word_times"] == 2
    rows = (source_dir(settings, V1) / "transcript.jsonl").read_text(encoding="utf-8").split("\n")
    assert [json.loads(r)["text"] for r in rows if r] == ["made up."]
    assert read_meta(settings, V1)["state"] == "fetched"
    result, code = run_with(fake, {"avatar_id": AVATAR, "rebuild": True})
    assert code == 0 and result.data["rebuilt"] == 0 and result.data["unchanged"] == 1
    result, code = run_with(fake, {"avatar_id": AVATAR, "rebuild": True, "limit": 2})
    assert code == 2


def test_trial_writes_only_under_its_own_folder_and_changes_no_source() -> None:
    settings = setup()
    before = snapshot(settings.library_dir / AVATAR / "sources", settings.avatars_dir)
    fake = FakeClient()
    outcome = fetch(settings, fake, limit=2)
    assert fake.calls == [V1, V2] and outcome.fetched == 2 and outcome.waiting == 4
    assert snapshot(settings.library_dir / AVATAR / "sources", settings.avatars_dir) == before
    trial = settings.library_dir / AVATAR / "_fetch-trial-20261215-100000"
    assert sorted(p.name for p in trial.iterdir()) == [f"yt-{V1}", f"yt-{V2}"]
    for name in ("captions.raw.json", "transcript.jsonl"):
        assert (trial / f"yt-{V1}" / name).is_file()
    assert not (source_dir(settings, V1) / "captions.raw.json").exists()


def test_dry_run_makes_no_call_and_writes_nothing() -> None:
    settings = setup()
    fake = FakeClient()
    before = snapshot(settings.library_dir, settings.avatars_dir)
    result, code = run_with(fake, {"avatar_id": AVATAR}, dry_run=True)
    assert code == 0 and result.dry_run and result.audit_id is None
    assert fake.calls == []
    assert result.data["would_fetch"] == [f"yt-{v}" for v in (V1, V2, V3, V4)]
    assert snapshot(settings.library_dir, settings.avatars_dir) == before


def test_source_id_fetches_only_that_source() -> None:
    settings = setup()
    fake = FakeClient()
    outcome = fetch(settings, fake, source_id=f"yt-{V3}")
    assert fake.calls == [V3] and outcome.fetched == 1 and outcome.waiting == 0
    assert read_meta(settings, V2)["state"] == "accepted"


def test_a_fetched_source_is_not_fetched_again() -> None:
    settings = setup((V1,))
    fetch(settings, FakeClient())
    result, code = run_with(FakeClient(), {"avatar_id": AVATAR, "source_id": f"yt-{V1}"})
    assert code == 2 and result.error is not None


def test_avatar_verify_passes_after_a_fetch() -> None:
    settings = setup()
    fake = FakeClient()
    fake.results[V2] = NoCaptions("none")
    fetch(settings, fake)
    report = verify_avatar(AVATAR, settings)
    assert report.passed, [c for c in report.checks if c.status == "fail"]


def test_command_through_the_cli_with_json_and_one_audit_line(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = setup((V1, V2))
    monkeypatch.setattr(youtube_commands, "make_client", FakeClient)
    result = CliRunner().invoke(app, ["source", "fetch", "--avatar-id", AVATAR, "--json"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["ok"] is True and payload["action"] == "source.fetch"
    data = payload["data"]
    assert data["fetched"] == 2 and data["automatic_captions"] == 2 and data["still_waiting"] == 0
    assert data["stopped_early"] is False and data["transcript_hours"] >= 0
    assert payload["verify"]["passed"] is True and payload["audit_id"]
    month = datetime.now(UTC).strftime("%Y-%m")
    records = [r for r in read_audit(settings.library_dir, month) if r.action == "source.fetch"]
    assert len(records) == 1 and records[0].ok


def test_source_fetch_is_described() -> None:
    result = CliRunner().invoke(app, ["describe", "--json"])
    names = [c["name"] for c in json.loads(result.output)["data"]]
    assert "source fetch" in names


@pytest.mark.skipif(os.environ.get("MINDAVATAR_LIVE") != "1", reason="needs the network")
def test_live_captions() -> None:
    track = YtDlpClient().captions("jIviHI7fqyc")
    print(track.origin, track.language, len(track.words), len(track.lines))
    assert len(track.words) > 100 or len(track.lines) > 100
    assert len(pieces_from_track(track)) > 50
