import json
import re
from pathlib import Path

import yaml
from pydantic import BaseModel

from mindavatar.core.holdout import HoldoutFile
from mindavatar.core.mindfile import (
    AvatarManifest,
    Quote,
    Score,
    Source,
    SourceMeta,
    Statement,
    TranscriptPiece,
    extract_citations,
)
from mindavatar.core.recipe import SpeakerRanges
from mindavatar.readers.books.passages import Passage
from mindavatar.readers.books.store import BookInfo

SPEC = Path(__file__).parents[2] / "docs" / "mind-file-format.md"
EXAMPLE_RE = re.compile(r"<!-- example: (\S+) -->\n```\w*\n(.*?)\n```", re.DOTALL)

JSONL_MODELS: dict[str, type[BaseModel]] = {
    "sources.jsonl": Source,
    "quotes.jsonl": Quote,
    "statements.jsonl": Statement,
    "transcript.jsonl": TranscriptPiece,
    "passages.jsonl": Passage,
    "speakers.jsonl": SpeakerRanges,
}
JSON_MODELS: dict[str, type[BaseModel]] = {
    "score.json": Score,
    "meta.json": SourceMeta,
    "book.json": BookInfo,
    "holdout.json": HoldoutFile,
}
MAP_FILES = ["map/beliefs.md", "map/mental-models.md", "map/style.md", "map/timeline.md"]
EXPECTED = ["avatar.yaml", *JSONL_MODELS, *JSON_MODELS, *MAP_FILES]


def _examples() -> dict[str, str]:
    return {name: body for name, body in EXAMPLE_RE.findall(SPEC.read_text(encoding="utf-8"))}


def test_every_file_has_an_example() -> None:
    missing = [name for name in EXPECTED if name not in _examples()]
    assert not missing, f"files without an example in the spec: {missing}"


def test_no_unknown_example_markers() -> None:
    assert set(_examples()) == set(EXPECTED)


def test_examples_validate() -> None:
    for name, body in _examples().items():
        if name == "avatar.yaml":
            AvatarManifest.model_validate(yaml.safe_load(body))
        elif name in JSONL_MODELS:
            for line in body.split("\n"):
                JSONL_MODELS[name].model_validate(json.loads(line))
        elif name in JSON_MODELS:
            JSON_MODELS[name].model_validate(json.loads(body))
        else:
            assert extract_citations(body), f"{name} example has no citation token"
