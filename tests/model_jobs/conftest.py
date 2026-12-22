from collections.abc import Iterator

import pytest

from mindavatar.core.model import kinds
from mindavatar.core.model.kinds import KindRegistry
from mindavatar.core.settings import Settings, load_settings
from model_jobs.fakes import ECHO


@pytest.fixture
def fresh_kinds(monkeypatch: pytest.MonkeyPatch) -> Iterator[KindRegistry]:
    registry = KindRegistry()
    registry.register(ECHO)
    monkeypatch.setattr(kinds, "KINDS", registry)
    yield registry


@pytest.fixture
def settings() -> Settings:
    loaded = load_settings()
    loaded.library_dir.mkdir(parents=True)
    return loaded
