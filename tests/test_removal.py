from helpers import AVATAR, make_avatar, run
from mindavatar.core.removal import REMOVED_FILE, removed_ids
from mindavatar.core.result import CommandResult

ISSUE = "https://github.com/example/example/issues/1"
OTHER = "bo-sample"


def remove(
    params: dict[str, str] | None = None, *, dry_run: bool = False
) -> tuple[CommandResult, int]:
    return run(
        "avatar remove",
        {"avatar_id": AVATAR, "reason": "asked by | the\nperson", **(params or {})},
        dry_run=dry_run,
    )


def test_remove_deletes_the_shared_part_and_logs_it() -> None:
    settings = make_avatar()
    result, code = remove({"issue_url": ISSUE})
    assert code == 0, result.error
    assert result.verify is not None and result.verify.passed
    assert result.audit_id is not None
    assert not (settings.avatars_dir / AVATAR).exists()
    assert (settings.library_dir / AVATAR / "sources").is_dir()
    log = (settings.avatars_dir / REMOVED_FILE).read_text(encoding="utf-8")
    assert f"| {AVATAR} | Ada Example | asked by / the person | {ISSUE} |" in log
    assert removed_ids(settings.avatars_dir) == {AVATAR}


def test_second_removal_keeps_the_first_line() -> None:
    settings = make_avatar()
    remove()
    _, code = run(
        "avatar create",
        {"avatar_id": OTHER, "name": "Bo Sample", "summary": "s", "public_figure_note": "n"},
    )
    assert code == 0
    _, code = remove({"avatar_id": OTHER})
    assert code == 0
    assert removed_ids(settings.avatars_dir) == {AVATAR, OTHER}


def test_dry_run_changes_nothing() -> None:
    settings = make_avatar()
    result, code = remove(dry_run=True)
    assert code == 0 and result.dry_run and result.audit_id is None
    assert "avatar.yaml" in result.data["files"]
    assert (settings.avatars_dir / AVATAR / "avatar.yaml").is_file()
    assert not (settings.avatars_dir / REMOVED_FILE).exists()


def test_unknown_or_unsafe_id_and_blank_reason_are_refused() -> None:
    settings = make_avatar()
    for params in ({"avatar_id": OTHER}, {"avatar_id": ".."}, {"reason": "  "}):
        _, code = remove(params)
        assert code == 2
    assert (settings.avatars_dir / AVATAR).is_dir()
    assert not (settings.avatars_dir / REMOVED_FILE).exists()


def test_skill_folder_is_warned_about() -> None:
    settings = make_avatar()
    skill = settings.avatars_dir.parent / ".claude" / "skills" / AVATAR / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("made up", encoding="utf-8")
    result, _ = remove()
    assert any(str(skill.parent) in w for w in result.warnings)


def test_create_refuses_a_removed_id() -> None:
    make_avatar()
    remove()
    result, code = run(
        "avatar create",
        {"avatar_id": AVATAR, "name": "Ada Example", "summary": "s", "public_figure_note": "n"},
        dry_run=True,
    )
    assert code == 2 and result.error is not None
    assert "removed on request" in result.error.message
    assert "docs/removal.md" in (result.error.hint or "")
