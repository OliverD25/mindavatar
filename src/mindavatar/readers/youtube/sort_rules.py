import json
import re
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ValidationError

from mindavatar.core.commands import CommandRefused
from mindavatar.readers.youtube.find import Candidate
from mindavatar.readers.youtube.sort_kind import SortOut

VerdictName = Literal["accepted", "rejected", "doubtful"]
DecidedBy = Literal["rule", "model-pass-1", "model-pass-2", "copy-check"]
_WORD = re.compile(r"[^\W\d_]{3,}")


class SortRules(BaseModel):
    min_duration_s: float = 180
    clip_reject_under_s: float = 600
    trusted_channels: list[str] = []
    blocked_channels: list[str] = []
    blocked_title_words: list[str] = []
    copy_duration_tolerance_s: float = 3
    copy_title_overlap: float = 0.6


class SortVerdict(BaseModel):
    video_id: str
    verdict: VerdictName
    reason: str
    kind: str | None = None
    decided_by: DecidedBy
    copy_of: str | None = None


def load_rules(path: Path, *, create: bool) -> SortRules:
    if path.is_file():
        try:
            return SortRules.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
        except (yaml.YAMLError, ValidationError) as err:
            raise CommandRefused(
                f"{path} is not a valid rules file: {err}",
                hint="fix the file by hand, or delete it to get the defaults back",
            ) from err
    rules = SortRules()
    if create:
        path.parent.mkdir(parents=True, exist_ok=True)
        text = yaml.safe_dump(rules.model_dump(), sort_keys=False, allow_unicode=True)
        with path.open("w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
    return rules


def _fold(names: list[str]) -> set[str]:
    return {n.strip().casefold() for n in names if n.strip()}


def is_trusted(candidate: Candidate, rules: SortRules) -> bool:
    return (candidate.channel or "").strip().casefold() in _fold(rules.trusted_channels)


def rule_reason(candidate: Candidate, rules: SortRules) -> str | None:
    """Why the rules reject this candidate, or None when they let it through."""
    if candidate.duration_s is not None and candidate.duration_s < rules.min_duration_s:
        return "too short"
    if (candidate.channel or "").strip().casefold() in _fold(rules.blocked_channels):
        return "blocked channel"
    title = (candidate.title or "").casefold()
    for word in rules.blocked_title_words:
        if word.strip() and word.strip().casefold() in title:
            return word.strip()
    return None


def verdict_from_output(
    out: SortOut, candidate: Candidate, rules: SortRules, decided_by: DecidedBy
) -> SortVerdict:
    short_clip = (
        candidate.duration_s is not None and candidate.duration_s < rules.clip_reject_under_s
    )
    verdict: VerdictName
    if out.speaks == "no" or out.form == "edit":
        verdict = "rejected"
    elif out.form in ("clip", "about"):
        # A long "about" video where he may speak gets a second look with its description.
        verdict = "rejected" if short_clip else "doubtful"
    elif out.speaks in ("yes", "probably") and out.form == "full":
        verdict = "accepted"
    else:
        verdict = "doubtful"
    reason = out.reason
    if verdict == "rejected" and is_trusted(candidate, rules):
        verdict = "doubtful"
        reason = f"trusted channel; model said: {out.reason}"[:200]
    return SortVerdict(
        video_id=candidate.video_id,
        verdict=verdict,
        reason=reason,
        kind=out.kind,
        decided_by=decided_by,
    )


def no_result_verdict(video_id: str, decided_by: DecidedBy) -> SortVerdict:
    return SortVerdict(
        video_id=video_id, verdict="doubtful", reason="no model result", decided_by=decided_by
    )


def title_words(title: str | None) -> set[str]:
    return set(_WORD.findall((title or "").casefold()))


def _overlap(a: set[str], b: set[str]) -> float:
    union = a | b
    return len(a & b) / len(union) if union else 0.0


def find_copies(candidates: list[Candidate], rules: SortRules) -> dict[str, str]:
    """Map each dropped copy to the video that is kept."""
    ordered = sorted(candidates, key=lambda c: c.video_id)
    words = {c.video_id: title_words(c.title) for c in ordered}
    parent = {c.video_id: c.video_id for c in ordered}

    def root(video_id: str) -> str:
        while parent[video_id] != video_id:
            parent[video_id] = parent[parent[video_id]]
            video_id = parent[video_id]
        return video_id

    for i, a in enumerate(ordered):
        if a.duration_s is None:
            continue
        for b in ordered[i + 1 :]:
            if b.duration_s is None:
                continue
            if abs(a.duration_s - b.duration_s) > rules.copy_duration_tolerance_s:
                continue
            if _overlap(words[a.video_id], words[b.video_id]) >= rules.copy_title_overlap:
                parent[root(b.video_id)] = root(a.video_id)

    groups: dict[str, list[Candidate]] = {}
    for c in ordered:
        groups.setdefault(root(c.video_id), []).append(c)
    dropped: dict[str, str] = {}
    for group in groups.values():
        if len(group) < 2:
            continue
        keep = min(
            group,
            key=lambda c: (
                not is_trusted(c, rules),
                c.upload_date is None,
                c.upload_date or "",
                -(c.view_count or 0),
                c.video_id,
            ),
        )
        for c in group:
            if c is not keep:
                dropped[c.video_id] = keep.video_id
    return dropped


def read_verdicts(path: Path) -> dict[str, SortVerdict]:
    if not path.is_file():
        return {}
    lines = path.read_text(encoding="utf-8").split("\n")
    found = [SortVerdict.model_validate_json(line) for line in lines if line.strip()]
    return {v.video_id: v for v in found}


def verdicts_text(verdicts: dict[str, SortVerdict]) -> str:
    ordered = sorted(verdicts.values(), key=lambda v: v.video_id)
    return "".join(
        json.dumps(v.model_dump(mode="json"), ensure_ascii=False) + "\n" for v in ordered
    )
