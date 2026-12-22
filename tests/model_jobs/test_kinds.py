import pytest

from mindavatar.core.model.kinds import JobKind, KindError, KindRegistry, get_kind, register_kind
from model_jobs.fakes import ECHO, EchoIn, EchoOut


def test_duplicate_name_is_refused() -> None:
    registry = KindRegistry()
    registry.register(ECHO)
    with pytest.raises(KindError, match="already registered"):
        registry.register(ECHO)


def test_bad_name_is_refused() -> None:
    kind = JobKind("Bad Name", "x", EchoIn, EchoOut, "cheap")
    with pytest.raises(KindError, match="lower case"):
        KindRegistry().register(kind)


def test_unknown_kind_is_a_clear_error(fresh_kinds: KindRegistry) -> None:
    with pytest.raises(KindError, match="unknown job kind 'nope'.*echo-test"):
        get_kind("nope")


def test_module_functions_use_the_current_registry(fresh_kinds: KindRegistry) -> None:
    assert get_kind("echo-test") is ECHO
    with pytest.raises(KindError):
        register_kind(ECHO)
