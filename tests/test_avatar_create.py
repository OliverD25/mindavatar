from pathlib import Path

from helpers import AVATAR, make_avatar, run
from mindavatar.core.label import LABEL
from mindavatar.core.mindfile import load_shared
from mindavatar.core.settings import load_settings
from mindavatar.core.verify import verify_avatar

NEW = {
    "avatar_id": AVATAR,
    "name": "Ada Example",
    "summary": "A made-up engineer.",
    "public_figure_note": "Made-up person, used only to test.",
}


def test_created_avatar_passes_verify() -> None:
    settings = make_avatar()
    assert verify_avatar(AVATAR, settings).passed
    shared = load_shared(settings.avatars_dir / AVATAR)
    assert shared.manifest.label == LABEL
    assert shared.manifest.born == 1970 and shared.manifest.rights == "recipe"
    assert shared.sources == [] and shared.quotes == []
    assert "Not built yet." in shared.map.beliefs
    assert (settings.library_dir / AVATAR / "sources").is_dir()
    raw = (settings.avatars_dir / AVATAR / "avatar.yaml").read_bytes()
    assert b"\r" not in raw


def test_create_returns_verify_and_audit_id() -> None:
    run("library init")
    result, code = run("avatar create", NEW)
    assert code == 0
    assert result.verify is not None and result.verify.passed
    assert result.audit_id is not None
    assert len(result.changes) == 2


def test_second_create_and_bad_id_are_refused() -> None:
    make_avatar()
    result, code = run("avatar create", NEW)
    assert code == 2 and result.error is not None and "already exists" in result.error.message
    _, code = run("avatar create", {**NEW, "avatar_id": "Bad Id"})
    assert code == 2


def test_create_refused_when_a_part_exists_or_no_library(tmp_path: Path) -> None:
    result, code = run("avatar create", NEW)
    assert code == 2 and result.error is not None and "library init" in (result.error.hint or "")
    run("library init")
    (load_settings().library_dir / AVATAR).mkdir()
    _, code = run("avatar create", NEW)
    assert code == 2
    assert not (load_settings().avatars_dir / AVATAR).exists()


def test_dry_run_writes_nothing() -> None:
    run("library init")
    result, code = run("avatar create", NEW, dry_run=True)
    assert code == 0 and result.dry_run and len(result.changes) == 2
    settings = load_settings()
    assert not (settings.avatars_dir / AVATAR).exists()
    assert not (settings.library_dir / AVATAR).exists()
