from pathlib import Path
from typing import Any

import yaml

from mindavatar.core.holdout import holdout_check
from mindavatar.core.label import LABEL
from mindavatar.core.mindfile import (
    MindFileError,
    SharedAvatar,
    Source,
    extract_citations,
    load_shared,
)
from mindavatar.core.settings import Settings
from mindavatar.core.verify_local import local_checks
from mindavatar.core.verify_report import Check, VerifyReport, at, judge, record_lines, skipped

MAX_QUOTED_CHARS_PER_SOURCE = 1500

SHARED_CHECKS = (
    "quote-sources-exist",
    "quote-sources-own-words",
    "map-citations-exist",
    "source-urls",
    "statements-only-public-domain",
    "copyrighted-quote-limit",
    "counts-match",
)
MAP_NAMES = ("beliefs", "mental-models", "style", "timeline")


def is_book_file_url(source: Source) -> bool:
    # A book is a local file: "file:<file name>", never a path, so no local folder is shared.
    name = source.url.removeprefix("file:")
    return (
        source.kind == "book"
        and source.url.startswith("file:")
        and bool(name)
        and not any(c in name for c in "/\\:")
    )


def _raw_manifest(path: Path) -> dict[str, Any] | None:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError):
        return None
    return data if isinstance(data, dict) else None


def _manifest_checks(avatar_id: str, manifest_path: Path) -> list[Check]:
    raw = _raw_manifest(manifest_path)
    if raw is None:
        why = f"{manifest_path} could not be read"
        return [skipped("folder-matches-id", why), skipped("label-is-fixed", why)]
    found = raw.get("id")
    folder = judge(
        "folder-matches-id",
        []
        if found == avatar_id
        else [f"{manifest_path}: id is '{found}' but the folder is '{avatar_id}'"],
        f"folder name and id are both '{avatar_id}'",
    )
    label = judge(
        "label-is-fixed",
        [] if raw.get("label") == LABEL else [f"{manifest_path}: label is not the fixed label"],
        "the label is the fixed label",
    )
    return [folder, label]


def _shared_checks(root: Path, avatar: SharedAvatar) -> list[Check]:
    sources = {s.id: s for s in avatar.sources}
    quotes_path = root / "quotes.jsonl"
    quote_lines = record_lines(quotes_path)

    missing, wrong_role = [], []
    for i, quote in enumerate(avatar.quotes):
        source = sources.get(quote.source_id)
        where = at(quotes_path, quote_lines, i)
        if source is None:
            missing.append(
                f"{where}: quote '{quote.id}' points at unknown source '{quote.source_id}'"
            )
        elif source.role != "own-words":
            wrong_role.append(
                f"{where}: quote '{quote.id}' is from '{quote.source_id}' (role '{source.role}')"
            )

    unknown_citations = []
    for name in MAP_NAMES:
        path = root / "map" / f"{name}.md"
        text = getattr(avatar.map, name.replace("-", "_"))
        for number, line in enumerate(text.split("\n"), start=1):
            for citation in extract_citations(line):
                if citation.source_id not in sources:
                    unknown_citations.append(
                        f"{path}:{number}: citation to unknown source '{citation.source_id}'"
                    )

    sources_path = root / "sources.jsonl"
    source_lines = record_lines(sources_path)
    bad_urls = [
        f"{at(sources_path, source_lines, i)}: url of '{s.id}' must start with http:// or https://"
        for i, s in enumerate(avatar.sources)
        if not s.url.startswith(("http://", "https://")) and not is_book_file_url(s)
    ]

    statements_problems: list[str] = []
    statements_path = root / "statements.jsonl"
    if avatar.statements is not None:
        if avatar.manifest.rights != "public-domain":
            statements_problems.append(
                f"{statements_path}: only rights 'public-domain' may share statements"
            )
        else:
            lines = record_lines(statements_path)
            for i, s in enumerate(avatar.statements):
                source = sources.get(s.source_id)
                if source is None or source.rights != "public-domain":
                    statements_problems.append(
                        f"{at(statements_path, lines, i)}: "
                        f"source '{s.source_id}' is not public-domain"
                    )

    totals: dict[str, int] = {}
    for quote in avatar.quotes:
        totals[quote.source_id] = totals.get(quote.source_id, 0) + len(quote.text)
    too_long = [
        f"{quotes_path}: quotes of copyrighted source '{sid}' total {total} characters, "
        f"the limit is {MAX_QUOTED_CHARS_PER_SOURCE}"
        for sid, total in totals.items()
        if sid in sources
        and sources[sid].rights == "copyrighted"
        and total > MAX_QUOTED_CHARS_PER_SOURCE
    ]

    counts = avatar.manifest.counts
    manifest_path = root / "avatar.yaml"
    if counts is None:
        counts_check = skipped("counts-match", "avatar.yaml has no counts")
    else:
        counts_check = judge(
            "counts-match",
            []
            if counts.sources == len(avatar.sources)
            else [
                f"{manifest_path}: counts.sources is {counts.sources}, "
                f"sources.jsonl has {len(avatar.sources)}"
            ],
            "counts.sources equals the number of sources",
        )

    return [
        judge("quote-sources-exist", missing, "every quote points at a known source"),
        judge("quote-sources-own-words", wrong_role, "every quote is from an own-words source"),
        judge(
            "map-citations-exist", unknown_citations, "every map citation points at a known source"
        ),
        judge("source-urls", bad_urls, "every source url is http or https"),
        judge(
            "statements-only-public-domain",
            statements_problems,
            "no shared statements, or all are public-domain",
        ),
        judge(
            "copyrighted-quote-limit",
            too_long,
            f"no copyrighted source has over {MAX_QUOTED_CHARS_PER_SOURCE} quoted characters",
        ),
        counts_check,
    ]


def verify_avatar(avatar_id: str, settings: Settings) -> VerifyReport:
    root = settings.avatars_dir / avatar_id
    checks = _manifest_checks(avatar_id, root / "avatar.yaml")
    avatar: SharedAvatar | None = None
    try:
        avatar = load_shared(root)
        checks.insert(0, judge("shared-loads", [], f"{root} loads"))
        checks += _shared_checks(root, avatar)
    except MindFileError as error:
        checks.insert(0, Check(name="shared-loads", status="fail", message=str(error)))
        checks += [skipped(n, "the shared part did not load") for n in SHARED_CHECKS]
    if (holdout := holdout_check(root, avatar)) is not None:
        checks.append(holdout)
    checks += local_checks(settings.library_dir / avatar_id, root, avatar)
    return VerifyReport(avatar_id=avatar_id, checks=checks)
