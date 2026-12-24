"""The time limit of a term, and the settings that have to fit to it."""

import asyncio
from time import monotonic

import pytest
from pydantic import ValidationError

from flowforge_engine import leadership
from flowforge_engine.config import EngineSettings
from flowforge_engine.leadership import Leadership, Term
from flowforge_engine.main import _run_while_active
from flowforge_engine.storage import Loop, Storage
from flowforge_shared.database import OwnConnection, create_engine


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


class SlowConnection:
    """Needs 0.4 seconds for each answer, by a clock that only the answers move."""

    def __init__(self) -> None:
        self.clock = 0.0
        self.extended = asyncio.Event()

    async def ask(self, *_: object, **__: object) -> bool:
        if self.clock:  # The first answer begins the term.
            self.extended.set()
        self.clock += 0.4
        return True

    def when_closed(self, _: object) -> None:
        pass

    async def close(self, _: float) -> None:
        pass


async def test_a_term_counts_from_the_question_and_not_from_the_answer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """So does PostgreSQL. Counted from the answer, another one might already be active."""
    connection = SlowConnection()
    terms = []

    async def connect(*_: object, **__: object) -> SlowConnection:
        return connection

    async def lead(term: Term) -> None:
        terms.append(term)
        await term.over.wait()

    monkeypatch.setattr(OwnConnection, "open", connect)
    monkeypatch.setattr(leadership, "monotonic", lambda: connection.clock)
    chosen = settings(engine_poll_seconds=0.1, engine_leader_seconds=0.6)
    leading = asyncio.create_task(Leadership(chosen, asyncio.Event(), lead).work())
    async with asyncio.timeout(5):
        await connection.extended.wait()  # It was asked for at 0.4, and answered at 0.8.
        connection.clock = 0.4 + 0.59
        assert terms[0].check()
        connection.clock = 0.4 + 0.61
        assert not terms[0].check()
        assert await leading


async def test_nothing_begins_after_the_end_of_a_term() -> None:
    """A process that was frozen sees it on its clock, before PostgreSQL can tell it."""
    begun = 0

    async def work() -> bool:
        nonlocal begun
        begun += 1
        await asyncio.sleep(0)
        return True

    term = Term(monotonic() - 10, 5)
    loop = Loop("dispatcher", Storage(create_engine(settings()), settings()), term.over)
    async with asyncio.timeout(1):
        await _run_while_active(term, {loop: work}, 1)
    assert begun == 0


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
