import json
from collections.abc import Mapping
from pathlib import Path

import pytest

from mindavatar.core.label import LABEL
from mindavatar.core.mindfile import (
    MindFileError,
    extract_citations,
    load_local,
    load_shared,
)

MANIFEST = f"""\
format_version: 0
id: ada-example
name: Ada Example
summary: Made up.
public_figure_note: Made up.
label: {LABEL}
rights: recipe
language: en
"""

SOURCE = {
    "id": "art-1",
    "kind": "article",
    "role": "own-words",
    "title": "T",
    "url": "https://example.org/a",
    "date": "2023-11-01",
    "date_precision": "day",
    "talk_kind": "written",
    "language": "en",
    "rights": "copyrighted",
}
QUOTE = {"id": "q1", "source_id": "art-1", "date": "2023-11-01", "text": "Short.", "topics": []}


def _jsonl(*records: Mapping[str, object]) -> str:
    return "".join(json.dumps(r) + "\n" for r in records)


def make_shared(root: Path) -> Path:
    avatar = root / "ada-example"
    (avatar / "map").mkdir(parents=True)
    (avatar / "avatar.yaml").write_text(MANIFEST, encoding="utf-8")
    (avatar / "sources.jsonl").write_text(_jsonl(SOURCE), encoding="utf-8")
    (avatar / "quotes.jsonl").write_text(_jsonl(QUOTE), encoding="utf-8")
    for name in ("beliefs", "mental-models", "style", "timeline"):
        (avatar / "map" / f"{name}.md").write_text(f"# {name}\n", encoding="utf-8")
    return avatar


def test_good_shared_avatar_loads(tmp_path: Path) -> None:
    avatar = load_shared(make_shared(tmp_path))
    assert avatar.manifest.id == "ada-example"
    assert avatar.manifest.licence == "CC-BY-4.0"
    assert [s.id for s in avatar.sources] == ["art-1"]
    assert avatar.quotes[0].text == "Short."
    assert avatar.score is None
    assert avatar.statements is None


def test_bad_json_line_reports_file_and_line(tmp_path: Path) -> None:
    path = make_shared(tmp_path)
    (path / "quotes.jsonl").write_text(_jsonl(QUOTE) + "{not json}\n", encoding="utf-8")
    with pytest.raises(MindFileError) as error:
        load_shared(path)
    assert error.value.line == 2
    assert str(path / "quotes.jsonl") in str(error.value)
    assert ":2:" in str(error.value)


def test_unknown_field_fails(tmp_path: Path) -> None:
    path = make_shared(tmp_path)
    (path / "sources.jsonl").write_text(_jsonl({**SOURCE, "extra": 1}), encoding="utf-8")
    with pytest.raises(MindFileError, match="extra"):
        load_shared(path)


def test_wrong_label_fails(tmp_path: Path) -> None:
    path = make_shared(tmp_path)
    (path / "avatar.yaml").write_text(MANIFEST.replace(LABEL, "Real person."), encoding="utf-8")
    with pytest.raises(MindFileError, match="label"):
        load_shared(path)


def test_wrong_format_version_fails(tmp_path: Path) -> None:
    path = make_shared(tmp_path)
    (path / "avatar.yaml").write_text(
        MANIFEST.replace("format_version: 0", "format_version: 1"), encoding="utf-8"
    )
    with pytest.raises(MindFileError, match="format_version"):
        load_shared(path)


def test_quote_over_300_characters_fails(tmp_path: Path) -> None:
    path = make_shared(tmp_path)
    (path / "quotes.jsonl").write_text(_jsonl({**QUOTE, "text": "x" * 301}), encoding="utf-8")
    with pytest.raises(MindFileError, match="quotes.jsonl:1"):
        load_shared(path)


def test_score_out_of_range_fails(tmp_path: Path) -> None:
    path = make_shared(tmp_path)
    score = {
        "format_version": 0,
        "date": "2026-12-15",
        "questions": 3,
        "score": 1.5,
        "method": "m",
        "build": "b",
    }
    (path / "score.json").write_text(json.dumps(score), encoding="utf-8")
    with pytest.raises(MindFileError, match="score"):
        load_shared(path)


def test_missing_required_file_fails(tmp_path: Path) -> None:
    path = make_shared(tmp_path)
    (path / "map" / "style.md").unlink()
    with pytest.raises(MindFileError, match="style.md"):
        load_shared(path)


def test_bad_avatar_id_fails(tmp_path: Path) -> None:
    path = make_shared(tmp_path)
    (path / "avatar.yaml").write_text(
        MANIFEST.replace("id: ada-example", "id: Ada_Example"), encoding="utf-8"
    )
    with pytest.raises(MindFileError, match="id"):
        load_shared(path)


def test_local_avatar_loads(tmp_path: Path) -> None:
    folder = tmp_path / "ada-example"
    source_dir = folder / "sources" / "art-1"
    source_dir.mkdir(parents=True)
    meta = {**SOURCE, "state": "fetched", "method": "text"}
    (source_dir / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    piece = {"start_s": 0, "end_s": 2.5, "text": "Hi.", "speaker": "person"}
    (source_dir / "transcript.jsonl").write_text(_jsonl(piece), encoding="utf-8")
    statement = {"id": "s1", "source_id": "art-1", "date": "2023-11-01", "text": "Hi."}
    (folder / "statements.jsonl").write_text(_jsonl(statement), encoding="utf-8")
    local = load_local(folder)
    assert local.sources["art-1"].meta.state == "fetched"
    assert local.sources["art-1"].transcript[0].speaker == "person"
    assert local.statements[0].topics == []


def test_local_source_without_meta_fails(tmp_path: Path) -> None:
    (tmp_path / "sources" / "art-1").mkdir(parents=True)
    with pytest.raises(MindFileError, match="meta.json"):
        load_local(tmp_path)


def test_citation_extractor_finds_both_forms_and_ignores_malformed() -> None:
    text = (
        "Audio [src:yt-abc_D-1@312] and text [src:art-1]. "
        "Bad: [src:] [src:@5] [src:yt-abc@] [src:yt-abc@x] [src: art-1] [src:art-1@1.5] [src art-1]"
    )
    found = [(c.source_id, c.seconds) for c in extract_citations(text)]
    assert found == [("yt-abc_D-1", 312), ("art-1", None)]
