import os
import shutil
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from mindavatar.core.commands import CommandRefused
from mindavatar.core.mindfile import SourceMeta
from mindavatar.core.settings import Settings
from mindavatar.core.sources import (
    read_library_sources,
    record_fetch,
    require_avatar,
    sort_key,
    youtube_video_id,
)
from mindavatar.core.transcript_quality import read_quality
from mindavatar.readers.audio.transcribe import SpokenWord, Transcriber
from mindavatar.readers.youtube.captions import (
    MAX_CONSECUTIVE_ERRORS,
    STOP_ERRORS,
    STOP_RATE_LIMITED,
    TimedWord,
    pieces_from_timed,
    transcript_text,
    write_text_file,
)
from mindavatar.readers.youtube.client import (
    ClientError,
    RateLimited,
    VideoUnavailable,
    YouTubeClient,
)

CAPTIONS_BACKUP = "transcript.captions.jsonl"
_UNFINISHED_SUFFIXES = (".part", ".ytdl", ".tmp")
_MIN_WORD_S = 0.001


@dataclass
class TranscribeOutcome:
    selected: int = 0
    transcribed: int = 0
    failed: int = 0
    unavailable: int = 0
    waiting: int = 0
    pieces: int = 0
    audio_seconds: float = 0.0
    work_seconds: float = 0.0
    stopped_early: bool = False
    stop_reason: str | None = None
    trial_dir: Path | None = None
    would_transcribe: list[str] = field(default_factory=list)
    unavailable_reasons: dict[str, str] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)
    state_changes: list[tuple[str, str, str]] = field(default_factory=list)
    files_written: list[Path] = field(default_factory=list)


def audio_dir(settings: Settings, avatar_id: str) -> Path:
    return settings.library_dir / "_audio" / avatar_id


def _existing_audio(folder: Path, source_id: str) -> Path | None:
    for path in sorted(folder.glob(f"{source_id}.*")) if folder.is_dir() else []:
        if path.is_file() and path.suffix not in _UNFINISHED_SUFFIXES:
            return path
    return None


def _needs_speech_to_text(avatar_id: str, meta: SourceMeta, settings: Settings) -> bool:
    if meta.kind != "youtube":
        return False
    if meta.state == "no-captions":
        return True
    if meta.state != "fetched":
        return False
    report = read_quality(avatar_id, meta.id, settings)
    if report is not None:
        return report.mark == "poor"
    # A run that stopped after the new transcript was written, before the state was saved.
    folder = settings.library_dir / avatar_id / "sources" / meta.id
    return (folder / CAPTIONS_BACKUP).is_file()


def _select(avatar_id: str, settings: Settings, source_id: str | None) -> list[SourceMeta]:
    metas = read_library_sources(avatar_id, settings)
    if source_id is not None:
        known = metas.get(source_id)
        if known is None:
            raise CommandRefused(
                f"avatar '{avatar_id}' has no source '{source_id}'",
                hint="run 'mindavatar source list' to see the sources",
            )
        if not _needs_speech_to_text(avatar_id, known, settings):
            raise CommandRefused(
                f"source '{source_id}' does not need speech-to-text (state '{known.state}')",
                hint="only YouTube sources with no captions, or with a poor caption "
                "transcript, are transcribed; run 'mindavatar source quality' first",
            )
    return [
        m
        for m in sorted(metas.values(), key=sort_key)
        if source_id in (None, m.id) and _needs_speech_to_text(avatar_id, m, settings)
    ]


def _language(meta: SourceMeta) -> str | None:
    return meta.language.split("-")[0].lower() if meta.language else None


def _timed(words: list[SpokenWord]) -> list[TimedWord]:
    ordered = sorted(words, key=lambda w: (w.start_s, w.end_s))
    return [TimedWord(w.start_s, max(w.end_s, w.start_s + _MIN_WORD_S), w.text) for w in ordered]


def _get_audio(client: YouTubeClient, video_id: str, meta: SourceMeta, folder: Path) -> Path:
    found = _existing_audio(folder, meta.id)
    if found is not None:
        return found
    downloaded = client.download_audio(video_id, folder)
    if downloaded.stem == meta.id:
        return downloaded
    target = downloaded.with_name(meta.id + downloaded.suffix)
    os.replace(downloaded, target)
    return target


def _store(
    avatar_id: str,
    meta: SourceMeta,
    text: str,
    trial_dir: Path | None,
    settings: Settings,
    outcome: TranscribeOutcome,
) -> None:
    if trial_dir is not None:
        target = trial_dir / meta.id / "transcript.jsonl"
        write_text_file(target, text)
        outcome.files_written.append(target)
        return
    folder = settings.library_dir / avatar_id / "sources" / meta.id
    old, backup = folder / "transcript.jsonl", folder / CAPTIONS_BACKUP
    if old.is_file() and not backup.exists():
        shutil.copyfile(old, backup)
    write_text_file(old, text)
    outcome.files_written.append(old)


def transcribe_sources(
    avatar_id: str,
    settings: Settings,
    client: YouTubeClient,
    transcriber: Transcriber,
    *,
    limit: int | None,
    source_id: str | None,
    dry_run: bool,
    now: datetime,
    keep_audio: bool = True,
) -> TranscribeOutcome:
    require_avatar(avatar_id, settings)
    chosen = _select(avatar_id, settings, source_id)
    outcome = TranscribeOutcome(selected=len(chosen))
    todo = chosen[:limit] if limit is not None else chosen
    if dry_run:
        outcome.would_transcribe = [m.id for m in todo]
        outcome.audio_seconds = sum(m.duration_s or 0 for m in todo)
        outcome.waiting = len(chosen)
        return outcome
    if limit is not None:
        outcome.trial_dir = (
            settings.library_dir / avatar_id / f"_transcribe-trial-{now.strftime('%Y%m%d-%H%M%S')}"
        )
    folder = audio_dir(settings, avatar_id)
    in_a_row = 0
    began = time.monotonic()
    for meta in todo:
        video_id = youtube_video_id(meta.url)
        if video_id is None:
            outcome.failed += 1
            outcome.errors.append(f"{meta.id}: the url is not a YouTube video address")
            continue
        try:
            audio = _get_audio(client, video_id, meta, folder)
            words = transcriber.transcribe(audio, _language(meta))
            pieces = pieces_from_timed(_timed(words))
            if not pieces:
                raise ClientError("no speech was found in the audio")
        except RateLimited:
            outcome.stopped_early, outcome.stop_reason = True, STOP_RATE_LIMITED
            break
        except VideoUnavailable as err:
            in_a_row = 0
            outcome.unavailable += 1
            outcome.unavailable_reasons[meta.id] = str(err)
            continue
        except Exception as err:
            in_a_row += 1
            outcome.failed += 1
            outcome.errors.append(f"{meta.id}: {err}")
            if in_a_row >= MAX_CONSECUTIVE_ERRORS:
                outcome.stopped_early, outcome.stop_reason = True, STOP_ERRORS
                break
            continue
        in_a_row = 0
        _store(avatar_id, meta, transcript_text(pieces), outcome.trial_dir, settings, outcome)
        if outcome.trial_dir is None:
            record_fetch(avatar_id, meta.id, "transcribed", "speech-to-text", now, settings)
            outcome.state_changes.append((meta.id, meta.state, "transcribed"))
        if not keep_audio:
            audio.unlink(missing_ok=True)
        outcome.transcribed += 1
        outcome.pieces += len(pieces)
        outcome.audio_seconds += meta.duration_s or pieces[-1].end_s
    outcome.work_seconds = time.monotonic() - began
    outcome.waiting = len(chosen) - len(outcome.state_changes)
    return outcome
