from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def private_folders(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """No test may reach the real library or avatars folder, or the audit log in it."""
    monkeypatch.setenv("MINDAVATAR_LIBRARY", str(tmp_path / "default-library"))
    monkeypatch.setenv("MINDAVATAR_AVATARS", str(tmp_path / "default-avatars"))
    monkeypatch.delenv("MINDAVATAR_ACTOR", raising=False)
