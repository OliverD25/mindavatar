import os
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from mindavatar.core.commands import CommandRefused
from mindavatar.core.mindfile.models import SourceMeta
from mindavatar.core.model.batches import (
    JobItem,
    batch_status,
    create_batch,
    load_batch,
    read_items,
    read_results,
)
from mindavatar.core.settings import Settings
from mindavatar.core.sources import (
    AddOutcome,
    add_sources,
    read_library_sources,
    require_avatar,
)
from mindavatar.core.talk_rank import RankItem, best_talks, read_talk_limit
from mindavatar.readers.youtube.find import Candidate, read_candidates
from mindavatar.readers.youtube.plan import avatar_name, avatar_summary, find_dir, sort_dir
from mindavatar.readers.youtube.sort_kind import KIND_NAME, SortIn, SortOut
from mindavatar.readers.youtube.sort_rules import (
    DecidedBy,
    SortRules,
    SortVerdict,
    find_copies,
    load_rules,
    no_result_verdict,
    read_verdicts,
    rule_reason,
    verdict_from_output,
    verdicts_text,
)
from mindavatar.readers.youtube.sort_summary import doubtful_text, summary_text

DESCRIPTION_CHARS = 1500
KEPT = ("accepted", "doubtful")
FETCH_DETAILS = "Fetch details for {n} videos with source find; then run source sort again."
WORKER = "A worker must work batch {batch}; then run source sort again."
READY = "Run source sort with apply to write the sources."


class SortState(BaseModel):
    limit: int | None = None
    pass1_batch: str | None = None
    pass1_read: bool = False
    details_done: bool = False
    pass2_batch: str | None = None
    pass2_read: bool = False
    round: int = 1


@dataclass
class SortOutcome:
    step: str
    next_step: str
    data: dict[str, Any]
    root: Path
    files_written: list[Path] = field(default_factory=list)


@dataclass
class ApplyOutcome:
    added: AddOutcome
    kept: int
    skipped_no_date: list[str]
    talk_limit: int = 0
    over_limit: list[str] = field(default_factory=list)
    over_limit_file: Path | None = None


def _load_state(path: Path) -> SortState:
    if not path.is_file():
        return SortState()
    return SortState.model_validate_json(path.read_text(encoding="utf-8"))


def pick_root(base: Path, limit: int | None, now: datetime) -> Path:
    """The folder of this run. A trial goes on in its newest unfinished folder."""
    if limit is None:
        return base
    for folder in sorted(base.glob("_trial-*"), reverse=True):
        state = _load_state(folder / "state.json")
        if state.limit == limit and not state.pass2_read:
            return folder
    return base / f"_trial-{now.strftime('%Y%m%d-%H%M%S')}"


class Sorter:
    def __init__(
        self, avatar_id: str, settings: Settings, limit: int | None, now: datetime, dry: bool
    ) -> None:
        require_avatar(avatar_id, settings)
        self.avatar_id = avatar_id
        self.settings = settings
        self.limit = limit
        self.dry = dry
        base = sort_dir(settings, avatar_id)
        self.root = pick_root(base, limit, now)
        self.rules: SortRules = load_rules(base / "rules.yaml", create=limit is None and not dry)
        self.state = _load_state(self.root / "state.json")
        self.state.limit = limit
        self.verdicts = read_verdicts(self.root / "verdicts.jsonl")
        self.candidates = read_candidates(find_dir(settings, avatar_id) / "candidates.jsonl")
        self.written: list[Path] = []

    def _write(self, path: Path, text: str) -> None:
        if self.dry:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_name(path.name + ".tmp")
        with temp.open("w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
        os.replace(temp, path)
        self.written.append(path)

    def _save(self, *, summaries: bool) -> None:
        self._write(self.root / "verdicts.jsonl", verdicts_text(self.verdicts))
        self._write(self.root / "state.json", self.state.model_dump_json() + "\n")
        if summaries:
            self._write(self.root / "summary.md", summary_text(self.verdicts, self.candidates))
            self._write(self.root / "doubtful.md", doubtful_text(self.verdicts, self.candidates))

    def _pending(self, batch_id: str) -> int:
        return batch_status(load_batch(batch_id, self.settings)).pending

    def _needs_details(self) -> list[str]:
        return sorted(
            v.video_id
            for v in self.verdicts.values()
            if v.verdict in KEPT
            and (c := self.candidates.get(v.video_id)) is not None
            and c.details_fetched_at is None
            and c.unavailable_reason is None
        )

    def _unsorted(self) -> list[Candidate]:
        return sorted(
            (c for c in self.candidates.values() if c.video_id not in self.verdicts),
            key=lambda c: c.video_id,
        )

    def _round_ids(self) -> set[str]:
        # The videos of this round are the items of its pass 1 batch.
        if self.state.pass1_batch is None:
            return set()
        return {i.item_id for i in read_items(load_batch(self.state.pass1_batch, self.settings))}

    def current_step(self) -> str:
        s = self.state
        if s.pass2_read and self.limit is None and self._unsorted():
            # A later find added videos: a new round sorts only them.
            self.state = SortState(round=s.round + 1)
            return "A"
        if s.pass1_batch is None:
            return "A"
        if not s.pass1_read:
            return "B" if self._pending(s.pass1_batch) else "C"
        if not s.details_done:
            return "wait-details" if self._needs_details() else "D"
        if s.pass2_read:
            return "ready"
        if s.pass2_batch and self._pending(s.pass2_batch):
            return "B"
        return "E"

    def counts(self) -> dict[str, int]:
        out = {"accepted": 0, "doubtful": 0, "rejected": 0}
        for v in self.verdicts.values():
            out[v.verdict] += 1
        return out

    def run(self) -> SortOutcome:
        step = self.current_step()
        data, next_step = {
            "A": self._step_a,
            "B": self._step_b,
            "C": self._step_c,
            "wait-details": self._step_wait_details,
            "D": self._step_d,
            "E": self._step_e,
            "ready": self._step_ready,
        }[step]()
        if step == "D" and not self.dry and self.state.pass2_batch is None:
            more, next_step = self._step_e()
            data |= more
            step = "E"
        if self.dry:
            next_step = f"This was a dry run: step {step} would run. Nothing was written."
        data |= {"step": step, "next_step": next_step, "counts": self.counts()}
        return SortOutcome(step, next_step, data, self.root, sorted(set(self.written)))

    def _step_a(self) -> tuple[dict[str, Any], str]:
        chosen = self._unsorted()
        if self.limit is not None:
            chosen = chosen[: self.limit]
        if not chosen:
            raise CommandRefused(
                "there are no candidate videos to sort", hint="run 'mindavatar source find' first"
            )
        name = avatar_name(self.settings, self.avatar_id)
        items: list[JobItem] = []
        by_rule = 0
        for c in chosen:
            reason = rule_reason(c, self.rules)
            if reason is not None:
                self.verdicts[c.video_id] = SortVerdict(
                    video_id=c.video_id, verdict="rejected", reason=reason, decided_by="rule"
                )
                by_rule += 1
            else:
                items.append(JobItem(item_id=c.video_id, input=self._input(name, c, None)))
        if not items:
            if self.state.round > 1:
                # Every new video was rejected by a rule: the round is over.
                self.state.pass1_read = self.state.details_done = self.state.pass2_read = True
                self.state.pass1_batch = ""
                self._save(summaries=True)
                return {"round": self.state.round, "candidates": len(chosen)} | {
                    "rejected_by_rules": by_rule
                }, READY
            raise CommandRefused(
                "the rules rejected every candidate", hint=f"check {self.root.parent}/rules.yaml"
            )
        trial = " (trial)" if self.limit is not None else ""
        batch = create_batch(
            KIND_NAME,
            items,
            self.avatar_id,
            f"sort pass 1 for {self.avatar_id}{trial}",
            self.settings,
            self.dry,
        )
        self.state.pass1_batch = batch.batch_id
        self._save(summaries=False)
        data = {
            "round": self.state.round,
            "candidates": len(chosen),
            "rejected_by_rules": by_rule,
            "batch_id": batch.batch_id,
        }
        return data | {"batch_items": len(items)}, WORKER.format(batch=batch.batch_id)

    def _input(self, person: str, c: Candidate, description: str | None) -> dict[str, Any]:
        return SortIn(
            person=person,
            person_summary=avatar_summary(self.settings, self.avatar_id),
            title=c.title or "",
            channel=c.channel,
            duration_s=c.duration_s,
            description=description,
        ).model_dump(mode="json")

    def _step_b(self) -> tuple[dict[str, Any], str]:
        s = self.state
        batch_id = s.pass1_batch if not s.pass1_read else s.pass2_batch
        assert batch_id is not None
        status = batch_status(load_batch(batch_id, self.settings))
        text = f"A worker must finish batch {batch_id} ({status.pending} items left); "
        return {"batch_id": batch_id, **status.model_dump()}, text + "then run source sort again."

    def _read_batch(
        self, batch_id: str, decided_by: DecidedBy, *, keep_old: bool
    ) -> tuple[int, int]:
        batch = load_batch(batch_id, self.settings)
        results = read_results(batch)
        missing = 0
        for item in read_items(batch):
            candidate = self.candidates.get(item.item_id)
            out = results.get(item.item_id)
            if candidate is None:
                continue
            if isinstance(out, SortOut):
                self.verdicts[item.item_id] = verdict_from_output(
                    out, candidate, self.rules, decided_by
                )
            else:
                missing += 1
                if not keep_old:
                    self.verdicts[item.item_id] = no_result_verdict(item.item_id, decided_by)
        return len(results), missing

    def _step_c(self) -> tuple[dict[str, Any], str]:
        assert self.state.pass1_batch is not None
        read, missing = self._read_batch(self.state.pass1_batch, "model-pass-1", keep_old=False)
        self.state.pass1_read = True
        self._save(summaries=True)
        need = len(self._needs_details())
        data = {"results_read": read, "missing_results": missing, "need_details": need}
        if need == 0:
            return data, "Run source sort again; every kept video already has details."
        return data, FETCH_DETAILS.format(n=need)

    def _step_wait_details(self) -> tuple[dict[str, Any], str]:
        need = len(self._needs_details())
        return {"need_details": need}, FETCH_DETAILS.format(n=need)

    def _step_d(self) -> tuple[dict[str, Any], str]:
        unavailable = 0
        for v in list(self.verdicts.values()):
            c = self.candidates.get(v.video_id)
            if v.verdict in KEPT and c is not None and c.unavailable_reason:
                self.verdicts[v.video_id] = SortVerdict(
                    video_id=v.video_id,
                    verdict="rejected",
                    reason=f"unavailable: {c.unavailable_reason}"[:200],
                    kind=v.kind,
                    decided_by="rule",
                )
                unavailable += 1
        name = avatar_name(self.settings, self.avatar_id)
        this_round = self._round_ids()
        items = [
            JobItem(
                item_id=v.video_id,
                input=self._input(name, c, (c.description or "")[:DESCRIPTION_CHARS] or None),
            )
            for v in sorted(self.verdicts.values(), key=lambda v: v.video_id)
            if v.verdict == "doubtful"
            and v.video_id in this_round
            and (c := self.candidates.get(v.video_id)) is not None
        ]
        self.state.details_done = True
        data: dict[str, Any] = {"unavailable_rejected": unavailable, "pass2_items": len(items)}
        if not items:
            self._save(summaries=False)
            return data, READY
        trial = " (trial)" if self.limit is not None else ""
        batch = create_batch(
            KIND_NAME,
            items,
            self.avatar_id,
            f"sort pass 2 for {self.avatar_id}{trial}",
            self.settings,
            self.dry,
        )
        self.state.pass2_batch = batch.batch_id
        self._save(summaries=False)
        return data | {"batch_id": batch.batch_id}, WORKER.format(batch=batch.batch_id)

    def _step_e(self) -> tuple[dict[str, Any], str]:
        read = missing = 0
        if self.state.pass2_batch is not None:
            read, missing = self._read_batch(self.state.pass2_batch, "model-pass-2", keep_old=True)
        accepted = [
            self.candidates[v.video_id]
            for v in self.verdicts.values()
            if v.verdict == "accepted" and v.video_id in self.candidates
        ]
        copies = find_copies(accepted, self.rules)
        if self.state.round > 1:
            # An earlier round's source may already hold a transcript: it stays, the new copy goes.
            this_round = self._round_ids()
            copies = {
                (k if d not in this_round else d): (d if d not in this_round else k)
                for d, k in copies.items()
                if d in this_round or k in this_round
            }
        for dropped, kept in copies.items():
            old = self.verdicts[dropped]
            self.verdicts[dropped] = SortVerdict(
                video_id=dropped,
                verdict="rejected",
                reason=f"copy of {kept}",
                kind=old.kind,
                decided_by="copy-check",
                copy_of=kept,
            )
        self.state.pass2_read = True
        self._save(summaries=True)
        data = {"results_read": read, "missing_results": missing, "copies_rejected": len(copies)}
        return data, READY

    def _step_ready(self) -> tuple[dict[str, Any], str]:
        return {}, READY

    def apply(self) -> ApplyOutcome:
        if not self.state.pass2_read:
            step = self.current_step()
            raise CommandRefused(
                f"the sort is not finished: step {step} is still to do",
                hint="run 'mindavatar source sort' (without apply) until it says to apply",
            )
        limit = read_talk_limit(self.avatar_id, self.settings)
        existing = {
            sid
            for sid, m in read_library_sources(self.avatar_id, self.settings).items()
            if m.kind == "youtube"
        }
        skipped: list[str] = []
        accepted: dict[str, tuple[SortVerdict, Candidate, date]] = {}
        metas: list[SourceMeta] = []
        for v in sorted(self.verdicts.values(), key=lambda v: v.video_id):
            if v.verdict not in KEPT:
                continue
            c = self.candidates.get(v.video_id)
            when = _parse_date(c.upload_date if c else None)
            if c is None or when is None:
                skipped.append(v.video_id)
            elif v.verdict == "accepted":
                accepted[v.video_id] = (v, c, when)
            else:
                metas.append(_source_meta(v, c, when))
        # Sources written before are kept even over the limit and use up its places.
        kept = {i: t for i, t in accepted.items() if f"yt-{i}" in existing}
        fresh = [
            RankItem(i, c.title or "", v.kind, when.year, c.duration_s)
            for i, (v, c, when) in sorted(accepted.items())
            if i not in kept
        ]
        chosen = {r.id for r in best_talks(fresh, max(0, limit - len(kept)))}
        over = sorted(r.id for r in fresh if r.id not in chosen)
        for i in sorted(kept) + sorted(chosen):
            metas.append(_source_meta(*accepted[i][:2], accepted[i][2]))
        over_file: Path | None = None
        if over:
            over_file = self.root / "over_limit.txt"
            self._write(over_file, "".join(f"{i}\n" for i in over))
        added = add_sources(self.avatar_id, metas, self.settings, self.dry)
        return ApplyOutcome(
            added=added,
            kept=len(metas),
            skipped_no_date=skipped,
            talk_limit=limit,
            over_limit=over,
            over_limit_file=over_file,
        )


def _parse_date(text: str | None) -> date | None:
    try:
        return date.fromisoformat(text) if text else None
    except ValueError:
        return None


def _source_meta(v: SortVerdict, c: Candidate, when: date) -> SourceMeta:
    return SourceMeta.model_validate(
        {
            "id": f"yt-{c.video_id}",
            "kind": "youtube",
            "role": "own-words",
            "title": c.title or f"YouTube video {c.video_id}",
            "url": c.url,
            "date": when.isoformat(),
            "date_precision": "day",
            "publisher": c.channel,
            "talk_kind": v.kind or "other",
            "duration_s": c.duration_s,
            "language": c.language or "en",
            "rights": "copyrighted",
            "state": "accepted" if v.verdict == "accepted" else "candidate",
        }
    )
