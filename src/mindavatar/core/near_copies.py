import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date

# Two uploads of one event are close in date and say mostly the same words.
MAX_DAYS_APART = 2
SHINGLE_WORDS = 8
JACCARD_MIN = 0.5
CONTAINED_MIN = 0.6
# A talk with fewer shingles than this is too short to prove a copy.
MIN_SHINGLES = 20

_WORD = re.compile(r"\w+")


@dataclass(frozen=True)
class CopyGroup:
    keep: str
    copies: tuple[str, ...]
    words: dict[str, int]


@dataclass(frozen=True)
class _Talk:
    id: str
    day: int
    words: int
    shingles: frozenset[tuple[str, ...]]


def _shingles(words: list[str]) -> frozenset[tuple[str, ...]]:
    return frozenset(
        tuple(words[i : i + SHINGLE_WORDS]) for i in range(len(words) - SHINGLE_WORDS + 1)
    )


def _same_event(a: _Talk, b: _Talk) -> bool:
    if abs(a.day - b.day) > MAX_DAYS_APART:
        return False
    small, large = (a, b) if len(a.shingles) <= len(b.shingles) else (b, a)
    if len(small.shingles) < MIN_SHINGLES:
        return False
    shared = len(small.shingles & large.shingles)
    if shared / len(small.shingles) >= CONTAINED_MIN:
        return True
    return shared / (len(a.shingles) + len(b.shingles) - shared) >= JACCARD_MIN


def find_copy_groups(
    dates: dict[str, date], statements: Iterable[tuple[str, str]]
) -> list[CopyGroup]:
    """Groups of talks that are uploads of one event, by date and by the person's own text.

    `statements` are (source_id, text) pairs. Only groups of 2 or more are returned,
    each with the talk to keep: the most person words, ties by the earliest id.
    """
    texts: dict[str, list[str]] = {sid: [] for sid in dates}
    for source_id, text in statements:
        if source_id in texts:
            texts[source_id].append(text)
    talks: list[_Talk] = []
    for sid in sorted(dates):
        words = _WORD.findall(" ".join(texts[sid]).lower())
        talks.append(_Talk(sid, dates[sid].toordinal(), len(words), _shingles(words)))
    talks.sort(key=lambda t: (t.day, t.id))
    parent = {t.id: t.id for t in talks}

    def root(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for i, a in enumerate(talks):
        for b in talks[i + 1 :]:
            if b.day - a.day > MAX_DAYS_APART:
                break
            if root(a.id) != root(b.id) and _same_event(a, b):
                parent[root(b.id)] = root(a.id)
    members: dict[str, list[_Talk]] = {}
    for t in talks:
        members.setdefault(root(t.id), []).append(t)
    groups: list[CopyGroup] = []
    for group in members.values():
        if len(group) < 2:
            continue
        ranked = sorted(group, key=lambda t: (-t.words, t.id))
        groups.append(
            CopyGroup(
                ranked[0].id,
                tuple(sorted(t.id for t in ranked[1:])),
                {t.id: t.words for t in ranked},
            )
        )
    return sorted(groups, key=lambda g: (-len(g.copies), g.keep))


def dropped_copies(groups: list[CopyGroup]) -> frozenset[str]:
    return frozenset(c for g in groups for c in g.copies)
