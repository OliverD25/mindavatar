from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class Change(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    entity: str
    id: str
    field: str
    from_: Any = Field(alias="from")
    to: Any


class Verify(BaseModel):
    passed: bool
    checks: int


class ErrorInfo(BaseModel):
    message: str
    hint: str | None = None


class CommandResult(BaseModel):
    ok: bool = True
    action: str = ""
    dry_run: bool = False
    data: Any = None
    changes: list[Change] = []
    verify: Verify | None = None
    audit_id: str | None = None
    exception_id: str | None = None
    error: ErrorInfo | None = None
    warnings: list[str] = []
    # The library the audit line belongs to, when it is not the one from the settings
    # (for example "library init --path X"). Never part of the JSON.
    audit_library: Path | None = Field(default=None, exclude=True)

    def to_json_dict(self) -> dict[str, Any]:
        return self.model_dump(mode="json", by_alias=True)
