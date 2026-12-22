import json
from collections import defaultdict
from typing import Any

from pydantic import BaseModel

from mindavatar.core.beliefmap import guard
from mindavatar.core.beliefmap.inputs import StatementRow
from mindavatar.core.beliefmap.kinds import DigestIn, DigestOut, DigestStatement
from mindavatar.core.mindfile import Source
from mindavatar.core.model.batches import JobItem

MAX_WORDS = 6000
KINDS = ("beliefs", "mental_models", "examples", "style", "topics")


class DigestEntry(BaseModel):
    source_id: str
    date: str
    talk_kind: str
    kind: str
    text: str
    cites: list[int | None]


def _words(text: str) -> int:
    return len(text.split())


def split_statements(rows: list[StatementRow]) -> list[list[StatementRow]]:
    """Cut one talk into parts of about MAX_WORDS words, in the order of the talk."""
    ordered = sorted(rows, key=lambda r: (r.start_s is None, r.start_s or 0.0))
    parts: list[list[StatementRow]] = []
    count = 0
    for row in ordered:
        size = _words(row.text)
        if parts and count + size <= MAX_WORDS:
            parts[-1].append(row)
            count += size
        else:
            parts.append([row])
            count = size
    return parts


def digest_items(
    person: str, usable: dict[str, Source], statements: list[StatementRow]
) -> list[JobItem]:
    by_source: dict[str, list[StatementRow]] = defaultdict(list)
    for row in statements:
        if row.source_id in usable:
            by_source[row.source_id].append(row)
    items: list[JobItem] = []
    for sid in sorted(by_source, key=lambda s: (usable[s].date, s)):
        source = usable[sid]
        parts = split_statements(by_source[sid])
        for number, part in enumerate(parts, start=1):
            payload = DigestIn(
                person=person,
                source_id=sid,
                title=source.title,
                date=source.date.isoformat(),
                talk_kind=source.talk_kind,
                part=number,
                parts=len(parts),
                statements=[DigestStatement(id=r.id, start_s=r.start_s, text=r.text) for r in part],
            )
            items.append(JobItem(item_id=f"{sid}.{number}", input=payload.model_dump(mode="json")))
    return items


def clean_digest(item_input: dict[str, Any], out: DigestOut) -> tuple[list[DigestEntry], int]:
    """Keep the entries whose cites point at statements of this item. Count the dropped ones."""
    given = DigestIn.model_validate(item_input)
    starts = {None if s.start_s is None else int(s.start_s) for s in given.statements}
    kept: list[DigestEntry] = []
    dropped = 0
    for kind in KINDS:
        for entry in getattr(out, kind):
            seconds: list[int | None] = []
            for cite in entry.cites:
                key = None if cite.start_s is None else int(cite.start_s)
                if cite.source_id == given.source_id and key in starts and key not in seconds:
                    seconds.append(key)
            if not seconds or guard.has_long_quote(entry.text):
                dropped += 1
                continue
            kept.append(
                DigestEntry(
                    source_id=given.source_id,
                    date=given.date,
                    talk_kind=given.talk_kind,
                    kind=kind,
                    text=" ".join(entry.text.split()),
                    cites=seconds,
                )
            )
    return kept, dropped


def digests_text(entries: list[DigestEntry]) -> str:
    return "".join(
        json.dumps(e.model_dump(mode="json"), ensure_ascii=False) + "\n" for e in entries
    )


def read_digests(text: str) -> list[DigestEntry]:
    return [DigestEntry.model_validate_json(line) for line in text.split("\n") if line.strip()]
