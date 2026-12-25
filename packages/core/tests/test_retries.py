"""The policy of a node, and the decision after each failure. No clock, and no random numbers."""

import itertools
from math import inf, nan
from typing import Any

import pytest
from core_helpers import TYPES, workflow, workflow_2
from hypothesis import given
from hypothesis import strategies as st
from pydantic import ValidationError

from flowforge_core.failures import FailureCode
from flowforge_core.json_values import parse_strictly
from flowforge_core.planning import Execution as State
from flowforge_core.planning import (
    ExecutionPlan,
    Step,
    decide_failure,
    decide_loss,
    plan_execution,
)
from flowforge_core.retries import (
    FinalReason,
    Retry,
    RetryPolicy,
    longest_delay,
    most_starts,
    next_retry,
    why_not_retryable,
)
from flowforge_core.states import RunState, StepState

SERVICE_FAILED = FailureCode.SERVICE_FAILED
EXAMPLE = {
    "max_retries": 5,
    "initial_delay_seconds": 30,
    "max_delay_seconds": 600,
    "give_up_after_seconds": 7200,
}


def policy(**fields: Any) -> RetryPolicy:
    return parse_strictly(RetryPolicy, {"max_retries": 3, **fields})


def test_the_defaults() -> None:
    assert policy().model_dump() == {
        "max_retries": 3,
        "initial_delay_seconds": 5,
        "max_delay_seconds": 300,
        "multiplier": 2,
        "jitter": "full",
        "give_up_after_seconds": 3600,
        "on": ("dependency_unavailable", "rate_limited", "service_failed", "timeout"),
    }


@pytest.mark.parametrize(
    "fields",
    [
        {"max_retries": 1},
        {"max_retries": 10},
        {"initial_delay_seconds": 1, "max_delay_seconds": 1, "give_up_after_seconds": 1},
        {
            "initial_delay_seconds": 86_400,
            "max_delay_seconds": 86_400,
            "give_up_after_seconds": 604_800,
        },
        {"multiplier": 1},
        {"multiplier": 10},
        {"jitter": "none"},
        {"on": ["node_failed"]},
        {"on": ["a_code_of_a_later_release"]},  # Validation refuses it, and not the format.
    ],
)
def test_the_limits_themselves_are_allowed(fields: dict[str, Any]) -> None:
    assert policy(**fields).model_dump(mode="json").items() >= fields.items()


@pytest.mark.parametrize(
    ("fields", "field"),
    [
        ({"max_retries": 0}, "max_retries"),
        ({"max_retries": -1}, "max_retries"),
        ({"max_retries": 11}, "max_retries"),
        ({"max_retries": None}, "max_retries"),
        ({"max_retries": "3"}, "max_retries"),
        ({"max_retries": 2.5}, "max_retries"),
        ({"max_retries": True}, "max_retries"),
        ({"initial_delay_seconds": 0}, "initial_delay_seconds"),
        ({"initial_delay_seconds": -5}, "initial_delay_seconds"),
        ({"initial_delay_seconds": 86_401}, "initial_delay_seconds"),
        ({"max_delay_seconds": 0}, "max_delay_seconds"),
        ({"max_delay_seconds": 86_401}, "max_delay_seconds"),
        ({"initial_delay_seconds": 60, "max_delay_seconds": 30}, "max_delay_seconds"),
        ({"initial_delay_seconds": 600}, "max_delay_seconds"),  # The default is shorter.
        ({"initial_delay_seconds": 60, "give_up_after_seconds": 30}, "give_up_after_seconds"),
        # Here the default is shorter.
        ({"initial_delay_seconds": 7200, "max_delay_seconds": 7200}, "give_up_after_seconds"),
        ({"give_up_after_seconds": 604_801}, "give_up_after_seconds"),
        ({"give_up_after_seconds": inf}, "give_up_after_seconds"),
        ({"multiplier": 0}, "multiplier"),
        ({"multiplier": 11}, "multiplier"),
        ({"multiplier": 1.5}, "multiplier"),
        ({"jitter": "some"}, "jitter"),
        ({"jitter": None}, "jitter"),
        ({"on": []}, "on"),
        ({"on": ["timeout", "timeout"]}, "on"),
        ({"on": "timeout"}, "on"),
        ({"on": ["Timeout"]}, "on"),
        ({"on": [f"code_{number}" for number in range(21)]}, "on"),
        ({"attempts": 4}, "attempts"),
        ({"repeatable": True}, "repeatable"),  # Only the contract of the node says that.
    ],
)
def test_what_a_policy_can_not_say(fields: dict[str, Any], field: str) -> None:
    with pytest.raises(ValidationError) as caught:
        policy(**fields)
    assert {error["loc"][0] for error in caught.value.errors()} == {field}
    assert "input_value" not in str(caught.value)  # The text may get into a log.


def test_a_policy_needs_the_number_of_retries_and_can_not_be_changed() -> None:
    with pytest.raises(ValidationError, match="max_retries"):
        parse_strictly(RetryPolicy, {})
    with pytest.raises(ValidationError, match="frozen"):
        setattr(policy(), "max_retries", 10)  # noqa: B010 - mypy knows that it is impossible


# How long it takes


@pytest.mark.parametrize(
    ("fields", "longest"),
    [
        ({}, [5, 10, 20]),
        ({"max_retries": 8}, [5, 10, 20, 40, 80, 160, 300, 300]),
        ({"initial_delay_seconds": 30, "multiplier": 1}, [30, 30, 30]),
        ({"initial_delay_seconds": 2, "multiplier": 10}, [2, 20, 200]),
    ],
)
def test_the_longest_delay_grows_up_to_its_maximum(
    fields: dict[str, Any], longest: list[int]
) -> None:
    chosen = policy(**fields)
    assert [longest_delay(chosen, used) for used in range(chosen.max_retries)] == longest
    for used, most in enumerate(longest):
        ends = [next_retry(chosen, retries=used, elapsed=0, chance=chance) for chance in (0, 1)]
        assert ends == [Retry(0), Retry(most)]


def test_without_jitter_the_delay_is_always_the_longest() -> None:
    chosen = policy(jitter="none")
    for chance in (0, 0.3, 1):
        assert next_retry(chosen, retries=1, elapsed=0, chance=chance) == Retry(10)


@pytest.mark.parametrize("retries", [-1, 3, 10**9])
def test_there_is_no_delay_for_a_retry_that_does_not_exist(retries: int) -> None:
    with pytest.raises(ValueError, match="no such retry"):
        longest_delay(policy(), retries)


@pytest.mark.parametrize(
    ("elapsed", "expected"),
    [
        (0, Retry(20)),
        (80, Retry(20)),
        (81, Retry(19)),  # Shortened, so that there is one last attempt.
        (99.5, Retry(0.5)),
        (100, FinalReason.TIME_EXHAUSTED),
        (10**300, FinalReason.TIME_EXHAUSTED),
        (-50, Retry(20)),  # The clock was set back. That gives no additional time.
    ],
)
def test_the_time_for_all_attempts(elapsed: float, expected: Retry | FinalReason) -> None:
    chosen = policy(initial_delay_seconds=20, give_up_after_seconds=100)
    assert next_retry(chosen, retries=0, elapsed=elapsed, chance=1) == expected


@pytest.mark.parametrize(
    ("not_before", "chance", "expected"),
    [
        (30, 0, Retry(30)),
        (30, 0.5, Retry(40)),
        (90, 1, Retry(100)),  # Shortened to what is left, but never before the wanted time.
        (100, 1, Retry(100)),
        (100.5, 0, FinalReason.TIME_EXHAUSTED),
    ],
)
def test_a_service_says_when_it_wants_the_next_request(
    not_before: float, chance: float, expected: Retry | FinalReason
) -> None:
    chosen = policy(initial_delay_seconds=20, give_up_after_seconds=100)
    result = next_retry(chosen, retries=0, elapsed=0, chance=chance, not_before=not_before)
    assert result == expected


# The worked examples of docs/architecture/retry-policy.md: retries so far, seconds since the first
# start, seconds that the service wants, and the answers for the random numbers 0 and 1.
@pytest.mark.parametrize(
    ("fields", "retries", "elapsed", "not_before", "shortest", "longest"),
    [
        ({}, 0, 2, 0, 0, 5),
        ({}, 2, 40, 0, 0, 20),
        (EXAMPLE, 4, 1000, 0, 0, 480),
        (EXAMPLE, 4, 7000, 0, 0, 200),
        (EXAMPLE, 4, 7200, 0, FinalReason.TIME_EXHAUSTED, FinalReason.TIME_EXHAUSTED),
        (EXAMPLE, 5, 10, 0, FinalReason.RETRIES_EXHAUSTED, FinalReason.RETRIES_EXHAUSTED),
        (EXAMPLE, 1, 100, 120, 120, 180),
        (EXAMPLE, 1, 7100, 90, 90, 100),
        (EXAMPLE, 1, 7100, 120, FinalReason.TIME_EXHAUSTED, FinalReason.TIME_EXHAUSTED),
    ],
)
def test_the_worked_examples(  # noqa: PLR0913, PLR0917 - one argument for each column
    fields: dict[str, Any],
    retries: int,
    elapsed: float,
    not_before: float,
    shortest: float | FinalReason,
    longest: float | FinalReason,
) -> None:
    for chance, expected in ((0, shortest), (1, longest)):
        answer = next_retry(
            policy(**fields),
            retries=retries,
            elapsed=elapsed,
            chance=chance,
            not_before=not_before,
        )
        assert answer == (expected if isinstance(expected, FinalReason) else Retry(expected))


@pytest.mark.parametrize(
    "numbers",
    [
        {"chance": -0.1},
        {"chance": 1.1},
        {"chance": nan},
        {"elapsed": nan},
        {"elapsed": inf},
        {"not_before": -1},
        {"not_before": nan},
        {"not_before": inf},
    ],
)
def test_impossible_numbers_are_refused(numbers: dict[str, float]) -> None:
    with pytest.raises(ValueError, match=r"has to be a number|have to be finite"):
        next_retry(policy(), retries=0, **{"elapsed": 0, "chance": 0.5, **numbers})


@st.composite
def policies(draw: st.DrawFn) -> RetryPolicy:
    first = draw(st.integers(1, 86_400))
    return policy(
        max_retries=draw(st.integers(1, 10)),
        initial_delay_seconds=first,
        max_delay_seconds=draw(st.integers(first, 86_400)),
        multiplier=draw(st.integers(1, 10)),
        jitter=draw(st.sampled_from(["full", "none"])),
        give_up_after_seconds=draw(st.integers(first, 604_800)),
    )


@given(
    chosen=policies(),
    retries=st.integers(0, 12),
    elapsed=st.floats(-1e9, 1e9),
    chance=st.floats(0, 1),
    not_before=st.floats(0, 1e9),
)
def test_a_delay_always_has_a_limit(
    chosen: RetryPolicy, retries: int, elapsed: float, chance: float, not_before: float
) -> None:
    result = next_retry(
        chosen, retries=retries, elapsed=elapsed, chance=chance, not_before=not_before
    )
    again = next_retry(
        chosen, retries=retries, elapsed=elapsed, chance=chance, not_before=not_before
    )
    assert result == again
    if retries >= chosen.max_retries:
        assert result is FinalReason.RETRIES_EXHAUSTED
    elif elapsed >= chosen.give_up_after_seconds:
        assert result is FinalReason.TIME_EXHAUSTED
    elif isinstance(result, Retry):
        left = chosen.give_up_after_seconds - max(elapsed, 0)
        assert not_before <= result.delay_seconds <= left
        assert result.delay_seconds <= not_before + chosen.max_delay_seconds
    else:
        assert result is FinalReason.TIME_EXHAUSTED


# The order of the questions


def planned(kind: str = "load", **options: Any) -> ExecutionPlan:
    return plan_execution(workflow_2(f"a:{kind} b:start", "b>a", **options), TYPES)


def failing(
    plan: ExecutionPlan, code: FailureCode, *, retries: int = 0, elapsed: float = 0, b: str = "+"
) -> Retry | FinalReason:
    states = {"+": Step(StepState.SUCCEEDED, 1), "!": Step(StepState.FAILED, 1)}
    running = Step(StepState.RUNNING, retries + 1, retries=retries)
    state = State(RunState.RUNNING, {"a": running, "b": states[b]})
    return decide_failure(plan, state, "a", code, elapsed=elapsed, chance=1)


RETRY = {"max_retries": 1, "on": ["service_failed", "rate_limited"]}


def test_each_question_comes_before_the_next_one() -> None:
    """Everything is wrong at first. Then one reason after another disappears."""
    other = FailureCode.TIMEOUT
    late: dict[str, Any] = {"retries": 1, "elapsed": 3600, "b": "!"}
    with_effects, repeatable = planned("pay", retry=RETRY), planned(retry=RETRY)
    decisions = [
        failing(with_effects, FailureCode.INVALID_OUTPUT, **late),
        failing(repeatable, FailureCode.RECOVERY_LIMIT_EXCEEDED, **late),
        failing(repeatable, FailureCode.INVALID_OUTPUT, **late),
        failing(repeatable, other, **late),
        failing(repeatable, SERVICE_FAILED, **late),
        failing(repeatable, SERVICE_FAILED, retries=1, elapsed=3600),
        failing(repeatable, SERVICE_FAILED, elapsed=3600),
        failing(repeatable, SERVICE_FAILED),
    ]
    assert decisions == [
        FinalReason.OUTCOME_UNKNOWN,
        FinalReason.LOSSES_EXHAUSTED,
        FinalReason.PERMANENT,
        FinalReason.NOT_IN_POLICY,
        FinalReason.RUN_ALREADY_FAILED,
        FinalReason.RETRIES_EXHAUSTED,
        FinalReason.TIME_EXHAUSTED,
        Retry(5),
    ]


def test_without_a_policy_nothing_is_retried() -> None:
    old = plan_execution(workflow("a:load b:start", "b>a"), TYPES)
    for plan in (old, planned(), planned(retry=None)):
        assert failing(plan, SERVICE_FAILED) is FinalReason.NOT_IN_POLICY
        assert failing(plan, FailureCode.INVALID_OUTPUT) is FinalReason.PERMANENT


def test_a_step_with_effects_is_only_repeated_if_nothing_can_have_happened() -> None:
    plan = planned("pay", retry=RETRY)
    assert failing(plan, FailureCode.RATE_LIMITED) == Retry(5)
    assert failing(plan, SERVICE_FAILED) is FinalReason.OUTCOME_UNKNOWN
    # The same for a loss, however many are allowed.
    steps = {"a": Step(StepState.RUNNING, 1), "b": Step(StepState.SUCCEEDED, 1)}
    running = State(RunState.RUNNING, steps)
    assert decide_loss(plan, running, "a", max_losses=100) is FinalReason.OUTCOME_UNKNOWN


def test_only_an_uncertain_outcome_needs_an_investigation() -> None:
    assert [r for r in FinalReason if r.needs_investigation] == [FinalReason.OUTCOME_UNKNOWN]


def test_a_lost_attempt_is_not_a_reported_failure() -> None:
    with pytest.raises(ValueError, match="nobody reports"):
        why_not_retryable(policy(), FailureCode.LEASE_LOST, repeatable=True)


# How often a step can start


def play(outcomes: str, retry: dict[str, Any] | None, max_losses: int = 3) -> tuple[int, str]:
    """Start a step again and again. F is a reported failure, L a lost attempt."""
    plan = planned(retry=retry)
    step = Step(StepState.RUNNING, 1)
    for outcome in itertools.islice(itertools.cycle(outcomes), 100):
        state = State(RunState.RUNNING, {"a": step, "b": Step(StepState.SUCCEEDED, 1)})
        reason: Retry | FinalReason | None
        if outcome == "F":
            reason = decide_failure(plan, state, "a", SERVICE_FAILED, elapsed=0, chance=0)
            step = Step(StepState.RUNNING, step.attempt + 1, retries=step.retries + 1)
        else:
            reason = decide_loss(plan, state, "a", max_losses=max_losses)
            step = Step(StepState.RUNNING, step.attempt + 1, retries=step.retries)
        if isinstance(reason, FinalReason):
            return state.steps["a"].attempt, str(reason)
    raise AssertionError("it never ends")


@pytest.mark.parametrize(
    ("outcomes", "retries", "starts", "reason"),
    [
        ("F", 0, 1, "not_in_policy"),
        ("F", 1, 2, "retries_exhausted"),
        ("F", 3, 4, "retries_exhausted"),
        ("F", 10, 11, "retries_exhausted"),
        ("L", 0, 3, "losses_exhausted"),
        ("L", 3, 3, "losses_exhausted"),
        ("FL", 3, 6, "losses_exhausted"),
        ("LF", 3, 5, "losses_exhausted"),
        ("FFL", 3, 5, "retries_exhausted"),
        ("FL", 10, 6, "losses_exhausted"),
        ("LLFFFFFFFFFF", 10, 13, "losses_exhausted"),
        ("FFFFFFFFFFLL", 10, 13, "retries_exhausted"),
    ],
)
def test_failures_and_losses_in_turn_come_to_an_end(
    outcomes: str, retries: int, starts: int, reason: str
) -> None:
    retry = {"max_retries": retries} if retries else None
    assert play(outcomes, retry) == (starts, reason)
    assert starts <= most_starts(policy(**retry) if retry else None, 3)


@given(st.text("FL", min_size=1, max_size=30), st.integers(0, 10), st.integers(1, 5))
def test_no_order_of_failures_and_losses_goes_beyond_the_limit(
    outcomes: str, retries: int, max_losses: int
) -> None:
    retry = {"max_retries": retries} if retries else None
    starts, _ = play(outcomes, retry, max_losses)
    assert starts <= retries + max_losses
    assert most_starts(policy(**retry) if retry else None, max_losses) == retries + max_losses


def test_the_limit_follows_the_settings_and_can_be_reached() -> None:
    assert most_starts(policy(max_retries=10), 3) == 13
    assert most_starts(policy(max_retries=10), 5) == 15
    assert most_starts(None, 3) == 3
    assert play("LLLLFFFFFFFFFFF", {"max_retries": 10}, 5)[0] == 15


def test_identical_questions_have_identical_answers() -> None:
    plan = planned(retry={"max_retries": 3})
    assert len({failing(plan, SERVICE_FAILED, elapsed=17.5) for _ in range(5)}) == 1
