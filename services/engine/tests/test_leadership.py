"""The time limit of a term, and the settings that have to fit to it."""

from time import monotonic

import pytest
from pydantic import ValidationError

from flowforge_engine.config import EngineSettings
from flowforge_engine.leadership import Term


def test_a_term_ends_by_itself() -> None:
    now = monotonic()
    term = Term(now, 100)
    assert term.check()
    term.extend(now - 99.9)  # Counted from the question, not from the answer.
    assert term.check()
    term.extend(now - 100)
    assert not term.check()
    assert term.over.is_set()


def test_a_term_that_is_over_does_not_begin_again() -> None:
    """An answer that comes late must not bring it back, because another one may be active."""
    term = Term(monotonic() - 10, 1)
    assert not term.check()
    term.extend(monotonic())
    assert not term.check()


def settings(**changes: object) -> EngineSettings:
    needed = {
        "postgres_host": "db",
        "postgres_user": "user",
        "postgres_password": "secret",
        "postgres_db": "db",
        "redis_host": "redis",
        "redis_password": "secret",
    }
    return EngineSettings.model_validate(needed | changes)


def test_whoever_waits_has_to_ask_more_often_than_it_is_cut_off() -> None:
    settings(engine_poll_seconds=1, engine_leader_seconds=2)
    with pytest.raises(ValidationError, match="at least twice"):
        settings(engine_poll_seconds=1.1, engine_leader_seconds=2)


@pytest.mark.parametrize("name", ["", "a\nb", "ä", "x" * 201])
def test_names_of_workers_are_safe_to_show(name: str) -> None:
    with pytest.raises(ValidationError):
        settings(engine_worker_name=name)
    assert settings().engine_worker_name


def test_unknown_roles_are_refused() -> None:
    assert settings().engine_role == "all"
    with pytest.raises(ValidationError):
        settings(engine_role="dispatcher")
