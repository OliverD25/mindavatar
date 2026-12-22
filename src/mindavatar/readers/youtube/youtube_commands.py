from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from mindavatar.core.commands import Command, CommandContext, CommandRefused, Registry
from mindavatar.core.result import Change, CommandResult, Verify
from mindavatar.core.settings import load_settings
from mindavatar.core.verify import verify_avatar
from mindavatar.readers.youtube.captions import (
    RATE_LIMITED_MESSAGE as CAPTIONS_RATE_LIMITED_MESSAGE,
)
from mindavatar.readers.youtube.captions import STOP_RATE_LIMITED as CAPTIONS_RATE_LIMITED
from mindavatar.readers.youtube.captions import fetch_captions, rebuild_transcripts
from mindavatar.readers.youtube.client import YouTubeClient, YtDlpClient
from mindavatar.readers.youtube.find import RATE_LIMITED_MESSAGE, STOP_RATE_LIMITED, find_candidates
from mindavatar.readers.youtube.sort import Sorter


class FindParams(BaseModel):
    avatar_id: str
    limit: int | None = Field(
        None, description="A trial: at most this many searches and details, written to _trial-*."
    )
    new: bool = Field(False, description="Re-run every search sorted by date; keep new ids only.")
    details: bool = Field(True, description="Fetch the details of each candidate video.")
    searches: bool = Field(
        True, description="Run the searches; --no-searches fetches only missing details."
    )


def make_client() -> YouTubeClient:
    return YtDlpClient()


def _find(params: FindParams, ctx: CommandContext) -> CommandResult:
    if not params.searches and not params.details:
        raise CommandRefused(
            "no searches and no details leaves nothing to do", hint="drop one flag"
        )
    if params.limit is not None and params.limit < 1:
        raise CommandRefused("limit must be 1 or more", hint="leave it out for a full run")
    settings = load_settings()
    outcome = find_candidates(
        params.avatar_id,
        settings,
        make_client(),
        limit=params.limit,
        new_only=params.new,
        with_details=params.details,
        dry_run=ctx.dry_run,
        now=datetime.now(UTC),
        run_searches=params.searches,
    )
    data = {
        "searches_planned": outcome.searches_planned,
        "searches_run": outcome.searches_run,
        "searches_skipped_as_done": outcome.searches_skipped,
        "candidates_total": outcome.candidates_total,
        "new_this_run": outcome.new_ids,
        "details_skipped_as_rejected": outcome.details_skipped_as_rejected,
        "with_details": outcome.with_details,
        "unavailable": outcome.unavailable,
        "candidates_file": str(outcome.candidates_path),
        "stopped_early": outcome.stopped_early,
        "stop_reason": outcome.stop_reason,
        "errors": outcome.errors,
        "would_run": outcome.would_run if ctx.dry_run else None,
    }
    if outcome.stop_reason == STOP_RATE_LIMITED:
        raise CommandRefused(
            RATE_LIMITED_MESSAGE, hint="progress is saved; nothing needs fixing", data=data
        )
    changes = [
        Change.model_validate(
            {
                "entity": "find",
                "id": path.relative_to(settings.library_dir).as_posix(),
                "field": "file",
                "from": None,
                "to": "written",
            }
        )
        for path in outcome.files_written
    ]
    return CommandResult(data=data, changes=changes)


class SortParams(BaseModel):
    avatar_id: str
    limit: int | None = Field(
        None, description="A trial: sort at most this many candidates, in its own _trial-* folder."
    )
    apply: bool = Field(False, description="Write the sorted videos as sources (after the sort).")


def _file_changes(paths: list[Path], library: Path) -> list[Change]:
    return [
        Change.model_validate(
            {
                "entity": "sort",
                "id": path.relative_to(library).as_posix(),
                "field": "file",
                "from": None,
                "to": "written",
            }
        )
        for path in paths
    ]


def _sort(params: SortParams, ctx: CommandContext) -> CommandResult:
    if params.limit is not None and params.limit < 1:
        raise CommandRefused("limit must be 1 or more", hint="leave it out for a full run")
    if params.apply and params.limit is not None:
        raise CommandRefused(
            "apply does not work with limit", hint="a trial never writes sources; drop 'limit'"
        )
    settings = load_settings()
    sorter = Sorter(params.avatar_id, settings, params.limit, datetime.now(UTC), ctx.dry_run)
    if params.apply:
        outcome = sorter.apply()
        added = outcome.added
        changes = [
            Change.model_validate(
                {"entity": "source", "id": i, "field": "state", "from": None, "to": "written"}
            )
            for i in added.added
        ]
        if added.shared_change:
            changes.append(added.shared_change)
        if added.counts_change:
            changes.append(added.counts_change)
        data: dict[str, Any] = {
            "step": "apply",
            "next_step": "Done. Sources are written; the next stage fetches their transcripts.",
            "kept": outcome.kept,
            "added": added.added,
            "unchanged": len(added.unchanged),
            "refused": [r.model_dump() for r in added.refused],
            "skipped_no_upload_date": outcome.skipped_no_date,
            "talk_limit": outcome.talk_limit,
            "over_limit": {
                "count": len(outcome.over_limit),
                "ids_file": str(outcome.over_limit_file) if outcome.over_limit_file else None,
            },
        }
        changes += _file_changes(sorter.written, settings.library_dir)
        return CommandResult(data=data, changes=changes)
    result = sorter.run()
    data = result.data | {"sort_folder": str(result.root)}
    return CommandResult(
        data=data, changes=_file_changes(result.files_written, settings.library_dir)
    )


def _sort_verify(params: SortParams, ctx: CommandContext) -> Verify | None:
    if not params.apply:
        return None
    report = verify_avatar(params.avatar_id, load_settings())
    return Verify(passed=report.passed, checks=len(report.checks))


class FetchParams(BaseModel):
    avatar_id: str
    limit: int | None = Field(
        None, description="A trial: fetch at most this many, into its own _fetch-trial-* folder."
    )
    source_id: str | None = Field(None, description="Fetch only this one accepted source.")
    rebuild: bool = Field(
        False,
        description="Fetch nothing: make the transcripts again from the saved caption files. "
        "For use after the caption reader changed.",
    )


def _rebuild(params: FetchParams, ctx: CommandContext) -> CommandResult:
    if params.limit is not None:
        raise CommandRefused(
            "'rebuild' and 'limit' do not go together",
            hint="use 'dry_run' to see what would change",
        )
    settings = load_settings()
    outcome = rebuild_transcripts(
        params.avatar_id, settings, source_id=params.source_id, dry_run=ctx.dry_run
    )
    data: dict[str, Any] = {
        "looked_at": outcome.looked_at,
        "rebuilt": len(outcome.rebuilt),
        "rebuilt_sources": outcome.rebuilt,
        "unchanged": outcome.unchanged,
        "skipped_no_word_times": outcome.skipped_no_word_times,
        "skipped_speakers_marked": outcome.skipped_speakers_marked,
        "errors": outcome.errors,
        "next_step": "Run 'source quality': it measures the rebuilt transcripts again.",
    }
    changes = [
        Change.model_validate(
            {"entity": "source", "id": i, "field": "transcript", "from": "old", "to": "rebuilt"}
        )
        for i in outcome.rebuilt
    ]
    return CommandResult(data=data, changes=changes)


def _fetch(params: FetchParams, ctx: CommandContext) -> CommandResult:
    if params.rebuild:
        return _rebuild(params, ctx)
    if params.limit is not None and params.limit < 1:
        raise CommandRefused("limit must be 1 or more", hint="leave it out for a full run")
    settings = load_settings()
    outcome = fetch_captions(
        params.avatar_id,
        settings,
        make_client(),
        limit=params.limit,
        source_id=params.source_id,
        dry_run=ctx.dry_run,
        now=datetime.now(UTC),
    )
    data: dict[str, Any] = {
        "fetched": outcome.fetched,
        "no_captions": outcome.no_captions,
        "unavailable": outcome.unavailable,
        "unavailable_reasons": outcome.unavailable_reasons,
        "still_waiting": outcome.waiting,
        "manual_captions": outcome.manual,
        "automatic_captions": outcome.auto,
        "pieces": outcome.pieces,
        "transcript_hours": round(outcome.seconds / 3600, 2),
        "stopped_early": outcome.stopped_early,
        "stop_reason": outcome.stop_reason,
        "errors": outcome.errors,
        "trial_folder": str(outcome.trial_dir) if outcome.trial_dir else None,
        "would_fetch": outcome.would_fetch if ctx.dry_run else None,
    }
    if outcome.stop_reason == CAPTIONS_RATE_LIMITED:
        raise CommandRefused(
            CAPTIONS_RATE_LIMITED_MESSAGE, hint="progress is saved; nothing needs fixing", data=data
        )
    changes = [
        Change.model_validate(
            {"entity": "source", "id": i, "field": "state", "from": "accepted", "to": state}
        )
        for i, state in outcome.state_changes
    ]
    if outcome.trial_dir is not None:
        changes = _file_changes(outcome.files_written, settings.library_dir)
    return CommandResult(data=data, changes=changes)


def _fetch_verify(params: FetchParams, ctx: CommandContext) -> Verify | None:
    if params.limit is not None:
        return None
    report = verify_avatar(params.avatar_id, load_settings())
    return Verify(passed=report.passed, checks=len(report.checks))


def register(registry: Registry) -> None:
    registry.register(
        Command(
            name="source find",
            summary="Search YouTube for an avatar's public talks and list the candidate videos "
            "with their details. Downloads no video, audio or captions. Goes on where a "
            "stopped run stopped; 'limit' makes a small trial in its own folder.",
            risk="medium",
            changes_data=True,
            params=FindParams,
            handler=_find,
        )
    )
    registry.register(
        Command(
            name="source sort",
            summary="Sort the found videos: rules and an AI worker decide which ones hold the "
            "person speaking. Each call does the next possible step and says in next_step what "
            "must happen before the following call. 'apply' writes the sources at the end; "
            "'limit' makes a small trial in its own folder.",
            risk="medium",
            changes_data=True,
            params=SortParams,
            handler=_sort,
            post_verify=_sort_verify,
        )
    )
    registry.register(
        Command(
            name="source fetch",
            summary="Fetch the captions of the accepted YouTube sources and turn them into "
            "transcripts with times. Downloads no audio or video. Goes on where a stopped run "
            "stopped; 'limit' makes a small trial in its own folder and changes no source. "
            "'rebuild' fetches nothing and makes the transcripts again from the saved captions.",
            risk="medium",
            changes_data=True,
            params=FetchParams,
            handler=_fetch,
            post_verify=_fetch_verify,
        )
    )
