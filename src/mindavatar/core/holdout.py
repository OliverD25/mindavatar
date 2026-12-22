import json
import random
from collections import defaultdict
from datetime import date
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, ValidationError

from mindavatar.core.commands import CommandRefused
from mindavatar.core.mindfile import SharedAvatar
from mindavatar.core.own_sections import read_own_sections
from mindavatar.core.settings import Settings
from mindavatar.core.sources import read_library_sources, require_avatar
from mindavatar.core.speakers import read_speakers_file, source_folder, word_count, write_text
from mindavatar.core.transcript_quality import read_quality
from mindavatar.core.verify_report import Check, judge, skipped

HOLDOUT_FILE = "holdout.json"
DEFAULT_SHARE = 0.10
DEFAULT_SEED = 20261216
MIN_OTHER_SHARE = 0.20  # below this the talk has too few real questions to test an answer on
FETCHED_STATES = ("fetched", "transcribed")
HOLDOUT_KINDS = ("interview", "panel")
MIN_PASSAGE_WORDS = 40  # a shorter passage holds too little to ask about or to judge against
HoldoutUnit = Literal["talk", "passage"]


class HoldoutFile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    format_version: Literal[0]
    picked_at: date
    seed: int
    share: float
    source_ids: list[str]
    # "passage": the ids are sections of the person's own book (a book author has no
    # interviews), so the score asks written questions about them instead.
    unit: HoldoutUnit = "talk"


class HoldoutPlan(BaseModel):
    candidates: int
    picked: list[str]
    per_year: dict[str, dict[str, int]]
    grouped_by: Literal["year", "book"] = "year"


def holdout_path(avatar_id: str, settings: Settings) -> Path:
    return settings.avatars_dir / avatar_id / HOLDOUT_FILE


def read_holdout(avatar_id: str, settings: Settings) -> HoldoutFile | None:
    path = holdout_path(avatar_id, settings)
    if not path.is_file():
        return None
    try:
        return HoldoutFile.model_validate_json(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise CommandRefused(
            f"{path}: cannot be read as a hold-out file ({error})",
            hint="run 'mindavatar avatar verify'",
        ) from error


def held_out_ids(avatar_id: str, settings: Settings) -> set[str]:
    """Ids of the talks (or book passages) kept back for the stage 4 test. Every later build
    step must skip them. A book passage is its own source, so one set covers both."""
    saved = read_holdout(avatar_id, settings)
    return set(saved.source_ids) if saved else set()


def held_out_unit(avatar_id: str, settings: Settings) -> HoldoutUnit:
    saved = read_holdout(avatar_id, settings)
    return saved.unit if saved else "talk"


def find_candidates(avatar_id: str, settings: Settings) -> dict[str, date]:
    """Talks with real questions in them: good quality, marked speakers, interview or panel."""
    found: dict[str, date] = {}
    for sid, meta in read_library_sources(avatar_id, settings).items():
        if meta.state not in FETCHED_STATES or meta.talk_kind not in HOLDOUT_KINDS:
            continue
        folder = source_folder(settings, avatar_id, sid)
        if not (folder / "transcript.jsonl").is_file():
            continue
        marks = read_speakers_file(folder)
        quality = read_quality(avatar_id, sid, settings)
        if marks is None or quality is None or quality.mark != "good":
            continue
        if marks.share.get("other", 0.0) >= MIN_OTHER_SHARE:
            found[sid] = meta.date
    return found


def find_book_candidates(avatar_id: str, settings: Settings) -> dict[str, int]:
    """Sections of the person's own public-domain book, by book number, long enough to test."""
    found: dict[str, int] = {}
    own = read_own_sections(avatar_id, settings)
    for sid, meta in read_library_sources(avatar_id, settings).items():
        section = own.get(sid)
        if section is None or meta.state == "rejected" or meta.role != "own-words":
            continue
        if meta.rights == "public-domain" and word_count(section.text) >= MIN_PASSAGE_WORDS:
            found[sid] = section.book
    return found


def _quotas(sizes: dict[int, int], total: int) -> dict[int, int]:
    """How many to take from each year: proportional, rounded by the largest remainders."""
    everyone = sum(sizes.values())
    exact = {y: total * n / everyone for y, n in sizes.items()}
    quotas = {y: int(q) for y, q in exact.items()}
    left = total - sum(quotas.values())
    for year in sorted(exact, key=lambda y: (-(exact[y] - quotas[y]), y))[:left]:
        quotas[year] += 1
    return quotas


def plan_holdout(candidates: dict[str, date], share: float, seed: int) -> HoldoutPlan:
    return plan_groups({sid: when.year for sid, when in candidates.items()}, share, seed)


def plan_groups(
    candidates: dict[str, int],
    share: float,
    seed: int,
    grouped_by: Literal["year", "book"] = "year",
) -> HoldoutPlan:
    """Take the share from every group (a year, or a book of a written work) proportionally."""
    by_year: dict[int, list[str]] = defaultdict(list)
    for sid, group in sorted(candidates.items()):
        by_year[group].append(sid)
    if not candidates:
        return HoldoutPlan(candidates=0, picked=[], per_year={}, grouped_by=grouped_by)
    total = min(len(candidates), max(1, round(share * len(candidates))))
    quotas = _quotas({y: len(ids) for y, ids in by_year.items()}, total)
    rng = random.Random(seed)
    picked: list[str] = []
    for year in sorted(by_year):
        picked += rng.sample(by_year[year], quotas[year])
    per_year = {
        str(y): {"candidates": len(by_year[y]), "picked": quotas[y]} for y in sorted(by_year)
    }
    return HoldoutPlan(
        candidates=len(candidates), picked=sorted(picked), per_year=per_year, grouped_by=grouped_by
    )


def pick_holdout(
    avatar_id: str,
    settings: Settings,
    *,
    share: float,
    seed: int,
    replace: bool,
    dry_run: bool,
    today: date,
    unit: HoldoutUnit = "talk",
) -> tuple[HoldoutPlan, Path | None]:
    require_avatar(avatar_id, settings)
    if not 0 < share <= 0.5:
        raise CommandRefused("share must be above 0 and at most 0.5", hint="the default is 0.10")
    path = holdout_path(avatar_id, settings)
    if path.exists() and not replace:
        raise CommandRefused(
            f"{path} exists; nothing was changed",
            hint="a changed hold-out spoils the stage 4 test once the map is built; "
            "use --replace only before that",
        )
    if unit == "passage":
        plan = plan_groups(find_book_candidates(avatar_id, settings), share, seed, "book")
        if not plan.picked:
            raise CommandRefused(
                "no book passage qualifies for the hold-out",
                hint="a passage needs its own-words section text from 'book own', rights "
                f"public-domain and at least {MIN_PASSAGE_WORDS} words",
            )
    else:
        plan = plan_holdout(find_candidates(avatar_id, settings), share, seed)
    if not plan.picked:
        raise CommandRefused(
            "no talk qualifies for the hold-out",
            hint="a talk needs good quality, speaker marks, kind interview or panel, "
            f"and at least {MIN_OTHER_SHARE:.0%} of other speakers",
        )
    if dry_run:
        return plan, None
    saved = HoldoutFile(
        format_version=0,
        picked_at=today,
        seed=seed,
        share=share,
        source_ids=plan.picked,
        unit=unit,
    )
    # A talk hold-out keeps the file shape it always had.
    data = saved.model_dump(mode="json", exclude={"unit"} if unit == "talk" else None)
    write_text(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    return plan, path


def holdout_check(root: Path, avatar: SharedAvatar | None) -> Check | None:
    """None when there is no holdout.json: the file is optional, so no check is listed."""
    name = "holdout-sources-exist"
    path = root / HOLDOUT_FILE
    if not path.is_file():
        return None
    if avatar is None:
        return skipped(name, "the shared part did not load")
    try:
        saved = HoldoutFile.model_validate_json(path.read_text(encoding="utf-8"))
    except (OSError, ValidationError, ValueError) as error:
        return Check(name=name, status="fail", message=f"{path}: {error}")
    known = {s.id for s in avatar.sources}
    problems = [
        f"{path}: '{sid}' is not in sources.jsonl" for sid in saved.source_ids if sid not in known
    ]
    if len(set(saved.source_ids)) != len(saved.source_ids):
        problems.append(f"{path}: source_ids has a repeated id")
    return judge(name, problems, "every hold-out id is in sources.jsonl")
