from pydantic import BaseModel, Field

from mindavatar.core.commands import Command, CommandContext, Registry
from mindavatar.core.result import Change, CommandResult, Verify
from mindavatar.core.settings import load_settings
from mindavatar.core.statements import build_statements
from mindavatar.core.verify import verify_avatar


class StatementsParams(BaseModel):
    avatar_id: str
    source_id: str | None = Field(
        None, description="A test run on one source; it writes to its own statements.test-* file."
    )


def _build(params: StatementsParams, ctx: CommandContext) -> CommandResult:
    settings = load_settings()
    outcome = build_statements(
        params.avatar_id, settings, source_id=params.source_id, dry_run=ctx.dry_run
    )
    data = {
        "statements": outcome.statements,
        "words": outcome.words,
        "sources_used": len(outcome.sources_used),
        "dropped_short": outcome.dropped_short,
        "skipped": {reason: len(ids) for reason, ids in sorted(outcome.skipped.items())},
        "skipped_ids": {reason: ids for reason, ids in sorted(outcome.skipped.items())}
        if params.source_id
        else None,
        "file": str(outcome.path) if outcome.path else None,
    }
    changes = []
    if outcome.path is not None:
        changes.append(
            Change.model_validate(
                {
                    "entity": "statements",
                    "id": outcome.path.name,
                    "field": "file",
                    "from": None,
                    "to": outcome.statements,
                }
            )
        )
    return CommandResult(data=data, changes=changes)


def _post_verify(params: StatementsParams, ctx: CommandContext) -> Verify | None:
    if params.source_id is not None:
        return None
    report = verify_avatar(params.avatar_id, load_settings())
    return Verify(passed=report.passed, checks=len(report.checks))


def register(registry: Registry) -> None:
    registry.register(
        Command(
            name="statements build",
            summary="Cut the person's own turns into dated statements: consecutive pieces joined "
            "until another speaker, a gap over 8 seconds or 150 words; under 8 words dropped. "
            "Reads only good, speaker-marked, not held-out, not rejected sources. A public-domain "
            "text of his own ('book own') gives one statement per numbered section. A source id "
            "makes a test run in its own file.",
            risk="medium",
            changes_data=True,
            params=StatementsParams,
            handler=_build,
            post_verify=_post_verify,
        )
    )
