import json
from pathlib import Path

from helpers import AVATAR, make_avatar, run
from mindavatar.core.mindfile import TranscriptPiece
from mindavatar.core.settings import Settings
from mindavatar.core.share_gate import check_avatar
from speaker_helpers import add_source, speakers, state_of, unmarked, work


def marked_avatar(tmp_path: Path) -> tuple[Settings, Path]:
    settings = make_avatar()
    add_source(settings, "a-1", unmarked(4))
    assert speakers()[1] == 0
    work(tmp_path, state_of(settings)["batch_id"])
    assert speakers()[1] == 0
    add_source(settings, "b-1", unmarked(3))  # never marked
    root = settings.avatars_dir / AVATAR
    lines = []
    for sid in ("a-1", "b-1"):
        meta = settings.library_dir / AVATAR / "sources" / sid / "meta.json"
        record = json.loads(meta.read_text(encoding="utf-8"))
        for key in ("state", "fetched_at", "method", "upload_date"):
            record.pop(key, None)
        lines.append(json.dumps(record) + "\n")
    (root / "sources.jsonl").write_text("".join(lines), encoding="utf-8")
    return settings, root


def test_recipe_holds_ranges_and_no_words(tmp_path: Path) -> None:
    settings, root = marked_avatar(tmp_path)
    result, code = run("avatar recipe", {"avatar_id": AVATAR})
    assert code == 0
    assert result.data["skipped"] == {"no speaker marks": ["b-1"]}
    text = (root / "speakers.jsonl").read_text(encoding="utf-8")
    assert [json.loads(x) for x in text.splitlines()] == [
        {
            "format_version": 0,
            "source_id": "a-1",
            "ranges": [[0.0, 10.0, "other"], [10.0, 40.0, "person"]],
        }
    ]
    piece = TranscriptPiece.model_validate(unmarked(1)[0])
    assert not set(piece.text.split()) & set(text.replace('"', " ").split())
    gate = {c.name: c.status for c in check_avatar(AVATAR, settings).checks}
    assert gate["no-full-text"] == "pass"


def test_dry_run_and_second_run_change_nothing(tmp_path: Path) -> None:
    _, root = marked_avatar(tmp_path)
    result, code = run("avatar recipe", {"avatar_id": AVATAR}, dry_run=True)
    assert code == 0 and result.changes and not (root / "speakers.jsonl").exists()
    assert run("avatar recipe", {"avatar_id": AVATAR})[1] == 0
    result, code = run("avatar recipe", {"avatar_id": AVATAR})
    assert code == 0 and result.changes == []


def test_changed_transcript_is_left_out_and_reported(tmp_path: Path) -> None:
    settings, root = marked_avatar(tmp_path)
    assert run("avatar recipe", {"avatar_id": AVATAR})[1] == 0
    path = settings.library_dir / AVATAR / "sources" / "a-1" / "transcript.jsonl"
    path.write_text(path.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    before = (root / "speakers.jsonl").read_bytes()
    result, code = run("avatar recipe", {"avatar_id": AVATAR})
    assert code == 0 and result.warnings
    assert result.data["skipped"]["transcript changed since marking"] == ["a-1"]
    assert (root / "speakers.jsonl").read_bytes() == before
