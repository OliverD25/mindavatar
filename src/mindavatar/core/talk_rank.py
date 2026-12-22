from collections import defaultdict
from dataclasses import dataclass

import yaml

from mindavatar.core.commands import CommandRefused
from mindavatar.core.index.weights import effective_kind
from mindavatar.core.settings import Settings

DEFAULT_TALK_LIMIT = 300

# Owner decision 2026-12-16: interviews and podcasts are the better sign of what a
# person thinks, then panels, then keynotes and the rest.
_TIER = {"interview": 0, "podcast": 0, "panel": 1}
_OTHER_TIER = 2


@dataclass(frozen=True)
class RankItem:
    id: str
    title: str
    talk_kind: str | None
    year: int
    duration_s: float | None


def best_talks(
    items: list[RankItem], limit: int, skip: frozenset[str] = frozenset()
) -> list[RankItem]:
    """The best `limit` talks: by kind, then spread over the years, longer first.

    Talks in `skip` (extra copies of an event) never take a place.
    """
    tiers: dict[int, list[RankItem]] = defaultdict(list)
    for item in items:
        if item.id in skip:
            continue
        kind = effective_kind(item.title, item.talk_kind)
        tiers[_TIER.get(kind, _OTHER_TIER)].append(item)
    chosen: list[RankItem] = []
    for tier in sorted(tiers):
        by_year: dict[int, list[RankItem]] = defaultdict(list)
        for item in tiers[tier]:
            by_year[item.year].append(item)
        for talks in by_year.values():
            talks.sort(key=lambda t: (-(t.duration_s or 0.0), t.id))
        depth = 0
        while len(chosen) < limit and any(len(t) > depth for t in by_year.values()):
            for year in sorted(by_year):
                if len(chosen) >= limit:
                    break
                if len(by_year[year]) > depth:
                    chosen.append(by_year[year][depth])
            depth += 1
    return chosen


def read_talk_limit(avatar_id: str, settings: Settings) -> int:
    path = settings.avatars_dir / avatar_id / "avatar.yaml"
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as error:
        raise CommandRefused(f"{path}: cannot be read ({error})") from error
    value = data.get("talk_limit") if isinstance(data, dict) else None
    if value is None:
        return DEFAULT_TALK_LIMIT
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise CommandRefused(
            f"{path}: talk_limit must be a whole number, 1 or more", hint="fix avatar.yaml"
        )
    return value
