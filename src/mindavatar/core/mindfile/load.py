import json
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ValidationError

from mindavatar.core.mindfile.models import (
    AvatarManifest,
    LocalAvatar,
    LocalSource,
    MapTexts,
    Quote,
    Score,
    SharedAvatar,
    Source,
    SourceMeta,
    Statement,
    TranscriptPiece,
)

MAP_FILES = {
    "beliefs": "beliefs.md",
    "mental_models": "mental-models.md",
    "style": "style.md",
    "timeline": "timeline.md",
}


class MindFileError(Exception):
    def __init__(self, path: Path, message: str, line: int | None = None) -> None:
        where = f"{path}:{line}" if line is not None else str(path)
        super().__init__(f"{where}: {message}")
        self.path = path
        self.line = line


def _describe(error: ValidationError) -> str:
    return "; ".join(
        f"{'.'.join(str(p) for p in e['loc']) or 'record'}: {e['msg']}" for e in error.errors()
    )


def _validate[M: BaseModel](model: type[M], data: Any, path: Path, line: int | None = None) -> M:
    try:
        return model.model_validate(data)
    except ValidationError as error:
        raise MindFileError(path, _describe(error), line) from error


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise MindFileError(path, "required file is missing") from None
    except UnicodeDecodeError as error:
        raise MindFileError(path, f"not valid UTF-8: {error.reason}") from error


def read_jsonl[M: BaseModel](path: Path, model: type[M]) -> list[M]:
    records: list[M] = []
    for number, raw in enumerate(_read_text(path).split("\n"), start=1):
        line = raw.rstrip("\r")
        if not line.strip():
            continue
        try:
            data = json.loads(line)
        except json.JSONDecodeError as error:
            raise MindFileError(path, f"bad JSON: {error.msg}", number) from error
        records.append(_validate(model, data, path, number))
    return records


def _read_optional_jsonl[M: BaseModel](path: Path, model: type[M]) -> list[M] | None:
    return read_jsonl(path, model) if path.is_file() else None


def _read_json[M: BaseModel](path: Path, model: type[M]) -> M:
    try:
        data = json.loads(_read_text(path))
    except json.JSONDecodeError as error:
        raise MindFileError(path, f"bad JSON: {error.msg}", error.lineno) from error
    return _validate(model, data, path)


def _read_manifest(path: Path) -> AvatarManifest:
    try:
        data = yaml.safe_load(_read_text(path))
    except yaml.YAMLError as error:
        raise MindFileError(path, f"bad YAML: {error}") from error
    return _validate(AvatarManifest, data, path)


def load_shared(path: Path | str) -> SharedAvatar:
    root = Path(path)
    if not root.is_dir():
        raise MindFileError(root, "avatar folder does not exist")
    map_texts = {field: _read_text(root / "map" / name) for field, name in MAP_FILES.items()}
    score_path = root / "score.json"
    return SharedAvatar(
        manifest=_read_manifest(root / "avatar.yaml"),
        sources=read_jsonl(root / "sources.jsonl", Source),
        quotes=read_jsonl(root / "quotes.jsonl", Quote),
        map=MapTexts(**map_texts),
        score=_read_json(score_path, Score) if score_path.is_file() else None,
        statements=_read_optional_jsonl(root / "statements.jsonl", Statement),
    )


def load_local(path: Path | str) -> LocalAvatar:
    root = Path(path)
    if not root.is_dir():
        raise MindFileError(root, "library folder does not exist")
    sources: dict[str, LocalSource] = {}
    sources_dir = root / "sources"
    if sources_dir.is_dir():
        for folder in sorted(p for p in sources_dir.iterdir() if p.is_dir()):
            meta = _read_json(folder / "meta.json", SourceMeta)
            transcript = _read_optional_jsonl(folder / "transcript.jsonl", TranscriptPiece)
            sources[folder.name] = LocalSource(meta=meta, transcript=transcript or [])
    return LocalAvatar(
        statements=_read_optional_jsonl(root / "statements.jsonl", Statement) or [],
        sources=sources,
    )
