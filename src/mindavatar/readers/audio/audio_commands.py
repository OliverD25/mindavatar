from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, Field

from mindavatar.core.commands import Command, CommandContext, CommandRefused, Registry
from mindavatar.core.result import Change, CommandResult, Verify
from mindavatar.core.settings import load_settings
from mindavatar.core.verify import verify_avatar
from mindavatar.readers.audio.run import transcribe_sources
from mindavatar.readers.audio.transcribe import Transcriber, WhisperTranscriber
from mindavatar.readers.youtube.captions import RATE_LIMITED_MESSAGE, STOP_RATE_LIMITED
from mindavatar.readers.youtube.client import YouTubeClient, YtDlpClient


class TranscribeParams(BaseModel):
    avatar_id: str
    limit: int | None = Field(
        None,
        description="A trial: transcribe at most this many, into its own _transcribe-trial-* "
        "folder, and change no source.",
    )
    source_id: str | None = Field(None, description="Transcribe only this one source.")
    keep_audio: bool = Field(
        True, description="Keep the audio file after a good transcript (it is a cache)."
    )


def make_client() -> YouTubeClient:
    return YtDlpClient()


def make_transcriber() -> Transcriber:
    return WhisperTranscriber()


def _transcribe(params: TranscribeParams, ctx: CommandContext) -> CommandResult:
    if params.limit is not None and params.limit < 1:
        raise CommandRefused("limit must be 1 or more", hint="leave it out for a full run")
    settings = load_settings()
    outcome = transcribe_sources(
        params.avatar_id,
        settings,
        make_client(),
        make_transcriber(),
        limit=params.limit,
        source_id=params.source_id,
        dry_run=ctx.dry_run,
        now=datetime.now(UTC),
        keep_audio=params.keep_audio,
    )
    audio_hours = outcome.audio_seconds / 3600
    work_hours = outcome.work_seconds / 3600
    data: dict[str, Any] = {
        "transcribed": outcome.transcribed,
        "failed": outcome.failed,
        "unavailable": outcome.unavailable,
        "unavailable_reasons": outcome.unavailable_reasons,
        "still_waiting": outcome.waiting,
        "pieces": outcome.pieces,
        "audio_hours": round(audio_hours, 2),
        "work_hours": round(work_hours, 3),
        "speed_audio_hours_per_work_hour": round(audio_hours / work_hours, 1)
        if work_hours > 0 and outcome.transcribed
        else None,
        "stopped_early": outcome.stopped_early,
        "stop_reason": outcome.stop_reason,
        "errors": outcome.errors,
        "trial_folder": str(outcome.trial_dir) if outcome.trial_dir else None,
        "would_transcribe": outcome.would_transcribe if ctx.dry_run else None,
    }
    if outcome.stop_reason == STOP_RATE_LIMITED:
        raise CommandRefused(
            RATE_LIMITED_MESSAGE, hint="progress is saved; nothing needs fixing", data=data
        )
    if outcome.trial_dir is not None:
        changes = [
            Change.model_validate(
                {
                    "entity": "transcribe",
                    "id": path.relative_to(settings.library_dir).as_posix(),
                    "field": "file",
                    "from": None,
                    "to": "written",
                }
            )
            for path in outcome.files_written
        ]
    else:
        changes = [
            Change.model_validate(
                {"entity": "source", "id": i, "field": "state", "from": before, "to": after}
            )
            for i, before, after in outcome.state_changes
        ]
    return CommandResult(data=data, changes=changes)


def _transcribe_verify(params: TranscribeParams, ctx: CommandContext) -> Verify | None:
    if params.limit is not None:
        return None
    report = verify_avatar(params.avatar_id, load_settings())
    return Verify(passed=report.passed, checks=len(report.checks))


def register(registry: Registry) -> None:
    registry.register(
        Command(
            name="source transcribe",
            summary="Make the transcript of a talk by speech-to-text on this PC's GPU, for the "
            "YouTube sources that have no captions or only poor ones. Downloads the audio only, "
            "never the video, into the private library. Keeps an old caption transcript as "
            "transcript.captions.jsonl. Goes on where a stopped run stopped; 'limit' makes a "
            "small trial in its own folder and changes no source.",
            risk="medium",
            changes_data=True,
            params=TranscribeParams,
            handler=_transcribe,
            post_verify=_transcribe_verify,
        )
    )
