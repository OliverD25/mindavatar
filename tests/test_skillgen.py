from pathlib import Path

from helpers import AVATAR, make_avatar, run
from mindavatar.core.answer import NO_SOURCE_LINE, READING_HEADING, SAID_HEADING
from mindavatar.core.label import LABEL


def skill_file() -> Path:
    from mindavatar.core.settings import load_settings

    return load_settings().avatars_dir.parent / ".claude" / "skills" / AVATAR / "SKILL.md"


def test_writes_skill_with_the_rules() -> None:
    make_avatar()
    result, code = run("avatar skill", {"avatar_id": AVATAR})
    assert code == 0
    text = skill_file().read_text(encoding="utf-8")
    assert text.startswith(f"---\nname: {AVATAR}\n")
    for needle in (
        "ask Ada Example",
        "what would Ada Example say",
        "review my plan as Ada Example",
        LABEL,
        SAID_HEADING,
        READING_HEADING,
        NO_SOURCE_LINE,
        "`ask` tool",
        "`apply` tool",
        "uv run mindavatar ask --avatar-id ada-example",
        "A made-up engineer.",
    ):
        assert needle in text
    assert result.data["changed"] is True


def test_rerun_changes_nothing_and_dry_run_writes_nothing() -> None:
    make_avatar()
    _, code = run("avatar skill", {"avatar_id": AVATAR}, dry_run=True)
    assert code == 0
    assert not skill_file().exists()
    run("avatar skill", {"avatar_id": AVATAR})
    path = skill_file()
    before = path.stat().st_mtime_ns
    result, code = run("avatar skill", {"avatar_id": AVATAR})
    assert code == 0
    assert result.data["changed"] is False
    assert result.changes == []
    assert path.stat().st_mtime_ns == before


def test_changed_summary_rewrites_the_file() -> None:
    settings = make_avatar()
    run("avatar skill", {"avatar_id": AVATAR})
    yaml_path = settings.avatars_dir / AVATAR / "avatar.yaml"
    yaml_path.write_text(
        yaml_path.read_text(encoding="utf-8").replace("A made-up engineer.", "A made-up poet."),
        encoding="utf-8",
    )
    result, _ = run("avatar skill", {"avatar_id": AVATAR})
    assert result.data["changed"] is True
    assert "A made-up poet." in skill_file().read_text(encoding="utf-8")


def test_unknown_avatar_is_refused() -> None:
    make_avatar()
    _, code = run("avatar skill", {"avatar_id": "nobody"})
    assert code != 0
