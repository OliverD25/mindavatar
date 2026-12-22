from pathlib import Path
from typing import Literal

from pydantic import BaseModel


class Check(BaseModel):
    name: str
    status: Literal["pass", "fail", "skipped"]
    message: str


class VerifyReport(BaseModel):
    avatar_id: str
    checks: list[Check]

    @property
    def failed(self) -> list[Check]:
        return [c for c in self.checks if c.status == "fail"]

    @property
    def passed(self) -> bool:
        return not self.failed


def judge(name: str, problems: list[str], ok_message: str) -> Check:
    if problems:
        return Check(name=name, status="fail", message=" | ".join(problems))
    return Check(name=name, status="pass", message=ok_message)


def skipped(name: str, reason: str) -> Check:
    return Check(name=name, status="skipped", message=reason)


def record_lines(path: Path) -> list[int]:
    """Line numbers of the non-empty lines, so record N can be named by its real line."""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return []
    return [n for n, line in enumerate(text.split("\n"), start=1) if line.strip()]


def at(path: Path, lines: list[int], index: int) -> str:
    return f"{path}:{lines[index] if index < len(lines) else index + 1}"
