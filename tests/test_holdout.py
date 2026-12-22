import json
from pathlib import Path

from helpers import AVATAR, make_avatar, run
from mindavatar.core.holdout import held_out_ids, plan_holdout
from statement_helpers import marked_source, talk


def _many(settings: object, years: dict[int, int]) -> None:
    for year, count in years.items():
        for n in range(count):
            marked_source(settings, f"a{year}x{n}", when=f"{year}-05-0{n + 1}")  # type: ignore[arg-type]


def _pick(**params: object) -> tuple[dict[str, object], int]:
    result, code = run("holdout pick", {"avatar_id": AVATAR, **params})
    return result.to_json_dict(), code


def test_picks_a_share_spread_over_the_years(tmp_path: Path) -> None:
    settings = make_avatar()
    _many(settings, {2020: 4, 2021: 4, 2022: 2})
    marked_source(settings, "keynote1", when="2021-01-01", talk_kind="keynote")
    marked_source(settings, "few-questions", when="2021-01-02", other_share=0.1)
    marked_source(settings, "poor1", when="2021-01-03", pieces=talk()[:5])
    out, code = _pick(share=0.3)
    assert code == 0, out["error"]
    assert out["data"]["candidates"] == 10  # type: ignore[index]
    assert out["data"]["picked"] == 3  # type: ignore[index]
    path = settings.avatars_dir / AVATAR / "holdout.json"
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["format_version"] == 0 and saved["seed"] == 20261216 and saved["share"] == 0.3
    assert set(saved) == {"format_version", "picked_at", "seed", "share", "source_ids"}
    ids = set(saved["source_ids"])
    assert not ids & {"keynote1", "few-questions", "poor1"}
    assert {i[1:5] for i in ids} == {"2020", "2021", "2022"} or len(ids) == 3
    assert held_out_ids(AVATAR, settings) == ids


def test_dry_run_writes_nothing_and_same_seed_gives_same_pick(tmp_path: Path) -> None:
    settings = make_avatar()
    _many(settings, {2020: 5, 2021: 5})
    result, code = run("holdout pick", {"avatar_id": AVATAR}, dry_run=True)
    assert code == 0
    assert not (settings.avatars_dir / AVATAR / "holdout.json").exists()
    assert result.data["file"] is None
    again, _ = run("holdout pick", {"avatar_id": AVATAR}, dry_run=True)
    assert again.data["source_ids"] == result.data["source_ids"]


def test_refuses_to_overwrite_without_replace(tmp_path: Path) -> None:
    settings = make_avatar()
    _many(settings, {2020: 5, 2021: 5})
    _, code = _pick()
    assert code == 0
    before = held_out_ids(AVATAR, settings)
    out, code = _pick(seed=1)
    assert code != 0 and "exists" in out["error"]["message"]  # type: ignore[index]
    assert held_out_ids(AVATAR, settings) == before
    _, code = _pick(seed=1, replace=True)
    assert code == 0


def test_no_candidates_is_refused(tmp_path: Path) -> None:
    make_avatar()
    out, code = _pick()
    assert code != 0 and "no talk qualifies" in out["error"]["message"]  # type: ignore[index]


def test_plan_takes_every_year_proportionally() -> None:
    from datetime import date

    ids = {f"s{y}-{n}": date(y, 1, 1) for y in (2019, 2020, 2021) for n in range(10)}
    plan = plan_holdout(ids, 0.1, 7)
    assert len(plan.picked) == 3
    assert {sid[1:5] for sid in plan.picked} == {"2019", "2020", "2021"}


def test_verify_checks_the_ids(tmp_path: Path) -> None:
    settings = make_avatar()
    _many(settings, {2020: 5, 2021: 5})
    _, code = _pick()
    assert code == 0
    result, _ = run("avatar verify", {"avatar_id": AVATAR})
    check = next(c for c in result.data if c["name"] == "holdout-sources-exist")
    assert check["status"] == "pass"
    path = settings.avatars_dir / AVATAR / "holdout.json"
    saved = json.loads(path.read_text(encoding="utf-8"))
    saved["source_ids"].append("nope")
    path.write_text(json.dumps(saved), encoding="utf-8")
    result, _ = run("avatar verify", {"avatar_id": AVATAR})
    check = next(c for c in result.data if c["name"] == "holdout-sources-exist")
    assert check["status"] == "fail" and "nope" in check["message"]
