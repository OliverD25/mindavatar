import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from mindavatar.core.audit import format_time, now_utc
from mindavatar.core.beliefmap import guard
from mindavatar.core.beliefmap import kinds as kinds  # noqa: F401  (registers the job kinds)
from mindavatar.core.beliefmap.digest import (
    DigestEntry,
    clean_digest,
    digest_items,
    digests_text,
)
from mindavatar.core.beliefmap.inputs import (
    build_dir,
    limit_talks,
    read_sources,
    read_statements,
    usable_sources,
)
from mindavatar.core.beliefmap.kinds import DIGEST_KIND, MAP_WRITE_KIND, DigestOut, MapWriteOut
from mindavatar.core.beliefmap.mapwrite import (
    SECTIONS,
    bundle,
    file_text,
    first_round_items,
    merge_item,
)
from mindavatar.core.commands import CommandRefused
from mindavatar.core.holdout import held_out_ids
from mindavatar.core.model.batches import (
    JobItem,
    batch_status,
    create_batch,
    load_batch,
    read_items,
    read_results,
)
from mindavatar.core.near_copies import CopyGroup, dropped_copies
from mindavatar.core.settings import Settings
from mindavatar.core.sources import require_avatar
from mindavatar.core.talk_rank import read_talk_limit
from mindavatar.readers.youtube.plan import avatar_name

STATE_FILE = "state.json"
DIGESTS_FILE = "digests.jsonl"
WORKER = "A worker must work batch {batch}; then run map build again."


class BuildState(BaseModel):
    started: str
    digest_batch: str | None = None
    digest_read: bool = False
    map_batches: list[str] = []
    dropped_digest_entries: int = 0
    dropped_lines: int = 0
    finished: bool = False
    written: list[str] = []


@dataclass
class BuildOutcome:
    step: str
    next_step: str
    data: dict[str, Any]
    root: Path
    files_written: list[Path] = field(default_factory=list)
    map_files: list[Path] = field(default_factory=list)


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    with temp.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
    os.replace(temp, path)


def _copy_data(groups: list[CopyGroup]) -> dict[str, Any]:
    return {"near_copy_groups": len(groups), "copies_dropped": len(dropped_copies(groups))}


class MapBuilder:
    def __init__(
        self,
        avatar_id: str,
        settings: Settings,
        *,
        batch_id: str | None,
        new: bool,
        dry: bool,
        reuse_digests: bool = False,
    ) -> None:
        require_avatar(avatar_id, settings)
        self.avatar_id = avatar_id
        self.settings = settings
        self.batch_id = batch_id
        self.new = new
        self.dry = dry
        self.reuse_digests = reuse_digests
        self.root = build_dir(avatar_id, settings)
        self.state = self._load()
        self.written: list[Path] = []
        self.map_files: list[Path] = []

    def _load(self) -> BuildState:
        path = self.root / STATE_FILE
        if path.is_file():
            return BuildState.model_validate_json(path.read_text(encoding="utf-8"))
        return BuildState(started=format_time(now_utc()))

    def _save(self) -> None:
        self._put(self.root / STATE_FILE, self.state.model_dump_json() + "\n")

    def _put(self, path: Path, text: str) -> None:
        if self.dry:
            return
        _write(path, text)
        self.written.append(path)

    def _current_batch(self) -> str | None:
        s = self.state
        if s.digest_batch is None:
            return None
        if not s.digest_read:
            return s.digest_batch
        return s.map_batches[-1] if s.map_batches else None

    def run(self) -> BuildOutcome:
        if self.reuse_digests and not (self.new and self.state.finished):
            raise CommandRefused(
                "reuse_digests starts a new build from a finished one",
                hint="use it together with new, after a build has finished",
            )
        if self.state.finished:
            if not self.new:
                return self._outcome(
                    "done",
                    "The map is built. Run map build with new to start another build.",
                    {"finished": True, "files": self.state.written},
                )
            old_digests = self.state.digest_batch
            self._start_again()
            if self.reuse_digests:
                self.state.digest_batch = old_digests
        current = self._current_batch()
        if self.batch_id is not None and self.batch_id != current:
            raise CommandRefused(
                f"batch {self.batch_id} is not the batch this build waits for"
                f" ({current or 'none yet'})",
                hint="run map build without batch_id to see what is next",
            )
        s = self.state
        if s.digest_batch is None:
            step, data, nxt = "A", *self._step_a()
        else:
            waiting = s.digest_batch if not s.digest_read else s.map_batches[-1]
            if not self._ready(waiting):
                step, data, nxt = "wait", *self._wait(waiting)
            elif not s.digest_read:
                step, data, nxt = "B", *self._step_b()
            else:
                step, data, nxt = "C", *self._step_c()
        if self.dry:
            nxt = f"This was a dry run: step {step} would run. Nothing was written."
        return self._outcome(step, nxt, data)

    def _outcome(self, step: str, nxt: str, data: dict[str, Any]) -> BuildOutcome:
        data = data | {
            "step": step,
            "next_step": nxt,
            "dropped_digest_entries": self.state.dropped_digest_entries,
            "dropped_lines": self.state.dropped_lines,
            "build_folder": str(self.root),
        }
        return BuildOutcome(step, nxt, data, self.root, sorted(set(self.written)), self.map_files)

    def _start_again(self) -> None:
        stamp = now_utc().strftime("%Y%m%d-%H%M%S")
        if not self.dry:
            os.replace(self.root / STATE_FILE, self.root / f"state-{stamp}.json")
        self.state = BuildState(started=format_time(now_utc()))

    def _ready(self, batch_id: str) -> bool:
        status = batch_status(load_batch(batch_id, self.settings))
        return status.pending == 0 and status.errors == 0

    def _wait(self, batch_id: str) -> tuple[dict[str, Any], str]:
        status = batch_status(load_batch(batch_id, self.settings))
        text = f"A worker must finish batch {batch_id} ({status.pending} items left"
        if status.errors:
            text += f", {status.errors} with an error that needs a new answer"
        return {"batch_id": batch_id, **status.model_dump()}, text + "); then run map build again."

    def _step_a(self) -> tuple[dict[str, Any], str]:
        sources = read_sources(self.avatar_id, self.settings)
        held = held_out_ids(self.avatar_id, self.settings)
        statements = read_statements(self.avatar_id, self.settings)
        limit = read_talk_limit(self.avatar_id, self.settings)
        usable, left_out, groups = limit_talks(usable_sources(sources, held), statements, limit)
        items = digest_items(avatar_name(self.settings, self.avatar_id), usable, statements)
        if not items:
            raise CommandRefused(
                "there are no statements of usable sources to digest",
                hint="build the statements first; hold-out and book sources are skipped",
            )
        batch = create_batch(
            DIGEST_KIND,
            items,
            self.avatar_id,
            f"talk digests for {self.avatar_id}",
            self.settings,
            self.dry,
        )
        self.state.digest_batch = batch.batch_id
        self._save()
        talks = len({i.input["source_id"] for i in items})
        data = {
            "batch_id": batch.batch_id,
            "batch_items": len(items),
            "talks": talks,
            "held_out_skipped": len(held),
            "talk_limit": limit,
            "left_out_by_limit": left_out,
            **_copy_data(groups),
        }
        return data, WORKER.format(batch=batch.batch_id)

    def _step_b(self) -> tuple[dict[str, Any], str]:
        batch = load_batch(self.state.digest_batch or "", self.settings)
        results = read_results(batch)
        kept_talks, groups = self._kept_talks()
        entries: list[DigestEntry] = []
        dropped = 0
        for item in read_items(batch):
            out = results.get(item.item_id)
            if isinstance(out, DigestOut):
                kept, lost = clean_digest(item.input, out)
                entries += [e for e in kept if e.source_id in kept_talks]
                dropped += lost
        self.state.dropped_digest_entries = dropped
        self._put(self.root / DIGESTS_FILE, digests_text(entries))
        self.state.digest_read = True
        person = avatar_name(self.settings, self.avatar_id)
        items: list[JobItem] = []
        plan: dict[str, list[dict[str, Any]]] = {}
        for section in SECTIONS:
            section_items = first_round_items(person, section, entries)
            items += section_items
            plan[section] = [{"item": i.item_id, "lines": None} for i in section_items]
        if not items:
            raise CommandRefused(
                "every digest entry was dropped or empty; the map has nothing to write",
                hint=f"check the digest results of batch {batch.batch_id}",
            )
        return self._make_round(
            1, items, plan, {"digest_entries": len(entries), **_copy_data(groups)}
        )

    def _kept_talks(self) -> tuple[set[str], list[CopyGroup]]:
        """The talks the map may use. A digest batch made before copies were dropped
        keeps its digests; those of the dropped copies are simply ignored."""
        sources = read_sources(self.avatar_id, self.settings)
        held = held_out_ids(self.avatar_id, self.settings)
        statements = read_statements(self.avatar_id, self.settings)
        limit = read_talk_limit(self.avatar_id, self.settings)
        usable, _, groups = limit_talks(usable_sources(sources, held), statements, limit)
        return set(usable), groups

    def _make_round(
        self,
        round_no: int,
        items: list[JobItem],
        plan: dict[str, list[dict[str, Any]]],
        data: dict[str, Any],
    ) -> tuple[dict[str, Any], str]:
        batch = create_batch(
            MAP_WRITE_KIND,
            items,
            self.avatar_id,
            f"map write round {round_no} for {self.avatar_id}",
            self.settings,
            self.dry,
        )
        self.state.map_batches.append(batch.batch_id)
        self._put(self.root / f"plan-{round_no}.json", json.dumps({"sections": plan}) + "\n")
        self._save()
        data = data | {"round": round_no, "batch_id": batch.batch_id, "batch_items": len(items)}
        return data, WORKER.format(batch=batch.batch_id)

    def _step_c(self) -> tuple[dict[str, Any], str]:
        round_no = len(self.state.map_batches)
        batch = load_batch(self.state.map_batches[-1], self.settings)
        results = read_results(batch)
        plan = json.loads((self.root / f"plan-{round_no}.json").read_text(encoding="utf-8"))
        allowed = self._allowed()
        groups: dict[str, list[list[str]]] = {}
        dropped = 0
        for section in SECTIONS:
            groups[section] = []
            for slot in plan["sections"].get(section, []):
                if slot["item"] is None:
                    groups[section].append(slot["lines"])
                    continue
                out = results.get(slot["item"])
                lines: list[str] = []
                for raw in out.lines if isinstance(out, MapWriteOut) else []:
                    line = guard.clean_line(raw)
                    if line is None:
                        continue
                    if guard.line_problem(line, allowed) is None:
                        lines.append(line)
                    else:
                        dropped += 1
                groups[section].append(lines)
        self.state.dropped_lines += dropped
        self._put(self.root / f"groups-{round_no}.json", json.dumps(groups) + "\n")
        data: dict[str, Any] = {"round": round_no, "dropped_lines_this_round": dropped}
        if any(len(g) > 1 for g in groups.values()):
            return self._next_round(round_no + 1, groups, data)
        return self._write_map({s: (g[0] if g else []) for s, g in groups.items()}, data)

    def _next_round(
        self, round_no: int, groups: dict[str, list[list[str]]], data: dict[str, Any]
    ) -> tuple[dict[str, Any], str]:
        person = avatar_name(self.settings, self.avatar_id)
        items: list[JobItem] = []
        plan: dict[str, list[dict[str, Any]]] = {}
        for section in SECTIONS:
            bundles = bundle(groups[section]) if len(groups[section]) > 1 else [groups[section]]
            plan[section] = []
            for number, joined in enumerate(bundles, start=1):
                if len(joined) >= 2:
                    item = merge_item(
                        person,
                        section,
                        round_no,
                        number,
                        len(bundles),
                        [line for group in joined for line in group],
                    )
                    items.append(item)
                    plan[section].append({"item": item.item_id, "lines": None})
                elif joined:
                    plan[section].append({"item": None, "lines": joined[0]})
        return self._make_round(round_no, items, plan, data)

    def _allowed(self) -> set[str]:
        sources = read_sources(self.avatar_id, self.settings)
        return set(usable_sources(sources, held_out_ids(self.avatar_id, self.settings)))

    def _write_map(
        self, lines: dict[str, list[str]], data: dict[str, Any]
    ) -> tuple[dict[str, Any], str]:
        map_dir = self.settings.avatars_dir / self.avatar_id / "map"
        old = {s: map_dir / f"{s}.md" for s in SECTIONS}
        stamp = now_utc().strftime("%Y%m%d-%H%M%S")
        for path in old.values():
            if path.is_file():
                self._put(self.root / "previous" / stamp / path.name, path.read_text("utf-8"))
        for section in SECTIONS:
            self._put(old[section], file_text(section, lines[section]))
            self.map_files.append(old[section])
        self.state.finished = True
        self.state.written = [p.name for p in old.values()]
        self._save()
        counts = {s: len(v) for s, v in lines.items()}
        return data | {
            "lines": counts
        }, "The map files are written. Run avatar verify to check them."
