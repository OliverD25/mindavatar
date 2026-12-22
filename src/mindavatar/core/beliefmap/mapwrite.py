from collections.abc import Sequence

from mindavatar.core.beliefmap.digest import DigestEntry
from mindavatar.core.beliefmap.kinds import MapWriteIn
from mindavatar.core.model.batches import JobItem

CAP_CHARS = 60_000
SECTIONS = ("beliefs", "mental-models", "style", "timeline")
HEADINGS = {
    "beliefs": "# Beliefs",
    "mental-models": "# Mental models",
    "style": "# Style",
    "timeline": "# Timeline",
}
# Which digest lists feed which map file. Examples illustrate the mental models; the timeline
# reads what he held and what he talked about.
FEEDS = {
    "beliefs": ("beliefs",),
    "mental-models": ("mental_models", "examples"),
    "style": ("style",),
    "timeline": ("beliefs", "topics"),
}


def token(source_id: str, seconds: int | None) -> str:
    return f"[src:{source_id}]" if seconds is None else f"[src:{source_id}@{seconds}]"


def render_entry(entry: DigestEntry) -> str:
    tokens = " ".join(token(entry.source_id, s) for s in entry.cites)
    return f"{entry.date} | {entry.talk_kind} | {entry.text} {tokens}"


def pack(lines: Sequence[str], cap: int | None = None) -> list[list[str]]:
    """Cut lines, in order, into groups of at most cap characters (a long line stands alone)."""
    cap = CAP_CHARS if cap is None else cap
    groups: list[list[str]] = []
    size = 0
    for line in lines:
        if groups and size + len(line) + 1 <= cap:
            groups[-1].append(line)
            size += len(line) + 1
        else:
            groups.append([line])
            size = len(line) + 1
    return groups


def first_round_items(
    person: str, section: str, entries: list[DigestEntry], cap: int | None = None
) -> list[JobItem]:
    """Items of one section for the first pass: the notes in date order, cut by size."""
    wanted = FEEDS[section]
    chosen = sorted(
        (e for e in entries if e.kind in wanted), key=lambda e: (e.date, e.source_id, e.text)
    )
    rendered = [render_entry(e) for e in chosen]
    groups = pack(rendered, cap)
    items: list[JobItem] = []
    for number, group in enumerate(groups, start=1):
        dates = [line.split(" | ", 1)[0] for line in group]
        payload = MapWriteIn.model_validate(
            {
                "person": person,
                "section": section,
                "round": 1,
                "part": number,
                "parts": len(groups),
                "span": f"{dates[0]} to {dates[-1]}",
                "input_kind": "digest-entries",
                "entries": group,
            }
        )
        items.append(JobItem(item_id=f"{section}.{number}", input=payload.model_dump(mode="json")))
    return items


def bundle(groups: list[list[str]], cap: int | None = None) -> list[list[list[str]]]:
    """Join written groups into bundles for the next merge pass.

    A bundle holds at least two groups, even when that is over the cap, so every pass shrinks
    the number of groups and the merge always ends.
    """
    cap = CAP_CHARS if cap is None else cap
    bundles: list[list[list[str]]] = []
    size = 0
    for group in groups:
        group_size = sum(len(line) + 1 for line in group)
        if bundles and (len(bundles[-1]) < 2 or size + group_size <= cap):
            bundles[-1].append(group)
            size += group_size
        else:
            bundles.append([group])
            size = group_size
    return bundles


def merge_item(
    person: str, section: str, round_no: int, number: int, parts: int, lines: list[str]
) -> JobItem:
    payload = MapWriteIn.model_validate(
        {
            "person": person,
            "section": section,
            "round": round_no,
            "part": number,
            "parts": parts,
            "span": "merge of earlier parts",
            "input_kind": "written-lines",
            "entries": lines,
        }
    )
    return JobItem(item_id=f"{section}.{number}", input=payload.model_dump(mode="json"))


def file_text(section: str, lines: list[str]) -> str:
    body = "\n".join(lines) if lines else "No claims found in the sources."
    return f"{HEADINGS[section]}\n\n{body}\n"
