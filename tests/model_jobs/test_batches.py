import json
from pathlib import Path

import pytest

from mindavatar.core.model.batches import (
    BatchError,
    JobItem,
    SubmittedResult,
    batch_status,
    create_batch,
    list_batches,
    load_batch,
    pending_items,
    read_results,
    submit_results,
)
from mindavatar.core.model.kinds import KindError, KindRegistry
from mindavatar.core.settings import Settings
from model_jobs.fakes import EchoOut


def _items(count: int) -> list[JobItem]:
    return [JobItem(item_id=f"i{n}", input={"text": f"t{n}"}) for n in range(count)]


def _ok(item_id: str, echo: str = "x") -> SubmittedResult:
    return SubmittedResult(item_id=item_id, output={"echo": echo})


def test_create_writes_three_files(fresh_kinds: KindRegistry, settings: Settings) -> None:
    batch = create_batch("echo-test", _items(3), "jensen-huang", "a note", settings, False)
    assert batch.batch_id.startswith("b_")
    assert batch.folder == settings.library_dir / "_jobs" / batch.batch_id
    assert sorted(p.name for p in batch.folder.iterdir()) == [
        "batch.json",
        "items.jsonl",
        "results.jsonl",
    ]
    record = json.loads((batch.folder / "batch.json").read_text(encoding="utf-8"))
    assert record["kind"] == "echo-test"
    assert record["avatar_id"] == "jensen-huang"
    assert record["total"] == 3
    assert "folder" not in record
    lines = (batch.folder / "items.jsonl").read_text(encoding="utf-8").split("\n")
    assert json.loads(lines[0]) == {"item_id": "i0", "input": {"text": "t0"}}
    assert b"\r" not in (batch.folder / "items.jsonl").read_bytes()
    assert load_batch(batch.batch_id, settings).total == 3
    assert [b.batch_id for b in list_batches(settings)] == [batch.batch_id]


def test_create_keeps_non_ascii_and_u2028(fresh_kinds: KindRegistry, settings: Settings) -> None:
    text = "Привіт\u2028світ"
    batch = create_batch(
        "echo-test", [JobItem(item_id="a", input={"text": text})], None, "", settings, False
    )
    assert "Привіт" in batch.items_file.read_text(encoding="utf-8")
    assert [i.input["text"] for i in pending_items(batch)] == [text]


def test_create_validates(fresh_kinds: KindRegistry, settings: Settings) -> None:
    with pytest.raises(BatchError, match="input model"):
        create_batch("echo-test", [JobItem(item_id="a", input={"x": 1})], None, "", settings, False)
    with pytest.raises(BatchError, match="duplicate"):
        create_batch("echo-test", _items(1) + _items(1), None, "", settings, False)
    with pytest.raises(BatchError, match="at least one"):
        create_batch("echo-test", [], None, "", settings, False)
    with pytest.raises(BatchError, match="one line"):
        create_batch("echo-test", _items(1), None, "a\nb", settings, False)
    with pytest.raises(KindError):
        create_batch("nope", _items(1), None, "", settings, False)
    assert list_batches(settings) == []


def test_create_needs_the_library(fresh_kinds: KindRegistry, settings: Settings) -> None:
    missing = Settings(library_dir=settings.library_dir / "none", avatars_dir=settings.avatars_dir)
    with pytest.raises(BatchError, match="no library"):
        create_batch("echo-test", _items(1), None, "", missing, False)


def test_dry_run_writes_nothing(fresh_kinds: KindRegistry, settings: Settings) -> None:
    batch = create_batch("echo-test", _items(2), None, "", settings, True)
    assert batch.total == 2
    assert not (settings.library_dir / "_jobs").exists()


def test_load_refuses_bad_and_unknown_ids(fresh_kinds: KindRegistry, settings: Settings) -> None:
    with pytest.raises(BatchError, match="bad batch id"):
        load_batch("../..", settings)
    with pytest.raises(BatchError, match="no batch"):
        load_batch("b_20260101_00000000", settings)


def test_pending_order_and_limit(fresh_kinds: KindRegistry, settings: Settings) -> None:
    batch = create_batch("echo-test", _items(5), None, "", settings, False)
    assert [i.item_id for i in pending_items(batch, 2)] == ["i0", "i1"]
    submit_results(batch, [_ok("i0"), _ok("i2")], "w", False)
    assert [i.item_id for i in pending_items(batch)] == ["i1", "i3", "i4"]
    assert [i.item_id for i in pending_items(batch, 2)] == ["i1", "i3"]


def test_submit_accepts_and_rejects_per_item(fresh_kinds: KindRegistry, settings: Settings) -> None:
    batch = create_batch("echo-test", _items(3), None, "", settings, False)
    results = [
        _ok("i0"),
        _ok("zzz"),
        SubmittedResult(item_id="i1", output={"wrong": 1}),
        _ok("i0", "again"),
        SubmittedResult(item_id="i2"),
        SubmittedResult(item_id="i2", output={"echo": "x"}, error="both"),
    ]
    outcome = submit_results(batch, results, "claude-code:haiku", False)
    assert outcome.accepted == ["i0"]
    reasons = {(r.item_id, r.reason.split(":")[0]) for r in outcome.rejected}
    assert ("zzz", "unknown item_id") in reasons
    assert ("i1", "output fails the output model") in reasons
    assert ("i0", "this item already has an output") in reasons
    assert ("i2", "give exactly one of output and error") in reasons
    lines = batch.results_file.read_text(encoding="utf-8").strip().split("\n")
    assert len(lines) == 1
    line = json.loads(lines[0])
    assert line["worker"] == "claude-code:haiku"
    assert line["output"] == {"echo": "x"}
    assert line["submitted"].endswith("Z")


def test_error_item_can_be_redone(fresh_kinds: KindRegistry, settings: Settings) -> None:
    batch = create_batch("echo-test", _items(2), None, "", settings, False)
    submit_results(batch, [SubmittedResult(item_id="i0", error="unreadable")], "w", False)
    assert batch_status(batch).errors == 1
    assert [i.item_id for i in pending_items(batch)] == ["i1"]
    outcome = submit_results(batch, [_ok("i0", "fixed")], "w", False)
    assert outcome.accepted == ["i0"]
    assert batch_status(batch).errors == 0
    assert read_results(batch)["i0"] == EchoOut(echo="fixed")
    again = submit_results(batch, [SubmittedResult(item_id="i0", error="late")], "w", False)
    assert again.rejected[0].reason == "this item already has an output"


def test_dry_run_submit_writes_nothing(fresh_kinds: KindRegistry, settings: Settings) -> None:
    batch = create_batch("echo-test", _items(2), None, "", settings, False)
    outcome = submit_results(batch, [_ok("i0")], "w", True)
    assert outcome.accepted == ["i0"]
    assert batch.results_file.read_text(encoding="utf-8") == ""


def test_status_and_read_results(fresh_kinds: KindRegistry, settings: Settings) -> None:
    batch = create_batch("echo-test", _items(4), None, "", settings, False)
    submit_results(
        batch,
        [_ok("i0", "a"), _ok("i1", "b"), SubmittedResult(item_id="i2", error="e")],
        "w",
        False,
    )
    status = batch_status(batch)
    assert (status.total, status.done, status.errors, status.pending) == (4, 2, 1, 1)
    assert read_results(batch) == {"i0": EchoOut(echo="a"), "i1": EchoOut(echo="b")}


def test_results_are_append_only(fresh_kinds: KindRegistry, settings: Settings) -> None:
    batch = create_batch("echo-test", _items(2), None, "", settings, False)
    submit_results(batch, [_ok("i0")], "w", False)
    first: Path = batch.results_file
    before = first.read_text(encoding="utf-8")
    submit_results(batch, [_ok("i1")], "w", False)
    assert first.read_text(encoding="utf-8").startswith(before)


def test_replace_corrects_an_output_and_keeps_the_old_line(
    fresh_kinds: KindRegistry, settings: Settings
) -> None:
    batch = create_batch("echo-test", _items(2), None, "", settings, False)
    submit_results(batch, [_ok("i0", "wrong")], "w", False)
    plain = submit_results(batch, [_ok("i0", "right")], "w", False)
    assert plain.rejected[0].reason == "this item already has an output"
    fixed = submit_results(batch, [_ok("i0", "right"), _ok("i1")], "w", False, replace=True)
    assert fixed.accepted == ["i0", "i1"]
    assert read_results(batch)["i0"] == EchoOut(echo="right")
    lines = [json.loads(x) for x in batch.results_file.read_text(encoding="utf-8").split("\n") if x]
    assert [(x["item_id"], x.get("replaced", False)) for x in lines] == [
        ("i0", False),
        ("i0", True),
        ("i1", False),
    ]
    assert batch_status(batch).done == 2
