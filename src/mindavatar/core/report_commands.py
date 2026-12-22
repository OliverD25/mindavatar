from datetime import datetime
from pathlib import Path

from pydantic import BaseModel

from mindavatar.core.audit import now_utc
from mindavatar.core.commands import Command, CommandContext, Registry
from mindavatar.core.report import LibraryReport, build_report
from mindavatar.core.report_text import render_report_text
from mindavatar.core.result import Change, CommandResult
from mindavatar.core.settings import load_settings


class ReportParams(BaseModel):
    avatar_id: str
    save: bool = False


def _paths(folder: Path, now: datetime) -> list[Path]:
    stamp = now.strftime("%Y%m%d-%H%M%S")
    return [folder / f"{stamp}.md", folder / f"{stamp}.json"]


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def _save(report: LibraryReport, text: str, paths: list[Path]) -> None:
    _write(paths[0], text)
    _write(paths[1], report.model_dump_json(indent=2) + "\n")


def _report(params: ReportParams, ctx: CommandContext) -> CommandResult:
    settings = load_settings()
    now = now_utc()
    report = build_report(params.avatar_id, settings, now=now)
    text = render_report_text(report)
    data = report.model_dump(mode="json") | {"text": text}
    changes: list[Change] = []
    if params.save:
        folder = settings.library_dir / params.avatar_id / "reports"
        paths = _paths(folder, now)
        if not ctx.dry_run:
            _save(report, text, paths)
        changes = [
            Change.model_validate(
                {
                    "entity": "report",
                    "id": params.avatar_id,
                    "field": path.name,
                    "from": None,
                    "to": path.relative_to(settings.library_dir).as_posix(),
                }
            )
            for path in paths
        ]
    return CommandResult(data=data, changes=changes)


def register(registry: Registry) -> None:
    registry.register(
        Command(
            name="source report",
            summary="Report the state of an avatar's library in numbers: sources by state, "
            "kind and year, transcripts, speaker marks, the person's own words per year, "
            "the finder, and what is still missing. Reads only; with save it also writes "
            "a report to the avatar's reports folder.",
            risk="low",
            changes_data=True,
            params=ReportParams,
            handler=_report,
        )
    )
