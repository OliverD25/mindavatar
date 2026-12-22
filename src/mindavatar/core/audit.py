import json
import os
import re
import secrets
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from mindavatar.core.commands import Door

ACTOR_VARIABLE = "MINDAVATAR_ACTOR"
UNKNOWN_ACTOR = "user:unknown"
MASK = "***"
AUDIT_FOLDER = "_audit"

_SECRET_NAME = re.compile(r"token|secret|password|key|credential", re.IGNORECASE)


class AuditRecord(BaseModel):
    audit_id: str
    time: str
    actor: str
    door: Door
    action: str
    inputs: dict[str, Any]
    ok: bool
    changes: list[dict[str, Any]]
    verify: dict[str, Any] | None
    error: dict[str, Any] | None


def current_actor() -> str:
    return os.environ.get(ACTOR_VARIABLE) or UNKNOWN_ACTOR


def mask_secrets(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            k: MASK if _SECRET_NAME.search(str(k)) else mask_secrets(v) for k, v in value.items()
        }
    if isinstance(value, list):
        return [mask_secrets(v) for v in value]
    return value


def new_audit_id(now: datetime) -> str:
    return f"a_{now:%Y%m%d}_{secrets.token_hex(4)}"


def now_utc() -> datetime:
    return datetime.now(UTC)


def format_time(now: datetime) -> str:
    return now.strftime("%Y-%m-%dT%H:%M:%S.") + f"{now.microsecond // 1000:03d}Z"


def audit_file(library_dir: Path, month: str) -> Path:
    return library_dir / AUDIT_FOLDER / f"{month}.jsonl"


def write_audit(library_dir: Path, record: AuditRecord) -> str:
    month = record.time[:7]
    path = audit_file(library_dir, month)
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(record.model_dump(mode="json"), ensure_ascii=False)
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(line + "\n")
    return record.audit_id


def read_audit(library_dir: Path, month: str) -> list[AuditRecord]:
    path = audit_file(library_dir, month)
    if not path.is_file():
        return []
    lines = path.read_text(encoding="utf-8").splitlines()
    return [AuditRecord.model_validate_json(line) for line in lines if line.strip()]
