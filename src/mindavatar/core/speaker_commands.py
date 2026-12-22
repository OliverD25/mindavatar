from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from mindavatar.core.audit import now_utc
from mindavatar.core.commands import Command, CommandContext, CommandRefused, Registry
from mindavatar.core.result import Change, CommandResult, Verify
from mindavatar.core.settings import load_settings
from mindavatar.core.speakers import SpeakersState, speakers_dir
from mindavatar.core.speakers_run import SpeakerMarker, SpeakersOutcome
from mindavatar.core.speakers_sample import sample_passages
from mindavatar.core.verify import verify_avatar


class SpeakersParams(BaseModel):
    avatar_id: str
    limit: int | None = Field(
        None, description="A trial: mark at most this many sources, in its own _trial-* folder."
    )
    source_id: str | None = Field(None, description="Mark only this source.")
    drop_items: bool = Field(
        False,
        description="Take the waiting items of sources that were rejected or lost their "
        "transcript since the batch was made out of the batch, so workers skip them.",
    )


class SampleParams(BaseModel):
    avatar_id: str
    n: int = Field(20, description="How many passages to show.")
    seed: int | None = Field(None, description="The same seed gives the same passages.")
    speaker: Literal["any", "person", "other", "unsure"] = Field(
        "any", description="The mark of the middle piece."
    )


def _changes(outcome: SpeakersOutcome, library: Path) -> list[Change]:
    def change(entity: str, id_: str, field: str, to: str) -> Change:
        return Change.model_validate(
            {"entity": entity, "id": id_, "field": field, "from": None, "to": to}
        )

    if outcome.real_marking:
        changes = [change("source", sid, "speakers", "marked") for sid in outcome.marked]
        written = [p for p in outcome.files_written if p.name == "state.json"]
    else:
        changes = []
        written = outcome.files_written
    return changes + [
        change("speakers", p.relative_to(library).as_posix(), "file", "written") for p in written
    ]


def _speakers(params: SpeakersParams, ctx: CommandContext) -> CommandResult:
    if params.limit is not None and params.limit < 1:
        raise CommandRefused("limit must be 1 or more", hint="leave it out for a full run")
    settings = load_settings()
    marker = SpeakerMarker(
        params.avatar_id,
        settings,
        limit=params.limit,
        source_id=params.source_id,
        now=now_utc(),
        dry=ctx.dry_run,
        drop_items=params.drop_items,
    )
    outcome = marker.run()
    data = outcome.data | {"speakers_folder": str(outcome.root)}
    changes = _changes(outcome, settings.library_dir)
    if data.get("skipped_items"):
        changes.append(
            Change.model_validate(
                {
                    "entity": "batch",
                    "id": str(data["batch_id"]),
                    "field": "skipped_items",
                    "from": None,
                    "to": str(data["skipped_items"]),
                }
            )
        )
    return CommandResult(data=data, changes=changes)


def _speakers_verify(params: SpeakersParams, ctx: CommandContext) -> Verify | None:
    settings = load_settings()
    state_path = speakers_dir(settings, params.avatar_id) / "state.json"
    if params.limit is not None or not state_path.is_file():
        return None
    if SpeakersState.model_validate_json(state_path.read_text(encoding="utf-8")).last_step != "C":
        return None
    report = verify_avatar(params.avatar_id, settings)
    return Verify(passed=report.passed, checks=len(report.checks))


def _sample(params: SampleParams, ctx: CommandContext) -> CommandResult:
    return CommandResult(
        data=sample_passages(
            params.avatar_id, load_settings(), n=params.n, seed=params.seed, speaker=params.speaker
        )
    )


def register(registry: Registry) -> None:
    registry.register(
        Command(
            name="source speakers",
            summary="Mark each transcript piece as the person's own words, someone else's, or "
            "unsure, by a cheap model through a job batch. Does the next possible step on each "
            "call and says in next_step what must happen before the next call: make the batch, "
            "wait for the worker, or write the marks into transcript.jsonl and speakers.json. "
            "A limit makes a trial in its own folder and changes no source. "
            "drop_items takes the waiting items of sources rejected since the batch was made "
            "out of the batch; such sources get no marks.",
            risk="medium",
            changes_data=True,
            params=SpeakersParams,
            handler=_speakers,
            post_verify=_speakers_verify,
        )
    )
    registry.register(
        Command(
            name="source sample",
            summary="Show random passages of three pieces from the marked transcripts, with "
            "their marks and a link to the minute, so the owner can check the marks by eye. "
            "Read only; the same seed gives the same passages.",
            risk="low",
            changes_data=False,
            params=SampleParams,
            handler=_sample,
        )
    )
