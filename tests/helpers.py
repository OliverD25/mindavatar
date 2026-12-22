from typing import Any

from mindavatar.core.describe import default_registry
from mindavatar.core.execute import execute
from mindavatar.core.result import CommandResult
from mindavatar.core.settings import Settings, load_settings

AVATAR = "ada-example"


def run(
    name: str, params: dict[str, Any] | None = None, *, dry_run: bool = False
) -> tuple[CommandResult, int]:
    registry = default_registry()
    return execute(registry, registry.get(name), params or {}, door="cli", dry_run=dry_run)


def make_avatar(avatar_id: str = AVATAR) -> Settings:
    _, code = run("library init")
    assert code == 0
    _, code = run(
        "avatar create",
        {
            "avatar_id": avatar_id,
            "name": "Ada Example",
            "summary": "A made-up engineer.",
            "public_figure_note": "Made-up person, used only to test.",
            "born": 1970,
        },
    )
    assert code == 0
    return load_settings()
