import json
from pathlib import Path
from typing import Any

from helpers import AVATAR, make_avatar, run
from mindavatar.core.mindfile.models import SourceMeta
from mindavatar.core.settings import Settings
from mindavatar.core.sources import add_sources
from model_jobs.fakes import ScriptedWorker
from sort_helpers import cand, snapshot, vid, write_candidates


def source(number: int, when: str = "2026-03-01", state: str = "accepted") -> SourceMeta:
    return SourceMeta.model_validate(
        {
            "id": f"yt-{vid(number)}",
            "kind": "youtube",
            "role": "own-words",
            "title": f"Ada Example talk number {number}",
            "url": f"https://www.youtube.com/watch?v={vid(number)}",
            "date": when,
            "date_precision": "day",
            "publisher": "Example Summit",
            "talk_kind": "talk",
            "language": "en",
            "rights": "copyrighted",
            "state": state,
        }
    )


def setup(settings: Settings, sources: list[SourceMeta]) -> None:
    add_sources(AVATAR, sources, settings, dry_run=False)
    write_candidates(
        settings,
        [cand(n, description="Recorded in 2009." if n == 1 else None) for n in (1, 2, 3, 4)],
    )


def dates(params: dict[str, Any] | None = None, *, dry_run: bool = False) -> Any:
    return run("source dates", {"avatar_id": AVATAR, **(params or {})}, dry_run=dry_run)


def answer(talk: str | None, precision: str | None, item: str) -> dict[str, Any]:
    return {"source_id": item, "talk_date": talk, "precision": precision, "evidence": "made up"}


def work(tmp_path: Path, batch_id: str, table: dict[str, dict[str, Any]]) -> None:
    ScriptedWorker(tmp_path, lambda item_id, _i: table[item_id]).work_all(batch_id)


def metas(settings: Settings) -> dict[str, dict[str, Any]]:
    folder = settings.library_dir / AVATAR / "sources"
    found = [json.loads((p / "meta.json").read_text(encoding="utf-8")) for p in folder.iterdir()]
    return {m["id"]: m for m in found}


def shared(settings: Settings) -> dict[str, dict[str, Any]]:
    text = (settings.avatars_dir / AVATAR / "sources.jsonl").read_text(encoding="utf-8")
    return {r["id"]: r for r in map(json.loads, text.splitlines())}


def test_prepare_asks_only_youtube_sources_in_the_right_states(tmp_path: Path) -> None:
    settings = make_avatar()
    setup(settings, [source(1), source(2, state="rejected"), source(3, state="fetched")])
    result, code = dates()
    assert code == 0, result.error
    assert result.data["asked"] == 2 and result.data["skipped_other"] == 1
    items_file = settings.library_dir / "_jobs" / result.data["batch_id"] / "items.jsonl"
    items = {
        r["item_id"]: r["input"] for r in map(json.loads, items_file.read_text().split("\n")[:-1])
    }
    assert sorted(items) == [f"yt-{vid(1)}", f"yt-{vid(3)}"]
    first = items[f"yt-{vid(1)}"]
    assert first["description"] == "Recorded in 2009." and first["upload_date"] == "2026-03-01"
    assert first["channel"] == "Example Summit"


def test_prepare_dry_run_makes_no_batch(tmp_path: Path) -> None:
    settings = make_avatar()
    setup(settings, [source(1)])
    result, code = dates(dry_run=True)
    assert code == 0 and result.data["asked"] == 1 and result.data["batch_id"] is None
    assert not (settings.library_dir / "_jobs").exists()


def test_apply_changes_only_earlier_dates_and_keeps_the_upload_date(tmp_path: Path) -> None:
    settings = make_avatar()
    setup(settings, [source(1), source(2), source(3), source(4, "2010-05-05")])
    batch = dates()[0].data["batch_id"]
    ids = [f"yt-{vid(n)}" for n in (1, 2, 3, 4)]
    work(
        tmp_path,
        batch,
        {
            ids[0]: answer("2009-01-01", "year", ids[0]),
            ids[1]: answer(None, None, ids[1]),
            ids[2]: answer("2026-03-01", "day", ids[2]),
            ids[3]: answer("2010-01-01", "year", ids[3]),
        },
    )
    before = snapshot(settings.library_dir / AVATAR) | snapshot(settings.avatars_dir / AVATAR)
    dry, code = dates({"batch_id": batch}, dry_run=True)
    assert code == 0 and dry.data["changed_dates"] == 1
    assert before == snapshot(settings.library_dir / AVATAR) | snapshot(
        settings.avatars_dir / AVATAR
    )
    result, code = dates({"batch_id": batch})
    assert code == 0, result.error
    assert result.data["changed_dates"] == 1 and result.data["changed_sources"] == [ids[0]]
    assert result.data["no_date_given"] == 1 and result.data["date_not_earlier"] == [ids[2], ids[3]]
    assert result.verify is not None and result.verify.passed
    after = metas(settings)
    assert (after[ids[0]]["date"], after[ids[0]]["date_precision"]) == ("2009-01-01", "year")
    assert after[ids[0]]["upload_date"] == "2026-03-01"
    assert after[ids[2]]["date"] == "2026-03-01" and "upload_date" not in after[ids[2]]
    assert after[ids[3]]["date"] == "2010-05-05"
    row = shared(settings)[ids[0]]
    assert row["date"] == "2009-01-01" and row["date_precision"] == "year"
    assert "upload_date" not in row
    _, verify_code = run("avatar verify", {"avatar_id": AVATAR})
    assert verify_code == 0


def test_after_apply_the_next_prepare_skips_every_checked_source(tmp_path: Path) -> None:
    settings = make_avatar()
    setup(settings, [source(1), source(2)])
    batch = dates()[0].data["batch_id"]
    ids = [f"yt-{vid(n)}" for n in (1, 2)]
    work(
        tmp_path,
        batch,
        {ids[0]: answer("2009-06-01", "month", ids[0]), ids[1]: answer(None, None, ids[1])},
    )
    dates({"batch_id": batch})
    again = dates()[0]
    assert again.data["asked"] == 0 and again.data["skipped_already_checked"] == 2
    assert again.data["batch_id"] is None
    meta = metas(settings)[ids[0]]
    assert meta["date"] == "2009-06-01" and meta["upload_date"] == "2026-03-01"


def test_apply_twice_changes_nothing_the_second_time(tmp_path: Path) -> None:
    settings = make_avatar()
    setup(settings, [source(1)])
    batch = dates()[0].data["batch_id"]
    work(tmp_path, batch, {f"yt-{vid(1)}": answer("2009-01-01", "year", f"yt-{vid(1)}")})
    dates({"batch_id": batch})
    before = snapshot(settings.library_dir / AVATAR)
    result, code = dates({"batch_id": batch})
    assert code == 0 and result.data["changed_dates"] == 0
    assert before == snapshot(settings.library_dir / AVATAR)


def test_apply_refuses_a_batch_that_does_not_exist(tmp_path: Path) -> None:
    settings = make_avatar()
    setup(settings, [source(1)])
    result, code = dates({"batch_id": "b_20261215_00000000"})
    assert code != 0 and not result.ok
    assert settings.library_dir.is_dir()


def test_a_date_without_precision_is_not_a_valid_answer() -> None:
    import pytest
    from pydantic import ValidationError

    from mindavatar.readers.youtube.dates_kind import DatesOut

    with pytest.raises(ValidationError):
        DatesOut(source_id="x", talk_date="2009-01-01", precision=None, evidence="e")
    with pytest.raises(ValidationError):
        DatesOut(source_id="x", talk_date="2009-13-01", precision="day", evidence="e")
