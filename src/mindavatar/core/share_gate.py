"""The share gate: the five points of constitution section 7, one check each.

The rules are written for people in docs/mind-file-format.md, "The share gate".
"""

import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import yaml

from mindavatar.core.label import LABEL
from mindavatar.core.mindfile import MindFileError, Quote, Score, Source, extract_citations
from mindavatar.core.mindfile.load import MAP_FILES, read_jsonl
from mindavatar.core.settings import Settings
from mindavatar.core.verify import MAX_QUOTED_CHARS_PER_SOURCE, is_book_file_url
from mindavatar.core.verify_report import Check, VerifyReport, judge

MAX_QUOTE_WORDS = 50
MAX_FIELD_WORDS = 120
MAX_ID_FIELD_WORDS = 3
MAX_MANIFEST_WORDS = 300
MAX_MAP_LINE_CHARS = 300
MAX_UNCITED_MAP_WORDS = 120

ALLOWED_FILES = frozenset(
    {
        "avatar.yaml",
        "sources.jsonl",
        "quotes.jsonl",
        "score.json",
        "holdout.json",
        "speakers.jsonl",
        *(f"map/{name}" for name in MAP_FILES.values()),
    }
)
PUBLIC_DOMAIN_FILES = ALLOWED_FILES | {"statements.jsonl"}
# These hold ids, dates and numbers only, so any sentence in them is text that does not belong.
ID_ONLY_FILES = frozenset({"holdout.json", "speakers.jsonl"})

_CITATION = re.compile(r"\[src:[^\]]*\]")
_ENTRY_PREFIX = re.compile(r"^\d{4}-\d{2}-\d{2} \| [a-z-]+ \| ")


def _manifest(root: Path) -> dict[str, Any]:
    try:
        data = yaml.safe_load((root / "avatar.yaml").read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError):
        return {}
    return data if isinstance(data, dict) else {}


def _score_check(root: Path) -> Check:
    path = root / "score.json"
    problems = []
    message = ""
    if not path.is_file():
        problems = ["no score.json: run 'avatar score' until it writes one"]
    else:
        try:
            score = Score.model_validate_json(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            problems = [f"{path}: not a valid score record"]
        else:
            if score.questions < 1:
                problems = [f"{path}: the score was measured on no questions"]
            message = (
                f"score {score.score * 100:.1f} of 100 on {score.questions} questions, {score.date}"
            )
    return judge("fidelity-score", problems, message)


def _source_check(root: Path, sources: list[Source], error: str | None) -> Check:
    if error:
        return judge("source-list", [error], "")
    if not sources:
        return judge("source-list", ["sources.jsonl is empty"], "")
    problems = [
        f"source '{s.id}' has no link (http, https or a book's file: name)"
        for s in sources
        if not s.url.startswith(("http://", "https://")) and not is_book_file_url(s)
    ]
    return judge("source-list", problems, f"{len(sources)} sources, each with a link")


def _strings(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield from _strings(key)
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)


def _records(name: str, text: str) -> Iterator[Any]:
    if name.endswith(".jsonl"):
        for line in text.split("\n"):
            if line.strip():
                yield json.loads(line)
    elif name.endswith(".json"):
        yield json.loads(text)
    else:
        yield yaml.safe_load(text)


def _map_problems(name: str, text: str) -> list[str]:
    problems = []
    uncited_words = 0
    for number, line in enumerate(text.split("\n"), start=1):
        claim = _ENTRY_PREFIX.sub("", _CITATION.sub("", line).strip()).strip()
        if len(claim) > MAX_MAP_LINE_CHARS:
            problems.append(
                f"{name}:{number}: line of {len(claim)} characters, "
                f"the limit is {MAX_MAP_LINE_CHARS}"
            )
        if not extract_citations(line):
            uncited_words += len(line.split())
    if uncited_words > MAX_UNCITED_MAP_WORDS:
        problems.append(
            f"{name}: {uncited_words} words on lines with no citation, "
            f"the limit is {MAX_UNCITED_MAP_WORDS}"
        )
    return problems


def _file_problems(root: Path, name: str) -> list[str]:
    try:
        text = (root / name).read_text(encoding="utf-8")
        if name.endswith(".md"):
            return _map_problems(name, text)
        longest = max(
            (len(s.split()) for record in _records(name, text) for s in _strings(record)),
            default=0,
        )
    except (OSError, ValueError, yaml.YAMLError):
        return [f"{name}: could not be read, so it could not be checked"]
    limit = MAX_ID_FIELD_WORDS if name in ID_ONLY_FILES else MAX_FIELD_WORDS
    problems = []
    if longest > limit:
        problems.append(f"{name}: a text of {longest} words, the limit is {limit}")
    # Comments in the YAML are not values, so the whole file is counted too.
    if name == "avatar.yaml" and len(text.split()) > MAX_MANIFEST_WORDS:
        problems.append(f"{name}: over {MAX_MANIFEST_WORDS} words")
    return problems


def _quote_problems(root: Path, sources: list[Source]) -> list[str]:
    try:
        quotes = read_jsonl(root / "quotes.jsonl", Quote)
    except MindFileError as error:
        return [str(error)]
    by_id = {s.id: s for s in sources}
    problems = []
    totals: dict[str, int] = {}
    for quote in quotes:
        words = len(quote.text.split())
        if words > MAX_QUOTE_WORDS:
            problems.append(f"quote '{quote.id}' has {words} words, the limit is {MAX_QUOTE_WORDS}")
        source = by_id.get(quote.source_id)
        if source is None or not (
            source.url.startswith(("http://", "https://")) or is_book_file_url(source)
        ):
            problems.append(f"quote '{quote.id}' has no link to its source")
        elif source.rights == "copyrighted":
            totals[source.id] = totals.get(source.id, 0) + len(quote.text)
    problems += [
        f"quotes of copyrighted source '{sid}' total {total} characters, "
        f"the limit is {MAX_QUOTED_CHARS_PER_SOURCE}"
        for sid, total in totals.items()
        if total > MAX_QUOTED_CHARS_PER_SOURCE
    ]
    return problems


def _full_text_check(root: Path, sources: list[Source]) -> Check:
    names = sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file())
    public = _manifest(root).get("rights") == "public-domain"
    allowed = PUBLIC_DOMAIN_FILES if public else ALLOWED_FILES
    problems = [f"{name}: this file may not be shared" for name in names if name not in allowed]
    if public:
        # The manifest's word alone is not enough to share full text.
        copyrighted = [s.id for s in sources if s.rights != "public-domain"]
        if copyrighted or not sources:
            problems.append(
                f"rights is public-domain, but {len(copyrighted)} of {len(sources)} sources "
                "are not marked public-domain"
            )
        ok = "public-domain avatar: every source is public-domain, full text is allowed"
    else:
        for name in names:
            if name in allowed:
                problems += _file_problems(root, name)
        problems += _quote_problems(root, sources)
        ok = "only allowed files, short linked quotes, no long runs of text"
    return judge("no-full-text", problems, ok)


def check_avatar(avatar_id: str, settings: Settings) -> VerifyReport:
    root = settings.avatars_dir / avatar_id
    sources: list[Source] = []
    error = None
    try:
        sources = read_jsonl(root / "sources.jsonl", Source)
    except MindFileError as problem:
        error = str(problem)
    manifest = _manifest(root)
    note = manifest.get("public_figure_note")
    checks = [
        _score_check(root),
        _source_check(root, sources, error),
        judge(
            "label",
            [] if manifest.get("label") == LABEL else ["avatar.yaml lacks the exact fixed label"],
            "the label is the fixed label",
        ),
        _full_text_check(root, sources),
        judge(
            "public-figure",
            []
            if isinstance(note, str) and note.strip()
            else ["avatar.yaml has no public_figure_note"],
            f"public figure: {note}",
        ),
    ]
    return VerifyReport(avatar_id=avatar_id, checks=checks)
