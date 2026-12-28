"""Where the time of a run went. Moments are written as seconds since the run was created."""

from datetime import UTC, datetime, timedelta

from hypothesis import given
from hypothesis import strategies as st

from flowforge_core.timeline import AttemptTimes, Phase, spans_of, time_spent

CREATED = datetime(2026, 12, 28, 13, tzinfo=UTC)


def at(second: float | None) -> datetime | None:
    return None if second is None else CREATED + timedelta(seconds=second)


def tried(  # noqa: PLR0913 - the times of one attempt
    ready: float | None = None,
    started: float | None = None,
    finished: float | None = None,
    *,
    is_lost: bool = False,
    waits: bool = False,
    due: float | None = None,
) -> AttemptTimes:
    return AttemptTimes(at(ready), at(started), at(finished), is_lost, waits, at(due))


def phases(until: float, *attempts: AttemptTimes, started: float | None = 0) -> dict[Phase, float]:
    spent = time_spent(CREATED, at(started), CREATED + timedelta(seconds=until), attempts)
    assert sum(spent.phases.values(), timedelta()) == timedelta(seconds=until)
    return {phase: time.total_seconds() for phase, time in spent.phases.items() if time}


def test_a_run_that_was_not_started_waits_for_a_place() -> None:
    assert phases(7, started=None) == {Phase.PLACE: 7}


def test_the_phases_of_one_step() -> None:
    assert phases(10, tried(2, 5, 9), started=2) == {
        Phase.PLACE: 2,
        Phase.QUEUE: 3,
        Phase.EXECUTING: 4,
        Phase.OTHER: 1,
    }


def test_a_moment_counts_for_the_most_advanced_step_and_the_work_adds_up() -> None:
    both = (tried(0, 1, 6), tried(0, 4, 8))
    assert phases(8, *both) == {Phase.QUEUE: 1, Phase.EXECUTING: 7}
    work = time_spent(CREATED, CREATED, CREATED + timedelta(seconds=8), both).work
    assert work[Phase.EXECUTING] == timedelta(seconds=9)
    assert work[Phase.QUEUE] == timedelta(seconds=5)


def test_a_lost_attempt_counts_only_while_nothing_else_is_executed() -> None:
    assert phases(30, tried(0, 0, 30, is_lost=True), tried(0, 0, 10)) == {
        Phase.EXECUTING: 10,
        Phase.LOST: 20,
    }


def test_the_wait_for_a_retry_ends_when_it_is_due() -> None:
    first, second = tried(None, 0, 1, waits=True, due=6), tried(6, 7, 8)
    assert phases(8, first, second) == {
        Phase.EXECUTING: 2,
        Phase.RETRY: 5,
        Phase.QUEUE: 1,
    }


def test_what_has_not_ended_goes_on_until_now() -> None:
    assert phases(9, tried(0, 3)) == {Phase.QUEUE: 3, Phase.EXECUTING: 6}
    assert phases(9, tried(4)) == {Phase.OTHER: 4, Phase.QUEUE: 5}
    assert phases(9, tried(None, 0, 1, waits=True)) == {Phase.EXECUTING: 1, Phase.RETRY: 8}


def test_an_unknown_wait_is_not_zero() -> None:
    assert Phase.QUEUE not in [phase for phase, *_ in spans_of(tried(None, 3, 4), CREATED)]
    assert phases(4, tried(None, 3, 4)) == {Phase.OTHER: 3, Phase.EXECUTING: 1}


def test_the_main_phase() -> None:
    spent = time_spent(CREATED, CREATED, CREATED + timedelta(seconds=9), [tried(0, 7, 9)])
    assert spent.main_phase is Phase.QUEUE
    assert time_spent(CREATED, CREATED, CREATED, []).main_phase is None


seconds = st.none() | st.integers(-5, 40)
anything = st.builds(
    AttemptTimes,
    seconds.map(at),
    seconds.map(at),
    seconds.map(at),
    st.booleans(),
    st.booleans(),
    seconds.map(at),
)


@given(st.lists(anything, max_size=8), seconds, st.integers(-5, 40))
def test_every_moment_counts_once_whatever_was_saved(
    attempts: list[AttemptTimes], started: int | None, until: int
) -> None:
    """Also with times that contradict each other, as after somebody set a clock back."""
    end = CREATED + timedelta(seconds=until)
    spent = time_spent(CREATED, at(started), end, attempts)
    assert sum(spent.phases.values(), timedelta()) == max(end - CREATED, timedelta())
    assert all(time >= timedelta() for time in (*spent.phases.values(), *spent.work.values()))
    # Against looking at each second.
    began = min(max(started if started is not None else until, 0), max(until, 0))
    expected = dict.fromkeys(Phase, 0)
    for second in range(max(until, 0)):
        moment = CREATED + timedelta(seconds=second)
        now = {p for a in attempts for p, b, e in spans_of(a, end) if b <= moment < e}
        phase = next((p for p in Phase if p in now), Phase.OTHER) if second >= began else None
        expected[phase or Phase.PLACE] += 1
    assert {p: t.total_seconds() for p, t in spent.phases.items()} == expected
