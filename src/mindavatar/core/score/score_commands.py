from pathlib import Path

from pydantic import BaseModel, Field

from mindavatar.core.commands import Command, CommandContext, Registry
from mindavatar.core.index import embedder
from mindavatar.core.result import Change, CommandResult
from mindavatar.core.score.questions import QuestionsBuilder
from mindavatar.core.score.run import ScoreRunner
from mindavatar.core.settings import Settings, load_settings


class ScoreQuestionsParams(BaseModel):
    avatar_id: str
    batch_id: str | None = Field(
        None,
        description="The batch a worker has finished. It must be the one this step waits for; "
        "leave it out to let the step find it.",
    )
    new: bool = Field(
        False,
        description="Make the questions again after a finished run. Without it a finished run "
        "does nothing.",
    )


class AvatarScoreParams(BaseModel):
    avatar_id: str
    batch_id: str | None = Field(
        None,
        description="The batch a worker has finished. It must be the one this step waits for; "
        "leave it out to let the step find it.",
    )
    build_id: str | None = Field(
        None,
        description="Name of the build being scored. Default: a short hash of the avatar's map "
        "folder plus today's date.",
    )
    no_map: bool = Field(
        False,
        description="Make the briefs without map lines (the deliberately worse build). Adds "
        "-nomap to the build id.",
    )
    no_statements: bool = Field(
        False,
        description="Make the briefs without his dated statements (a deliberately worse build "
        "that keeps the map). Adds -nostatements to the build id.",
    )
    new: bool = Field(
        False,
        description="Score the build again after a finished run. Without it a finished run "
        "returns the stored score.",
    )


def _avatar_score(params: AvatarScoreParams, ctx: CommandContext) -> CommandResult:
    settings = load_settings()
    model = embedder.make_embedder()
    outcome = ScoreRunner(
        params.avatar_id,
        settings,
        model,
        batch_id=params.batch_id,
        build_id=params.build_id,
        no_map=params.no_map,
        no_statements=params.no_statements,
        new=params.new,
        dry=ctx.dry_run,
    ).run()
    return CommandResult(
        data=outcome.data,
        changes=_changes(outcome.files_written, settings),
        warnings=list(model.warnings),
    )


def _changes(files: list[Path], settings: Settings) -> list[Change]:
    changes = []
    for path in files:
        shared = path.is_relative_to(settings.avatars_dir)
        root = settings.avatars_dir if shared else settings.library_dir
        changes.append(
            Change.model_validate(
                {
                    "entity": "score",
                    "id": path.relative_to(root).as_posix(),
                    "field": "shared file" if shared else "file",
                    "from": None,
                    "to": "written",
                }
            )
        )
    return changes


def _score_questions(params: ScoreQuestionsParams, ctx: CommandContext) -> CommandResult:
    settings = load_settings()
    outcome = QuestionsBuilder(
        params.avatar_id, settings, batch_id=params.batch_id, new=params.new, dry=ctx.dry_run
    ).run()
    return CommandResult(data=outcome.data, changes=_changes(outcome.files_written, settings))


def register(registry: Registry) -> None:
    registry.register(
        Command(
            name="score questions",
            summary="Make the questions for the fidelity score from the hidden hold-out talks, "
            "in two steps. Step A makes a qa-pairs batch with every hidden talk cut into "
            "windows. After a worker finished the batch, step B writes "
            "library/<id>/score/questions.jsonl: the interviewer's question, the times of "
            "the answer and the answer text copied from the transcript (the person's own "
            "pieces, never from the model). It drops answers under 40 words, bad times and "
            "duplicates from overlapping windows, and reports the counts; the stage needs at "
            "least 100. For a hold-out of book passages (holdout pick with unit 'passage') step "
            "A makes a book-question batch instead: one neutral question per hidden passage, "
            "and step B pairs it with the passage text from the library, dropping a question "
            "that copies six words in a row. The file holds transcript or book text and stays "
            "in the local library.",
            risk="medium",
            changes_data=True,
            params=ScoreQuestionsParams,
            handler=_score_questions,
        )
    )
    registry.register(
        Command(
            name="avatar score",
            summary="Measure the fidelity score of an avatar build, in three steps. Step A puts "
            "each hidden question through the ask brief (only what was said up to the year of "
            "the talk) and makes a score-answer batch. After a worker finished it, step B makes "
            "a score-judge batch: the judge sees the question, the real answer and the avatar's "
            "answer, never the build, in shuffled order. After the judge batch, step C writes "
            "library/<id>/score/runs/<build id>/score.json (questions, mean per axis, overall "
            "0-100, per kind) and report.md. A full build (no no_map, no no_statements) also "
            "writes the shared avatars/<id>/score.json, which the share gate reads. "
            "With no_map the briefs have no map lines; "
            "with no_statements they have no dated statements. The files "
            "hold real answers and stay in the local library.",
            risk="medium",
            changes_data=True,
            params=AvatarScoreParams,
            handler=_avatar_score,
        )
    )
