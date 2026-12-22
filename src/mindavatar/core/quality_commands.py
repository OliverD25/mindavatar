from statistics import median

from pydantic import BaseModel

from mindavatar.core.audit import now_utc
from mindavatar.core.commands import Command, CommandContext, Registry
from mindavatar.core.result import Change, CommandResult
from mindavatar.core.settings import load_settings
from mindavatar.core.transcript_quality import check_quality


class QualityParams(BaseModel):
    avatar_id: str
    source_id: str | None = None


def _quality(params: QualityParams, ctx: CommandContext) -> CommandResult:
    outcome = check_quality(
        params.avatar_id,
        load_settings(),
        source_id=params.source_id,
        dry_run=ctx.dry_run,
        now=now_utc(),
    )
    good = [r for r in outcome.reports.values() if r.mark == "good"]
    poor = {sid: r.reasons for sid, r in sorted(outcome.reports.items()) if r.mark == "poor"}
    data = {
        "measured": len(outcome.measured),
        "skipped_current": len(outcome.skipped),
        "good": len(good),
        "poor": len(poor),
        "no_transcript": len(outcome.no_transcript),
        "poor_sources": [{"id": sid, "reasons": reasons} for sid, reasons in poor.items()],
        "median_words_per_minute": median(r.words_per_minute for r in good) if good else None,
        "median_coverage": median(r.coverage for r in good if r.coverage is not None)
        if any(r.coverage is not None for r in good)
        else None,
    }
    changes = [
        Change.model_validate(
            {
                "entity": "source",
                "id": sid,
                "field": "quality",
                "from": None,
                "to": outcome.reports[sid].mark,
            }
        )
        for sid in outcome.measured
    ]
    return CommandResult(data=data, changes=changes)


def register(registry: Registry) -> None:
    registry.register(
        Command(
            name="source quality",
            summary="Mark each transcript good or poor by simple measures (words, coverage, "
            "speech rate, repeats, tags, language) and write quality.json. Counts good and "
            "poor over every source with a transcript; sources with a current quality.json "
            "are skipped.",
            risk="low",
            changes_data=True,
            params=QualityParams,
            handler=_quality,
        )
    )
