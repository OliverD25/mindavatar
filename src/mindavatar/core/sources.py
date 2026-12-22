import json
import re
import shutil
from datetime import date, datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import yaml
from pydantic import BaseModel

from mindavatar.core.commands import CommandRefused
from mindavatar.core.mindfile import MindFileError, Source, SourceMeta, read_jsonl
from mindavatar.core.mindfile.models import AVATAR_ID_PATTERN, DatePrecision
from mindavatar.core.result import Change
from mindavatar.core.settings import LIBRARY_MARKER, Settings

HIDDEN_STATES = ("candidate", "rejected")
_VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")
_YOUTUBE_HOSTS = ("youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com")
_ID_FIRST_PATHS = ("embed", "shorts", "live", "v")


class Refusal(BaseModel):
    id: str
    reason: str


class AddOutcome(BaseModel):
    added: list[str]
    unchanged: list[str]
    refused: list[Refusal]
    shared_change: Change | None = None
    counts_change: Change | None = None


class MarkOutcome(BaseModel):
    source_id: str
    before: str
    after: str
    unchanged: bool
    shared_change: Change | None = None
    counts_change: Change | None = None


class RemoveOutcome(BaseModel):
    source_id: str
    state: str
    shared_change: Change | None = None
    counts_change: Change | None = None


def youtube_video_id(url: str) -> str | None:
    text = url.strip()
    parsed = urlparse(text if "://" in text else f"https://{text}")
    host = (parsed.hostname or "").lower()
    parts = [p for p in parsed.path.split("/") if p]
    candidate: str | None = None
    if host == "youtu.be":
        candidate = parts[0] if parts else None
    elif host in _YOUTUBE_HOSTS:
        if parts and parts[0] == "watch":
            values = parse_qs(parsed.query).get("v")
            candidate = values[0] if values else None
        elif len(parts) >= 2 and parts[0] in _ID_FIRST_PATHS:
            candidate = parts[1]
    return candidate if candidate and _VIDEO_ID.match(candidate) else None


def url_key(url: str) -> str:
    video = youtube_video_id(url)
    return f"youtube:{video}" if video else url.strip().rstrip("/")


def _sources_dir(settings: Settings, avatar_id: str) -> Path:
    return settings.library_dir / avatar_id / "sources"


def require_avatar(avatar_id: str, settings: Settings) -> None:
    if (
        not re.match(AVATAR_ID_PATTERN, avatar_id)
        or not (settings.avatars_dir / avatar_id / "avatar.yaml").is_file()
    ):
        raise CommandRefused(
            f"no avatar '{avatar_id}' in {settings.avatars_dir}",
            hint="run 'mindavatar avatar create' first, or 'mindavatar avatar list' to see them",
        )
    if not (settings.library_dir / LIBRARY_MARKER).is_file():
        raise CommandRefused(
            f"no library at {settings.library_dir}", hint="run 'mindavatar library init' first"
        )


def read_library_sources(avatar_id: str, settings: Settings) -> dict[str, SourceMeta]:
    folder = _sources_dir(settings, avatar_id)
    metas: dict[str, SourceMeta] = {}
    if not folder.is_dir():
        return metas
    for child in sorted(p for p in folder.iterdir() if p.is_dir()):
        path = child / "meta.json"
        try:
            meta = SourceMeta.model_validate_json(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise CommandRefused(
                f"{path}: cannot be read as a source ({error})",
                hint="fix or remove that folder by hand",
            ) from error
        if meta.id != child.name:
            raise CommandRefused(
                f"{child / 'meta.json'}: folder is '{child.name}' but id is '{meta.id}'",
                hint="run 'mindavatar avatar verify'",
            )
        metas[child.name] = meta
    return metas


def sort_key(meta: Source) -> tuple[str, str]:
    return (meta.date.isoformat(), meta.id)


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def _dump(model: BaseModel) -> str:
    return json.dumps(model.model_dump(mode="json", exclude_none=True), ensure_ascii=False)


def _write_meta(avatar_id: str, meta: SourceMeta, settings: Settings) -> None:
    _write(_sources_dir(settings, avatar_id) / meta.id / "meta.json", _dump(meta) + "\n")


def _shared_text(metas: dict[str, SourceMeta]) -> str:
    shown = sorted((m for m in metas.values() if m.state not in HIDDEN_STATES), key=sort_key)
    fields = set(Source.model_fields)
    lines = [_dump(Source.model_validate(m.model_dump(include=fields))) + "\n" for m in shown]
    return "".join(lines)


def _check_in_sync(avatar_id: str, metas: dict[str, SourceMeta], settings: Settings) -> None:
    path = settings.avatars_dir / avatar_id / "sources.jsonl"
    try:
        shared = read_jsonl(path, Source)
    except MindFileError as error:
        raise CommandRefused(str(error), hint="run 'mindavatar avatar verify'") from error
    stale = [s.id for s in shared if s.id not in metas]
    if stale:
        raise CommandRefused(
            f"{path} lists {', '.join(stale)} but the library has no folder for it",
            hint="rewriting sources.jsonl would drop it; fix the library first",
        )


def _sync_counts(avatar_id: str, total: int, settings: Settings, dry_run: bool) -> Change | None:
    path = settings.avatars_dir / avatar_id / "avatar.yaml"
    try:
        data: Any = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError):
        return None
    counts = data.get("counts") if isinstance(data, dict) else None
    if not isinstance(counts, dict) or counts.get("sources") == total:
        return None
    before = counts.get("sources")
    counts["sources"] = total
    if not dry_run:
        _write(path, yaml.safe_dump(data, sort_keys=False, allow_unicode=True))
    return Change.model_validate(
        {
            "entity": "avatar",
            "id": avatar_id,
            "field": "counts.sources",
            "from": before,
            "to": total,
        }
    )


def _sync_shared(
    avatar_id: str, metas: dict[str, SourceMeta], settings: Settings, dry_run: bool
) -> tuple[Change | None, Change | None]:
    path = settings.avatars_dir / avatar_id / "sources.jsonl"
    old = path.read_text(encoding="utf-8") if path.is_file() else ""
    new = _shared_text(metas)
    total = len(new.splitlines())
    shared: Change | None = None
    if old != new:
        if not dry_run:
            _write(path, new)
        shared = Change.model_validate(
            {
                "entity": "avatar",
                "id": avatar_id,
                "field": "sources.jsonl",
                "from": len(old.splitlines()),
                "to": total,
            }
        )
    return shared, _sync_counts(avatar_id, total, settings, dry_run)


def add_sources(
    avatar_id: str, sources: list[SourceMeta], settings: Settings, dry_run: bool
) -> AddOutcome:
    require_avatar(avatar_id, settings)
    metas = read_library_sources(avatar_id, settings)
    _check_in_sync(avatar_id, metas, settings)
    by_url = {url_key(m.url): m.id for m in metas.values()}
    added: list[SourceMeta] = []
    unchanged: list[str] = []
    refused: list[Refusal] = []
    for meta in sources:
        known = metas.get(meta.id)
        if known is not None:
            if known == meta:
                unchanged.append(meta.id)
            else:
                refused.append(Refusal(id=meta.id, reason="the id exists with different content"))
            continue
        owner = by_url.get(url_key(meta.url))
        if owner is not None:
            refused.append(Refusal(id=meta.id, reason=f"the same url is already source '{owner}'"))
            continue
        metas[meta.id] = meta
        by_url[url_key(meta.url)] = meta.id
        added.append(meta)
    shared_change, counts_change = (
        _sync_shared(avatar_id, metas, settings, dry_run=True) if added else (None, None)
    )
    if added and not dry_run:
        for meta in added:
            _write_meta(avatar_id, meta, settings)
        shared_change, counts_change = _sync_shared(avatar_id, metas, settings, dry_run=False)
    return AddOutcome(
        added=[m.id for m in added],
        unchanged=unchanged,
        refused=refused,
        shared_change=shared_change,
        counts_change=counts_change,
    )


def _find(
    avatar_id: str, source_id: str, settings: Settings
) -> tuple[dict[str, SourceMeta], SourceMeta]:
    require_avatar(avatar_id, settings)
    metas = read_library_sources(avatar_id, settings)
    if source_id not in metas:
        raise CommandRefused(
            f"avatar '{avatar_id}' has no source '{source_id}'",
            hint="run 'mindavatar source list' to see the sources",
        )
    _check_in_sync(avatar_id, metas, settings)
    return metas, metas[source_id]


def mark_source(
    avatar_id: str, source_id: str, state: str, settings: Settings, dry_run: bool
) -> MarkOutcome:
    metas, meta = _find(avatar_id, source_id, settings)
    if meta.state == state:
        return MarkOutcome(source_id=source_id, before=state, after=state, unchanged=True)
    folder = _sources_dir(settings, avatar_id) / source_id
    if state in ("candidate", "accepted") and (folder / "transcript.jsonl").exists():
        raise CommandRefused(
            f"source '{source_id}' already has a transcript, so it cannot go back to '{state}'",
            hint="mark it 'rejected' to keep its files out of the avatar",
        )
    changed = meta.model_copy(update={"state": state})
    metas[source_id] = changed
    if not dry_run:
        _write_meta(avatar_id, changed, settings)
    shared_change, counts_change = _sync_shared(avatar_id, metas, settings, dry_run)
    return MarkOutcome(
        source_id=source_id,
        before=meta.state,
        after=state,
        unchanged=False,
        shared_change=shared_change,
        counts_change=counts_change,
    )


def record_fetch(
    avatar_id: str,
    source_id: str,
    state: str,
    method: str | None,
    fetched_at: datetime | None,
    settings: Settings,
) -> None:
    metas, meta = _find(avatar_id, source_id, settings)
    changed = SourceMeta.model_validate(
        meta.model_dump() | {"state": state, "method": method, "fetched_at": fetched_at}
    )
    metas[source_id] = changed
    _write_meta(avatar_id, changed, settings)
    _sync_shared(avatar_id, metas, settings, dry_run=False)


def redate_sources(
    avatar_id: str,
    new_dates: dict[str, tuple[date, DatePrecision]],
    settings: Settings,
    dry_run: bool,
) -> list[Change]:
    """Replace the date of sources; the old date moves to `upload_date` (kept if already set)."""
    require_avatar(avatar_id, settings)
    metas = read_library_sources(avatar_id, settings)
    _check_in_sync(avatar_id, metas, settings)
    changes: list[Change] = []
    for source_id, (when, precision) in sorted(new_dates.items()):
        meta = metas.get(source_id)
        if meta is None:
            raise CommandRefused(f"avatar '{avatar_id}' has no source '{source_id}'")
        changed = meta.model_copy(
            update={
                "date": when,
                "date_precision": precision,
                "upload_date": meta.upload_date or meta.date,
            }
        )
        metas[source_id] = changed
        if not dry_run:
            _write_meta(avatar_id, changed, settings)
        changes.append(
            Change.model_validate(
                {
                    "entity": "source",
                    "id": source_id,
                    "field": "date",
                    "from": meta.date.isoformat(),
                    "to": when.isoformat(),
                }
            )
        )
    if changes:
        shared, _ = _sync_shared(avatar_id, metas, settings, dry_run)
        if shared:
            changes.append(shared)
    return changes


def remove_source(
    avatar_id: str, source_id: str, settings: Settings, dry_run: bool
) -> RemoveOutcome:
    metas, meta = _find(avatar_id, source_id, settings)
    folder = _sources_dir(settings, avatar_id) / source_id
    extra = sorted(p.name for p in folder.iterdir() if p.name != "meta.json")
    if extra:
        raise CommandRefused(
            f"source '{source_id}' holds fetched files ({', '.join(extra)}); nothing was removed",
            hint="use 'mindavatar source mark --state rejected' instead",
        )
    del metas[source_id]
    if not dry_run:
        shutil.rmtree(folder)
    shared_change, counts_change = _sync_shared(avatar_id, metas, settings, dry_run)
    return RemoveOutcome(
        source_id=source_id,
        state=meta.state,
        shared_change=shared_change,
        counts_change=counts_change,
    )
