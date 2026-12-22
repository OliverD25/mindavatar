from pathlib import Path

from mindavatar.core.mindfile import MindFileError, SharedAvatar, load_local
from mindavatar.core.verify_report import Check, at, judge, record_lines, skipped

LOCAL_CHECKS = (
    "local-loads",
    "local-folders-match-meta",
    "local-statements-sources",
    "quotes-in-statements",
)


def _collapse(text: str) -> str:
    return " ".join(text.split())


def local_checks(local_dir: Path, shared_dir: Path, shared: SharedAvatar | None) -> list[Check]:
    if not local_dir.is_dir():
        return [skipped(n, f"no local part at {local_dir}") for n in LOCAL_CHECKS]
    try:
        local = load_local(local_dir)
    except MindFileError as error:
        loads = Check(name="local-loads", status="fail", message=str(error))
        return [loads, *[skipped(n, "the local part did not load") for n in LOCAL_CHECKS[1:]]]
    loads = judge("local-loads", [], f"{local_dir} loads")
    if shared is None:
        return [loads, *[skipped(n, "the shared part did not load") for n in LOCAL_CHECKS[1:]]]

    sources = {s.id: s for s in shared.sources}
    problems: list[str] = []
    for folder, local_source in local.sources.items():
        meta_path = local_dir / "sources" / folder / "meta.json"
        if local_source.meta.id != folder:
            problems.append(f"{meta_path}: folder is '{folder}' but id is '{local_source.meta.id}'")
        elif folder not in sources and local_source.meta.state not in ("candidate", "rejected"):
            problems.append(
                f"{meta_path}: source '{folder}' is '{local_source.meta.state}' "
                "but is not in sources.jsonl"
            )
    for source_id in sources:
        if source_id not in local.sources:
            problems.append(
                f"{shared_dir / 'sources.jsonl'}: source '{source_id}' has no folder in {local_dir}"
            )
    folders = judge(
        "local-folders-match-meta",
        problems,
        "source folders match their meta.json and sources.jsonl",
    )

    statements_path = local_dir / "statements.jsonl"
    lines = record_lines(statements_path)
    problems = []
    for i, statement in enumerate(local.statements):
        source = sources.get(statement.source_id)
        where = at(statements_path, lines, i)
        if source is None:
            problems.append(f"{where}: source '{statement.source_id}' is not in sources.jsonl")
        elif source.role != "own-words":
            problems.append(f"{where}: source '{statement.source_id}' has role '{source.role}'")
    statement_sources = judge(
        "local-statements-sources", problems, "every statement comes from an own-words source"
    )

    texts = [_collapse(s.text) for s in local.statements]
    quotes_path = shared_dir / "quotes.jsonl"
    lines = record_lines(quotes_path)
    problems = [
        f"{at(quotes_path, lines, i)}: quote '{q.id}' is not in any statement"
        for i, q in enumerate(shared.quotes)
        if not any(_collapse(q.text) in text for text in texts)
    ]
    found = judge("quotes-in-statements", problems, "every quote is an exact part of a statement")
    return [loads, folders, statement_sources, found]
