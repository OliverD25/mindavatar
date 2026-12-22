import json
from typing import Any

import pytest

from helpers import AVATAR, make_avatar, run
from index_helpers import FakeEmbedder, source, statement
from mindavatar.core.answer import NO_SOURCE_LINE, READING_HEADING, SAID_HEADING
from mindavatar.core.council import SUMMARY_HEADING
from mindavatar.core.index import embedder as embedder_module
from mindavatar.core.label import LABEL
from mindavatar.core.settings import Settings

BO = "bo-sample"
ADA_SAYS = "start with the smallest tool that could work"
BO_SAYS = "measure twice before you cut the plank"


@pytest.fixture(autouse=True)
def fake_model(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(embedder_module, "make_embedder", FakeEmbedder)


def add_avatar(settings: Settings, avatar_id: str, name: str, sid: str, text: str) -> None:
    if avatar_id != AVATAR:  # make_avatar() already made Ada Example
        _, code = run(
            "avatar create",
            {
                "avatar_id": avatar_id,
                "name": name,
                "summary": "A made-up person.",
                "public_figure_note": "Made-up person, used only to test.",
                "born": 1970,
            },
        )
        assert code == 0
    row = source(sid, f"Talk {sid}", "interview", "2020-05-01")
    (settings.avatars_dir / avatar_id / "sources.jsonl").write_text(
        row.model_dump_json() + "\n", encoding="utf-8"
    )
    folder = settings.library_dir / avatar_id
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "statements.jsonl").write_text(
        json.dumps(statement(f"st-{sid}", sid, "2020-05-01", text, 125.0)) + "\n",
        encoding="utf-8",
    )
    assert run("index build", {"avatar_id": avatar_id})[1] == 0


def setup() -> Settings:
    settings = make_avatar()
    add_avatar(settings, AVATAR, "Ada Example", "aaaaaaaaaaa", ADA_SAYS)
    add_avatar(settings, BO, "Bo Sample", "bbbbbbbbbbb", BO_SAYS)
    return settings


def council(avatars: str, question: str = ADA_SAYS, **params: Any) -> dict[str, Any]:
    result, code = run("council", {"question": question, "avatars": avatars, **params})
    assert code == 0, result
    data: dict[str, Any] = result.data
    return data


def test_both_parts_are_present_separate_and_labelled() -> None:
    setup()
    data = council(f"{AVATAR},{BO}", f"{ADA_SAYS}. {BO_SAYS}.")
    ada, bo = data["parts"]
    assert [ada["avatar_id"], bo["avatar_id"]] == [AVATAR, BO]
    assert ada["label"] == bo["label"] == data["label"] == LABEL
    assert [s["text"] for s in ada["said"]] == [ADA_SAYS]
    assert [s["text"] for s in bo["said"]] == [BO_SAYS]
    assert [s["source_id"] for s in ada["sources"]] == ["aaaaaaaaaaa"]
    assert [s["source_id"] for s in bo["sources"]] == ["bbbbbbbbbbb"]
    assert "bbbbbbbbbbb" not in ada["brief"] and "aaaaaaaaaaa" not in bo["brief"]
    assert ada["brief"].count(LABEL) >= 2 and bo["brief"].count(LABEL) >= 2


def test_brief_has_three_steps_in_order_and_the_rules() -> None:
    setup()
    brief = council(f"{AVATAR},{BO}")["brief"]
    one, two, three = (brief.index(f"Step {n}.") for n in (1, 2, 3))
    assert one < two < three < brief.index("=== Part of Ada Example")
    assert brief.index("=== Part of Ada Example") < brief.index("=== Part of Bo Sample")
    assert SUMMARY_HEADING in brief
    assert "agreement" in brief and "disagreement" in brief and "what each avatar would do" in brief
    assert "Model text is never a quote" in brief
    assert "never shown as another's" in brief
    assert SAID_HEADING in brief and READING_HEADING in brief and LABEL in brief


def test_avatar_with_no_source_match_is_marked() -> None:
    setup()
    data = council(f"{AVATAR},{BO}", ADA_SAYS)
    ada, bo = data["parts"]
    assert not ada["no_source"]
    assert bo["no_source"] and bo["no_source_line"] == NO_SOURCE_LINE and bo["said"] == []
    assert bo["sources"] == []
    assert "(NO SOURCE)" in data["brief"] and NO_SOURCE_LINE in data["brief"]


def test_unknown_avatar_is_a_clean_error() -> None:
    setup()
    result, code = run("council", {"question": "x", "avatars": f"{AVATAR},nobody-here"})
    assert code != 0 and not result.ok
    assert result.error is not None and "nobody-here" in result.error.message


def test_one_avatar_is_refused() -> None:
    setup()
    result, code = run("council", {"question": "x", "avatars": f"{AVATAR},{AVATAR}"})
    assert code != 0 and not result.ok
