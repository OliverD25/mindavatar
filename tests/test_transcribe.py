import json
import os
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from helpers import AVATAR, make_avatar, run
from mindavatar.core.audit import read_audit
from mindavatar.core.mindfile import SourceMeta
from mindavatar.core.settings import Settings
from mindavatar.core.sources import add_sources, record_fetch
from mindavatar.core.transcript_quality import check_quality
from mindavatar.core.verify import verify_avatar
from mindavatar.doors.cli import app
from mindavatar.readers.audio import audio_commands
from mindavatar.readers.audio.run import TranscribeOutcome, transcribe_sources
from mindavatar.readers.audio.transcribe import SpokenWord
from mindavatar.readers.youtube.client import (
    CaptionTrack,
    ClientError,
    RateLimited,
    SearchHit,
    VideoDetails,
    VideoUnavailable,
)
from quality_helpers import build, write_transcript

NOW = datetime(2026, 12, 15, 10, 0, 0, tzinfo=UTC)
V1, V2, V3, V4, V5 = "aaaaaaaaaa1", "bbbbbbbbbb2", "cccccccccc3", "dddddddddd4", "eeeeeeeeee5"
DAYS = {V1: 1, V2: 2, V3: 3, V4: 4, V5: 5}


def meta(video_id: str) -> SourceMeta:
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
            "language": "en-US",
            "rights": "copyrighted",
            "state": "accepted",
        }
    )


def made_up_words(count: int = 30, step: float = 0.5, tag: str = "w") -> list[SpokenWord]:
    return [SpokenWord(i * step, i * step + 0.3, f"{tag}{i}") for i in range(count)]


class FakeClient:
    def __init__(self) -> None:
        self.calls: list[str] = []
        self.errors: dict[str, Exception] = {}
        self.rate_limit_on_call: int | None = None

    def search(self, query: str, limit: int, by_date: bool) -> list[SearchHit]:
        raise AssertionError("speech-to-text never searches")

    def channel_search(self, channel_url: str, query: str, limit: int) -> list[SearchHit]:
        raise AssertionError("speech-to-text never searches")

    def playlist(self, url: str, limit: int) -> list[SearchHit]:
        raise AssertionError("speech-to-text never searches")

    def details(self, video_id: str) -> VideoDetails:
        raise AssertionError("speech-to-text never asks for details")

    def captions(self, video_id: str) -> CaptionTrack:
        raise AssertionError("speech-to-text never asks for captions")

    def download_audio(self, video_id: str, dest_dir: Path) -> Path:
        self.calls.append(video_id)
        if self.rate_limit_on_call == len(self.calls):
            raise RateLimited("HTTP Error 429")
        if video_id in self.errors:
            raise self.errors[video_id]
        dest_dir.mkdir(parents=True, exist_ok=True)
        path = dest_dir / f"{video_id}.m4a"
        path.write_bytes(b"not real audio")
        return path


class FakeTranscriber:
    def __init__(self) -> None:
        self.calls: list[tuple[Path, str | None]] = []
        self.words: dict[str, list[SpokenWord]] = {}
        self.error: Exception | None = None

    def transcribe(self, audio: Path, language: str | None) -> list[SpokenWord]:
        self.calls.append((audio, language))
        if self.error is not None:
            raise self.error
        return self.words.get(audio.stem, made_up_words())


def source_dir(settings: Settings, video_id: str) -> Path:
    return settings.library_dir / AVATAR / "sources" / f"yt-{video_id}"


def read_meta(settings: Settings, video_id: str) -> dict[str, Any]:
    text = (source_dir(settings, video_id) / "meta.json").read_text(encoding="utf-8")
    result: dict[str, Any] = json.loads(text)
    return result


def setup() -> Settings:
    """V1 has no captions, V2 poor captions, V3 good captions, V4 stale quality, V5 accepted."""
    settings = make_avatar()
    outcome = add_sources(AVATAR, [meta(v) for v in DAYS], settings, dry_run=False)
    assert not outcome.refused
    record_fetch(AVATAR, f"yt-{V1}", "no-captions", None, None, settings)
    for video, pieces in (
        (V2, build(1, 10)),
        (V3, build(10, 100, piece_s=60)),
        (V4, build(10, 100)),
    ):
        write_transcript(settings, AVATAR, f"yt-{video}", pieces)
        record_fetch(AVATAR, f"yt-{video}", "fetched", "captions", NOW, settings)
    check_quality(AVATAR, settings, source_id=None, dry_run=False, now=NOW)
    write_transcript(settings, AVATAR, f"yt-{V4}", build(2, 10))
    return settings


def go(
    settings: Settings, client: FakeClient, transcriber: FakeTranscriber, **kwargs: Any
) -> TranscribeOutcome:
    options: dict[str, Any] = {"limit": None, "source_id": None, "dry_run": False, "now": NOW}
    return transcribe_sources(AVATAR, settings, client, transcriber, **(options | kwargs))


def snapshot(*folders: Path) -> dict[str, bytes]:
    return {str(p): p.read_bytes() for folder in folders for p in folder.rglob("*") if p.is_file()}


def test_only_no_caption_and_poor_caption_sources_are_chosen() -> None:
    settings = setup()
    client, transcriber = FakeClient(), FakeTranscriber()
    outcome = go(settings, client, transcriber)
    assert client.calls == [V1, V2]
    assert outcome.selected == 2 and outcome.transcribed == 2 and outcome.waiting == 0
    for video in (V3, V4, V5):
        assert read_meta(settings, video)["state"] != "transcribed"


def test_a_full_run_writes_the_transcript_and_keeps_the_caption_one() -> None:
    settings = setup()
    old = (source_dir(settings, V2) / "transcript.jsonl").read_bytes()
    go(settings, FakeClient(), FakeTranscriber())
    folder = source_dir(settings, V2)
    assert (folder / "transcript.captions.jsonl").read_bytes() == old
    new = (folder / "transcript.jsonl").read_bytes()
    assert new != old and b"\r" not in new
    pieces = [json.loads(r) for r in new.decode("utf-8").split("\n") if r]
    assert pieces and all(p["speaker"] == "unsure" for p in pieces)
    saved = read_meta(settings, V2)
    assert saved["state"] == "transcribed" and saved["method"] == "speech-to-text"
    assert saved["fetched_at"] == "2026-12-15T10:00:00Z"
    assert not (source_dir(settings, V1) / "transcript.captions.jsonl").exists()
    assert (source_dir(settings, V1) / "transcript.jsonl").is_file()


def test_pieces_follow_the_caption_rules() -> None:
    settings = setup()
    words = [SpokenWord(0, 0.4, "one"), SpokenWord(0.5, 0.9, "two"), SpokenWord(3.0, 3.4, "three")]
    long_talk = [SpokenWord(i * 0.5, i * 0.5 + 0.4, f"x{i}") for i in range(100)]
    transcriber = FakeTranscriber()
    transcriber.words = {f"yt-{V1}": words, f"yt-{V2}": long_talk}
    go(settings, FakeClient(), transcriber)
    rows = (source_dir(settings, V1) / "transcript.jsonl").read_text(encoding="utf-8").split("\n")
    assert [json.loads(r)["text"] for r in rows if r] == ["one two", "three"]
    rows = (source_dir(settings, V2) / "transcript.jsonl").read_text(encoding="utf-8").split("\n")
    pieces = [json.loads(r) for r in rows if r]
    assert len(pieces) >= 2 and all(p["end_s"] - p["start_s"] <= 30 for p in pieces)


def test_the_language_is_passed_as_its_base_code() -> None:
    settings = setup()
    transcriber = FakeTranscriber()
    go(settings, FakeClient(), transcriber, source_id=f"yt-{V1}")
    assert [language for _, language in transcriber.calls] == ["en"]


def test_audio_goes_under_the_library_audio_folder() -> None:
    settings = setup()
    transcriber = FakeTranscriber()
    go(settings, FakeClient(), transcriber)
    audio = transcriber.calls[0][0]
    assert audio == settings.library_dir / "_audio" / AVATAR / f"yt-{V1}.m4a"
    assert audio.is_file()
    assert not list(source_dir(settings, V1).glob("*.m4a"))


def test_an_audio_file_that_is_there_is_not_downloaded_again() -> None:
    settings = setup()
    folder = settings.library_dir / "_audio" / AVATAR
    folder.mkdir(parents=True)
    (folder / f"yt-{V1}.webm").write_bytes(b"cached")
    client, transcriber = FakeClient(), FakeTranscriber()
    go(settings, client, transcriber)
    assert client.calls == [V2]
    assert transcriber.calls[0][0] == folder / f"yt-{V1}.webm"


def test_a_half_downloaded_file_is_not_taken_for_audio() -> None:
    settings = setup()
    folder = settings.library_dir / "_audio" / AVATAR
    folder.mkdir(parents=True)
    (folder / f"yt-{V1}.m4a.part").write_bytes(b"half")
    client = FakeClient()
    go(settings, client, FakeTranscriber(), source_id=f"yt-{V1}")
    assert client.calls == [V1]


def test_three_errors_in_a_row_stop_the_run() -> None:
    settings = make_avatar()
    sources = [meta(v) for v in (V1, V2, V3, V4)]
    add_sources(AVATAR, sources, settings, dry_run=False)
    for source in sources:
        record_fetch(AVATAR, source.id, "no-captions", None, None, settings)
    client = FakeClient()
    client.errors = {V1: ClientError("boom"), V2: ClientError("boom"), V3: ClientError("boom")}
    outcome = go(settings, client, FakeTranscriber())
    assert outcome.stop_reason == "errors" and outcome.failed == 3
    assert client.calls == [V1, V2, V3]
    assert read_meta(settings, V1)["state"] == "no-captions"


def test_a_transcriber_that_fails_counts_like_a_download_that_fails() -> None:
    settings = setup()
    transcriber = FakeTranscriber()
    transcriber.error = RuntimeError("no GPU")
    outcome = go(settings, FakeClient(), transcriber)
    assert outcome.failed == 2 and "no GPU" in outcome.errors[0]
    assert read_meta(settings, V1)["state"] == "no-captions"


def test_a_video_that_is_gone_is_counted_and_the_run_goes_on() -> None:
    settings = setup()
    client = FakeClient()
    client.errors = {V1: VideoUnavailable("Private video")}
    outcome = go(settings, client, FakeTranscriber())
    assert outcome.unavailable == 1 and outcome.transcribed == 1
    assert outcome.unavailable_reasons == {f"yt-{V1}": "Private video"}
    assert read_meta(settings, V1)["state"] == "no-captions"


def test_silence_is_an_error_and_writes_nothing() -> None:
    settings = setup()
    transcriber = FakeTranscriber()
    transcriber.words = {f"yt-{V1}": []}
    outcome = go(settings, FakeClient(), transcriber, source_id=f"yt-{V1}")
    assert outcome.failed == 1 and "no speech" in outcome.errors[0]
    assert read_meta(settings, V1)["state"] == "no-captions"
    assert not (source_dir(settings, V1) / "transcript.jsonl").exists()


def run_with(
    client: FakeClient,
    transcriber: FakeTranscriber,
    params: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    *,
    dry_run: bool = False,
) -> tuple[Any, int]:
    monkeypatch.setattr(audio_commands, "make_client", lambda: client)
    monkeypatch.setattr(audio_commands, "make_transcriber", lambda: transcriber)
    return run("source transcribe", params, dry_run=dry_run)


def test_rate_limit_keeps_progress_exits_2_and_the_next_run_goes_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = setup()
    client = FakeClient()
    client.rate_limit_on_call = 2
    result, code = run_with(client, FakeTranscriber(), {"avatar_id": AVATAR}, monkeypatch)
    assert code == 2 and result.error is not None
    assert result.error.message == (
        "YouTube asked us to slow down. Nothing is lost; run the same command again later."
    )
    assert result.data["stopped_early"] is True and result.data["transcribed"] == 1
    assert read_meta(settings, V1)["state"] == "transcribed"
    assert read_meta(settings, V2)["state"] == "fetched"
    again = FakeClient()
    result, code = run_with(again, FakeTranscriber(), {"avatar_id": AVATAR}, monkeypatch)
    assert code == 0, result.error
    assert again.calls == [V2] and result.data["transcribed"] == 1


def test_a_stopped_run_after_the_new_transcript_redoes_that_source() -> None:
    settings = setup()
    go(settings, FakeClient(), FakeTranscriber(), source_id=f"yt-{V2}")
    record_fetch(AVATAR, f"yt-{V2}", "fetched", "captions", NOW, settings)
    client = FakeClient()
    go(settings, client, FakeTranscriber(), source_id=f"yt-{V2}")
    assert client.calls == []  # audio is cached, but the source is chosen again
    assert read_meta(settings, V2)["state"] == "transcribed"
    old = (source_dir(settings, V2) / "transcript.captions.jsonl").read_text(encoding="utf-8")
    assert "w0" not in old


def test_trial_changes_nothing_under_sources_or_avatars() -> None:
    settings = setup()
    before = snapshot(settings.library_dir / AVATAR / "sources", settings.avatars_dir)
    outcome = go(settings, FakeClient(), FakeTranscriber(), limit=1)
    assert outcome.transcribed == 1 and outcome.waiting == 2
    assert snapshot(settings.library_dir / AVATAR / "sources", settings.avatars_dir) == before
    trial = settings.library_dir / AVATAR / "_transcribe-trial-20261215-100000"
    assert (trial / f"yt-{V1}" / "transcript.jsonl").is_file()
    assert read_meta(settings, V1)["state"] == "no-captions"


def test_dry_run_calls_neither_the_client_nor_the_transcriber(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = setup()
    client, transcriber = FakeClient(), FakeTranscriber()
    before = snapshot(settings.library_dir, settings.avatars_dir)
    result, code = run_with(client, transcriber, {"avatar_id": AVATAR}, monkeypatch, dry_run=True)
    assert code == 0 and result.dry_run and result.audit_id is None
    assert client.calls == [] and transcriber.calls == []
    assert result.data["would_transcribe"] == [f"yt-{V1}", f"yt-{V2}"]
    assert result.data["audio_hours"] == round(1200 / 3600, 2)
    assert snapshot(settings.library_dir, settings.avatars_dir) == before


def test_keep_audio_false_removes_the_file_after_a_good_transcript() -> None:
    settings = setup()
    go(settings, FakeClient(), FakeTranscriber(), keep_audio=False)
    assert not list((settings.library_dir / "_audio" / AVATAR).glob("*"))


def test_keep_audio_keeps_the_file_by_default() -> None:
    settings = setup()
    go(settings, FakeClient(), FakeTranscriber())
    assert len(list((settings.library_dir / "_audio" / AVATAR).glob("*"))) == 2


def test_a_source_that_needs_no_speech_to_text_is_refused() -> None:
    from mindavatar.core.commands import CommandRefused

    settings = setup()
    with pytest.raises(CommandRefused):
        go(settings, FakeClient(), FakeTranscriber(), source_id=f"yt-{V3}")


def test_avatar_verify_passes_after_a_run() -> None:
    settings = setup()
    go(settings, FakeClient(), FakeTranscriber())
    report = verify_avatar(AVATAR, settings)
    assert report.passed, [c for c in report.checks if c.status == "fail"]


def test_command_through_the_cli_with_json_and_one_audit_line(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = setup()
    monkeypatch.setattr(audio_commands, "make_client", FakeClient)
    monkeypatch.setattr(audio_commands, "make_transcriber", FakeTranscriber)
    result = CliRunner().invoke(app, ["source", "transcribe", "--avatar-id", AVATAR, "--json"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["ok"] is True and payload["action"] == "source.transcribe"
    data = payload["data"]
    assert data["transcribed"] == 2 and data["failed"] == 0 and data["still_waiting"] == 0
    assert data["stopped_early"] is False and data["audio_hours"] == round(1200 / 3600, 2)
    assert payload["verify"]["passed"] is True and payload["audit_id"]
    month = datetime.now(UTC).strftime("%Y-%m")
    records = [
        r for r in read_audit(settings.library_dir, month) if r.action == "source.transcribe"
    ]
    assert len(records) == 1 and records[0].ok


def test_source_transcribe_is_described() -> None:
    result = CliRunner().invoke(app, ["describe", "--json"])
    names = [c["name"] for c in json.loads(result.output)["data"]]
    assert "source transcribe" in names


@pytest.mark.skipif(os.environ.get("MINDAVATAR_LIVE") != "1", reason="needs the network and a GPU")
def test_live_audio_download_and_speech_to_text(tmp_path: Path) -> None:
    import time

    from mindavatar.readers.audio.transcribe import WhisperTranscriber
    from mindavatar.readers.youtube.client import YtDlpClient

    began = time.monotonic()
    audio = YtDlpClient().download_audio("jNQXAC9IVRw", tmp_path / "audio")
    downloaded = time.monotonic() - began
    transcriber = WhisperTranscriber()
    began = time.monotonic()
    words = transcriber.transcribe(audio, "en")
    total = time.monotonic() - began
    print(
        f"audio {audio.suffix} {audio.stat().st_size} bytes; download {downloaded:.1f}s; "
        f"model load {transcriber.load_seconds:.1f}s; transcribe incl. load {total:.1f}s; "
        f"{len(words)} words"
    )
    assert len(words) >= 10
    starts = [w.start_s for w in words]
    assert starts == sorted(starts) and starts[0] < starts[-1]
