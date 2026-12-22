from datetime import UTC, datetime
from pathlib import Path

from helpers import AVATAR, run
from mindavatar.core.audit import read_audit
from mindavatar.core.model.batches import load_batch
from speaker_helpers import add_source, speakers, transcript_rows, unmarked, work
from test_speakers_run import _setup


def _next_ids(batch_id: str) -> list[str]:
    result, _ = run("job next", {"batch_id": batch_id, "limit": 100})
    return [i["item_id"] for i in result.data["items"]]


def _reject(source_id: str) -> None:
    _, code = run("source mark", {"avatar_id": AVATAR, "source_id": source_id, "state": "rejected"})
    assert code == 0


def test_a_dropped_source_does_not_hold_back_step_c(tmp_path: Path) -> None:
    settings = _setup()
    first, _ = speakers()
    batch_id = first.data["batch_id"]
    _reject("b-two")
    before = transcript_rows(settings, "b-two")

    dropped, code = speakers({"drop_items": True})
    assert code == 0 and dropped.data["step"] == "B"
    assert dropped.data["skipped_items"] == 1 and dropped.data["dropped_items"] == 1
    assert dropped.data["dropped_sources"] == 1 and dropped.data["pending"] == 2
    assert dropped.data["skipped"] == 1
    assert _next_ids(batch_id) == ["a-one:1", "a-one:2"]
    assert load_batch(batch_id, settings).skipped_file.is_file()

    work(tmp_path, batch_id)
    final, code = speakers()
    assert code == 0 and final.data["step"] == "C"
    assert final.data["sources_marked"] == ["a-one"]
    assert final.data["sources_dropped"] == ["b-two"]
    assert transcript_rows(settings, "b-two") == before
    assert not (settings.library_dir / AVATAR / "sources" / "b-two" / "speakers.json").exists()
    month = datetime.now(UTC).strftime("%Y-%m")
    records = [r for r in read_audit(settings.library_dir, month) if r.action == "source.speakers"]
    assert any(
        c.get("field") == "skipped_items" and c.get("id") == batch_id
        for r in records
        for c in r.changes
    )


def test_without_drop_items_step_c_runs_once_kept_items_are_done(tmp_path: Path) -> None:
    settings = _setup()
    first, _ = speakers()
    batch_id = first.data["batch_id"]
    _reject("b-two")
    waiting, _ = speakers()
    assert waiting.data["step"] == "B" and waiting.data["pending"] == 2
    assert waiting.data["dropped_items"] == 1 and "drop_items" in waiting.data["next_step"]
    assert _next_ids(batch_id) == ["a-one:1", "a-one:2", "b-two:1"]
    dry, _ = speakers({"drop_items": True}, dry_run=True)
    assert dry.data["skipped_items"] == 1
    assert not load_batch(batch_id, settings).skipped_file.exists()
    work(tmp_path, batch_id)
    final, _ = speakers()
    assert final.data["step"] == "C" and final.data["sources_dropped"] == ["b-two"]
    assert final.data["sources_marked"] == ["a-one"]


def test_nothing_dropped_the_flow_is_unchanged(tmp_path: Path) -> None:
    settings = _setup()
    add_source(settings, "e-late", unmarked(10), when="2024-05-05")
    first, _ = speakers()
    waiting, _ = speakers({"drop_items": True})
    assert waiting.data["step"] == "B" and waiting.data["skipped_items"] == 0
    assert waiting.data["pending"] == 4 and waiting.data["dropped_items"] == 0
    work(tmp_path, first.data["batch_id"])
    final, _ = speakers()
    assert final.data["sources_marked"] == ["a-one", "b-two", "e-late"]
    assert final.data["sources_dropped"] == []
