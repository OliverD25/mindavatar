import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from mindavatar.core.audit import format_time
from mindavatar.core.commands import CommandRefused
from mindavatar.core.mindfile import TranscriptPiece
from mindavatar.core.mindfile.models import SourceMeta
from mindavatar.core.model.batches import (
    Batch,
    BatchError,
    JobItem,
    batch_status,
    create_batch,
    load_batch,
    pending_items,
    read_results,
    skip_items,
)
from mindavatar.core.settings import Settings
from mindavatar.core.sources import read_library_sources, require_avatar, sort_key, youtube_video_id
from mindavatar.core.speaker_kind import (
    KIND_NAME,
    SpeakerIn,
    SpeakerOut,
    SpeakerPiece,
    cover_problem,
)
from mindavatar.core.speakers import (
    MARKS,
    SPEAKERS_FILE,
    TRANSCRIPT_FILE,
    UNSURE_SHARE_LIMIT,
    Chunk,
    SourceState,
    SpeakersFile,
    SpeakersState,
    is_marked,
    make_chunks,
    marked_transcript_text,
    read_pieces,
    sha256_of,
    sha256_text,
    source_folder,
    speakers_dir,
    write_text,
)
from mindavatar.core.transcript_quality import QUALITY_FILE, check_quality
from mindavatar.readers.youtube.find import read_candidates
from mindavatar.readers.youtube.plan import avatar_name, find_dir

DESCRIPTION_CHARS = 800
FETCHED = ("fetched", "transcribed")
WORKER = "A worker must work batch {batch}; then run source speakers again."
NOTHING = "Nothing to do: every source with a transcript is already marked."
Mark = tuple[str, float | None]


@dataclass
class SpeakersOutcome:
    step: str
    next_step: str
    data: dict[str, Any]
    root: Path
    files_written: list[Path] = field(default_factory=list)
    marked: list[str] = field(default_factory=list)
    real_marking: bool = False


def _load_state(path: Path) -> SpeakersState:
    if not path.is_file():
        return SpeakersState()
    return SpeakersState.model_validate_json(path.read_text(encoding="utf-8"))


def pick_root(base: Path, limit: int | None, now: datetime) -> Path:
    """The folder of this run. A trial goes on in its newest unfinished folder."""
    if limit is None:
        return base
    for folder in sorted(base.glob("_trial-*"), reverse=True):
        state = _load_state(folder / "state.json")
        if state.limit == limit and not state.finished:
            return folder
    return base / f"_trial-{now.strftime('%Y%m%d-%H%M%S')}"


def _error_texts(batch: Batch) -> dict[str, str]:
    latest: dict[str, str] = {}
    for line in batch.results_file.read_text(encoding="utf-8").split("\n"):
        if line.strip():
            record = json.loads(line)
            latest[record["item_id"]] = record.get("error") or ""
    return {k: v for k, v in latest.items() if v}


def _item_id(source_id: str, chunk_no: int) -> str:
    return f"{source_id}:{chunk_no}"


class SpeakerMarker:
    def __init__(
        self,
        avatar_id: str,
        settings: Settings,
        *,
        limit: int | None,
        source_id: str | None,
        now: datetime,
        dry: bool,
        drop_items: bool = False,
    ) -> None:
        require_avatar(avatar_id, settings)
        self.avatar_id = avatar_id
        self.settings = settings
        self.limit = limit
        self.only = source_id
        self.now = now
        self.dry = dry
        self.drop_items = drop_items
        self.root = pick_root(speakers_dir(settings, avatar_id), limit, now)
        self.state = _load_state(self.root / "state.json")
        self.state.limit = limit
        self.metas = read_library_sources(avatar_id, settings)
        if source_id is not None and source_id not in self.metas:
            raise CommandRefused(
                f"no source '{source_id}' in the library of '{avatar_id}'",
                hint="run 'mindavatar source list' to see the sources",
            )
        self.written: list[Path] = []

    def _write(self, path: Path, text: str) -> None:
        if not self.dry:
            write_text(path, text)
            self.written.append(path)

    def _folder(self, source_id: str) -> Path:
        return source_folder(self.settings, self.avatar_id, source_id)

    def _save_state(self) -> None:
        self._write(self.root / "state.json", self.state.model_dump_json() + "\n")

    def _waiting(self) -> list[str]:
        ids: list[str] = []
        for sid, meta in sorted(self.metas.items(), key=lambda kv: sort_key(kv[1])):
            path = self._folder(sid) / TRANSCRIPT_FILE
            if meta.state in FETCHED and path.is_file():
                if not is_marked(self._folder(sid), sha256_of(path)):
                    ids.append(sid)
        return ids

    def _batch(self) -> Batch:
        assert self.state.batch_id is not None
        try:
            return load_batch(self.state.batch_id, self.settings)
        except BatchError as error:
            raise CommandRefused(
                f"the batch {self.state.batch_id} of {self.root / 'state.json'} is gone: {error}",
                hint="delete that state.json to start the marking again",
            ) from error

    def _dropped(self) -> set[str]:
        """Sources of the batch that were rejected or lost their transcript since step A."""
        gone: set[str] = set()
        for sid in self.state.sources:
            meta = self.metas.get(sid)
            if meta is None or meta.state not in FETCHED:
                gone.add(sid)
            elif not (self._folder(sid) / TRANSCRIPT_FILE).is_file():
                gone.add(sid)
        return gone

    @staticmethod
    def _source_of(item_id: str) -> str:
        return item_id.rsplit(":", 1)[0]

    def _pending_kept(self, batch: Batch) -> list[JobItem]:
        dropped = self._dropped()
        return [i for i in pending_items(batch) if self._source_of(i.item_id) not in dropped]

    def current_step(self) -> str:
        if self.state.batch_id is None:
            return "A"
        return "B" if self._pending_kept(self._batch()) else "C"

    def run(self) -> SpeakersOutcome:
        skipped_now: list[str] = []
        if self.drop_items and self.state.batch_id is not None:
            batch = self._batch()
            dropped = self._dropped()
            wanted = [
                i.item_id for i in pending_items(batch) if self._source_of(i.item_id) in dropped
            ]
            skipped_now = skip_items(batch, wanted, self.dry)
        step = self.current_step()
        outcome = {"A": self._step_a, "B": self._step_b, "C": self._step_c}[step]()
        outcome.data["step"] = step
        if self.drop_items:
            outcome.data["skipped_items"] = len(skipped_now)
        if self.dry:
            outcome.next_step = f"This was a dry run: step {step} would run. Nothing was written."
        outcome.data["next_step"] = outcome.next_step
        outcome.data["sources_waiting"] = len(self._waiting())
        outcome.files_written = sorted(set(self.written))
        return outcome

    def _outcome(self, step: str, next_step: str, data: dict[str, Any]) -> SpeakersOutcome:
        return SpeakersOutcome(step, next_step, data, self.root)

    def _description(self, meta: SourceMeta, cache: dict[str, str | None]) -> str | None:
        if not cache:
            found = read_candidates(find_dir(self.settings, self.avatar_id) / "candidates.jsonl")
            cache.update({k: c.description for k, c in found.items()})
        video = youtube_video_id(meta.url)
        text = cache.get(video or "")
        return (text or "")[:DESCRIPTION_CHARS] or None

    def _items(
        self, meta: SourceMeta, pieces: list[TranscriptPiece], name: str, desc: str | None
    ) -> tuple[list[Chunk], list[JobItem]]:
        chunks = make_chunks(pieces)
        items: list[JobItem] = []
        for c in chunks:
            body = SpeakerIn(
                person=name,
                title=meta.title,
                channel=meta.publisher,
                talk_kind=meta.talk_kind,
                description=desc,
                chunk_no=c.no,
                chunks_total=len(chunks),
                context_before=[
                    SpeakerPiece(i=i, text=pieces[i].text) for i in range(c.context_lo, c.lo)
                ],
                pieces=[SpeakerPiece(i=i, text=pieces[i].text) for i in range(c.lo, c.hi)],
            )
            items.append(
                JobItem(item_id=_item_id(meta.id, c.no), input=body.model_dump(mode="json"))
            )
        return chunks, items

    def _step_a(self) -> SpeakersOutcome:
        chosen = [s for s in self._waiting() if self.only in (None, s)]
        if self.limit is not None:
            chosen = chosen[: self.limit]
        name = avatar_name(self.settings, self.avatar_id)
        cache: dict[str, str | None] = {}
        sources: dict[str, SourceState] = {}
        items: list[JobItem] = []
        for sid in chosen:
            path = self._folder(sid) / TRANSCRIPT_FILE
            digest = sha256_of(path)
            pieces = read_pieces(path)
            if not pieces:
                continue
            chunks, more = self._items(
                self.metas[sid], pieces, name, self._description(self.metas[sid], cache)
            )
            sources[sid] = SourceState(
                sha256=digest, chunks=len(chunks), words=sum(c.words for c in chunks)
            )
            items += more
        if not items:
            return self._outcome("A", NOTHING, self._counts({}))
        trial = " (trial)" if self.limit is not None else ""
        batch = create_batch(
            KIND_NAME,
            items,
            self.avatar_id,
            f"speaker marks for {self.avatar_id}{trial}",
            self.settings,
            self.dry,
        )
        self.state = SpeakersState(
            limit=self.limit, batch_id=batch.batch_id, sources=sources, last_step="A"
        )
        self._save_state()
        data = self._counts(sources) | ({} if self.dry else {"batch_id": batch.batch_id})
        return self._outcome("A", WORKER.format(batch=batch.batch_id), data)

    @staticmethod
    def _counts(sources: dict[str, SourceState]) -> dict[str, Any]:
        return {
            "batch_sources": len(sources),
            "batch_chunks": sum(s.chunks for s in sources.values()),
            "batch_words": sum(s.words for s in sources.values()),
        }

    def _step_b(self) -> SpeakersOutcome:
        batch = self._batch()
        status = batch_status(batch)
        pending = len(self._pending_kept(batch))
        dropped = self._dropped()
        waiting = pending_items(batch, include_skipped=True)
        dropped_items = sum(1 for i in waiting if self._source_of(i.item_id) in dropped)
        text = f"A worker must finish batch {batch.batch_id} ({pending} items left); "
        data = self._counts(self.state.sources) | {"batch_id": batch.batch_id}
        data |= status.model_dump() | {
            "pending": pending,
            "dropped_items": dropped_items,
            "dropped_sources": len(dropped),
        }
        if dropped_items and not self.drop_items:
            text += f"{dropped_items} items of dropped sources can go: use drop_items; "
        return self._outcome("B", text + "then run source speakers again.", data)

    def _marks(self, sid: str, pieces: list[TranscriptPiece], batch: Batch) -> list[Mark]:
        results = read_results(batch)
        errors = _error_texts(batch)
        marks: list[Mark] = []
        for c in make_chunks(pieces):
            item = _item_id(sid, c.no)
            out = results.get(item)
            problem = self._problem(out, c, errors.get(item))
            if problem is not None:
                self.state.problems[item] = problem
                marks += [("unsure", None)] * (c.hi - c.lo)
                continue
            assert isinstance(out, SpeakerOut)
            for run in out.runs:
                marks += [(run.speaker, run.confidence)] * (run.to_i - run.from_i + 1)
        return marks

    @staticmethod
    def _problem(out: object, chunk: Chunk, error: str | None) -> str | None:
        if not isinstance(out, SpeakerOut):
            return f"the worker gave no result: {error or 'no output'}"
        return cover_problem(out, chunk.lo, chunk.hi - 1)

    def _step_c(self) -> SpeakersOutcome:
        batch = self._batch()
        self.state.problems = {}
        totals = dict.fromkeys(MARKS, 0.0)
        shares: dict[str, float] = {}
        marked: list[str] = []
        skipped: list[str] = []
        dropped = self._dropped()
        for sid, entry in sorted(self.state.sources.items()):
            if sid in dropped:
                continue
            path = self._folder(sid) / TRANSCRIPT_FILE
            if not path.is_file() or sha256_of(path) != entry.sha256:
                skipped.append(sid)
                continue
            pieces = read_pieces(path)
            marks = self._marks(sid, pieces, batch)
            rows = [
                json.loads(x) for x in path.read_text(encoding="utf-8").split("\n") if x.strip()
            ]
            seconds = dict.fromkeys(MARKS, 0.0)
            for row, piece, (speaker, confidence) in zip(rows, pieces, marks, strict=True):
                row["speaker"] = speaker
                row.pop("speaker_confidence", None)
                if confidence is not None:
                    row["speaker_confidence"] = confidence
                seconds[speaker] += max(piece.end_s - piece.start_s, 0.0)
            total = sum(seconds.values())
            share = {k: round(v / total, 4) if total else 0.0 for k, v in seconds.items()}
            text = marked_transcript_text(rows)
            self._write_marked(sid, entry, batch, text, pieces, seconds, share)
            marked.append(sid)
            shares[sid] = share["unsure"]
            for key, value in seconds.items():
                totals[key] += value
        self.state.batch_id = None
        self.state.last_step = "C"
        self.state.finished = True
        self._save_state()
        refreshed = self._refresh_quality(marked)
        data: dict[str, Any] = self._counts(self.state.sources) | {
            "batch_id": batch.batch_id,
            "sources_marked": marked,
            "quality_refreshed": refreshed,
            "sources_dropped": sorted(dropped),
            "skipped_changed": skipped,
            "chunks_with_problems": len(self.state.problems),
            "seconds": {k: round(v, 1) for k, v in totals.items()},
            "unsure_over_limit": [
                {"id": sid, "unsure_share": share}
                for sid, share in shares.items()
                if share > UNSURE_SHARE_LIMIT
            ],
        }
        rest = " Sources whose transcript changed are picked up by the next run." if skipped else ""
        outcome = self._outcome("C", f"Done. The marks are written.{rest}", data)
        outcome.marked = marked
        outcome.real_marking = self.limit is None
        return outcome

    def _refresh_quality(self, marked: list[str]) -> int:
        # The quality report is keyed to the transcript's hash, and writing the
        # marks changes that hash; without this, statements build skips every
        # marked source as "quality not good" (seen 2026-12-16 on jocko-willink).
        if self.limit is not None or self.dry:
            return 0
        refreshed = 0
        for sid in marked:
            if (self._folder(sid) / QUALITY_FILE).is_file():
                check_quality(
                    self.avatar_id, self.settings, source_id=sid, dry_run=False, now=self.now
                )
                refreshed += 1
        return refreshed

    def _write_marked(
        self,
        sid: str,
        entry: SourceState,
        batch: Batch,
        text: str,
        pieces: list[TranscriptPiece],
        seconds: dict[str, float],
        share: dict[str, float],
    ) -> None:
        after = sha256_text(text)
        prefix = f"{sid}:"
        saved = SpeakersFile(
            source_id=sid,
            batch_id=batch.batch_id,
            transcript_sha256_before=entry.sha256,
            transcript_sha256_after=after,
            pieces=len(pieces),
            chunks=entry.chunks,
            chunk_problems={
                k.removeprefix(prefix): v
                for k, v in self.state.problems.items()
                if k.startswith(prefix)
            },
            seconds={k: round(v, 3) for k, v in seconds.items()},
            share=share,
            marked_at=format_time(self.now),
        )
        record = json.dumps(saved.model_dump(mode="json"), ensure_ascii=False, indent=2) + "\n"
        if self.limit is None:
            self._write(self._folder(sid) / TRANSCRIPT_FILE, text)
            self._write(self._folder(sid) / SPEAKERS_FILE, record)
        else:
            self._write(self.root / f"{sid}.transcript.jsonl", text)
            self._write(self.root / f"{sid}.speakers.json", record)
