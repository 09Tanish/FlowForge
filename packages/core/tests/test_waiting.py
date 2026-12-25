"""Steps that wait for another attempt, and what the clock changes in a run."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import pytest
from core_helpers import SERVICES, workflow, workflow_2

from flowforge_core.definition import MAX_DEADLINE_SECONDS
from flowforge_core.planning import (
    AttemptCounts,
    CancelRun,
    Decision,
    Event,
    Execution,
    Ignored,
    RunExpired,
    StartRun,
    Step,
    StepEvent,
    StepFailed,
    StepLost,
    StepRetryDue,
    StepRetryScheduled,
    StepStarted,
    StepSucceeded,
    apply_event,
    cancel,
    count_attempts,
    deadline_of,
    expire,
    initial_execution,
    is_over,
    is_parked,
    plan_execution,
    recover,
    summarize,
    wake,
)
from flowforge_core.states import ExecutionError, RunState, StepState

MAIN = frozenset({"main"})
RETRY = {"max_retries": 2}
NOON = datetime(2026, 1, 1, 12, tzinfo=UTC)
SECOND = timedelta(seconds=1)
MOMENT = timedelta(microseconds=1)


class Run:
    """Plays events one after another. Every node may be tried again twice."""

    def __init__(self, nodes: str, *edges: str, **options: Any) -> None:
        self.plan = plan_execution(
            workflow_2(nodes, *edges, **{"retry": RETRY} | options), SERVICES
        )
        self.execution = initial_execution(self.plan)
        self.send(StartRun())

    def send(self, event: Event) -> Decision:
        return self.keep(apply_event(self.plan, self.execution, event))

    def keep(self, decision: Decision) -> Decision:
        self.execution = decision.execution
        return decision

    def play(self, *steps: str) -> None:
        """Such as "a*" to start step a. The other signs are those of the property states."""
        kinds: dict[str, type[StepRetryScheduled | StepFailed | StepRetryDue | StepLost]] = {
            "w": StepRetryScheduled, "!": StepFailed, "R": StepRetryDue, "?": StepLost,
        }  # fmt: skip
        for step in steps:
            node, sign = step[0], step[1]
            attempt = self.execution.steps[node].attempt
            if sign == "*":
                self.send(StepStarted(node, attempt + 1))
            elif sign == "+":
                self.send(StepSucceeded(node, attempt, MAIN))
            else:
                self.send(kinds[sign](node, attempt))

    @property
    def states(self) -> str:
        """One letter for each step by ID."""
        letters = {
            "pending": "p", "ready": "R", "running": "*", "waiting": "w", "succeeded": "+",
            "failed": "!", "reused": "=", "skipped": "-", "cancelled": "x",
        }  # fmt: skip
        return "".join(letters[step.state] for _, step in sorted(self.execution.steps.items()))


# What each event does in each state. A second copy of the table in
# docs/architecture/retry-state-machine.md. The columns are states of step a after its first
# attempt, except "new", which is ready and never had one. The events belong to that attempt.
STATES = {
    "new": (),
    "ready": ("a*", "a?"),
    "running": ("a*",),
    "waiting": ("a*", "aw"),
    "succeeded": ("a*", "a+"),
    "failed": ("a*", "a!"),
}
TABLE = """
event      new      ready      running    waiting    succeeded  failed     cancelled
next       running  running    illegal    illegal    illegal    illegal    illegal
start      unknown  late       duplicate  late       late       late       late
success    unknown  late       succeeded  conflict   duplicate  conflict   late
failure    unknown  late       failed     conflict   conflict   duplicate  late
retry      unknown  late       waiting    duplicate  conflict   conflict   late
due        unknown  duplicate  late       ready      late       late       late
lost       unknown  duplicate  ready      late       late       late       late
"""
ROWS = [line.split() for line in TABLE.strip().splitlines()]
EVENTS: dict[str, StepEvent] = {
    "next": StepStarted("a", 2),
    "start": StepStarted("a", 1),
    "success": StepSucceeded("a", 1, MAIN),
    "failure": StepFailed("a", 1),
    "retry": StepRetryScheduled("a", 1),
    "due": StepRetryDue("a", 1),
    "lost": StepLost("a", 1),
}
REFUSED = {
    "illegal": "illegal_transition",
    "conflict": "conflicting_result",
    "unknown": "unknown_attempt",
}


@pytest.mark.parametrize("state", ROWS[0][1:])
@pytest.mark.parametrize("name", [row[0] for row in ROWS[1:]])
def test_every_event_in_every_state(name: str, state: str) -> None:
    expected = next(row for row in ROWS if row[0] == name)[ROWS[0].index(state)]
    run = Run("a:load_first b:load_first")
    if state == "cancelled":
        run.play("a*")
        run.send(CancelRun())
    else:
        run.play(*STATES[state])
    before = run.execution
    event = StepStarted("a", 1) if (name, state) == ("next", "new") else EVENTS[name]
    if (name, state) == ("start", "new"):
        event = StepStarted("a", 0)
    if expected in REFUSED:
        with pytest.raises(ExecutionError) as caught:
            run.send(event)
        assert (caught.value.code, caught.value.node) == (REFUSED[expected], "a")
    elif expected in set(Ignored):
        decision = run.send(event)
        assert (decision.ignored, decision.transitions) == (expected, ())
    else:
        assert run.send(event).ignored is None
        assert run.execution.steps["a"].state == expected
        return
    assert run.execution is before


@pytest.mark.parametrize("event", EVENTS.values(), ids=EVENTS)
def test_steps_that_are_never_executed_refuse_everything(event: StepEvent) -> None:
    plan = plan_execution(workflow_2("s:start a:branch b", "s>a", "a.yes>b", retry=RETRY), SERVICES)
    pending = initial_execution(plan)
    skipped = {
        "s": Step(StepState.REUSED, 0, MAIN),
        "a": Step(StepState.REUSED, 0, frozenset({"no"})),
        "b": Step(StepState.SKIPPED),
    }
    states = [
        (pending, "a"),
        (Execution(RunState.RUNNING, skipped), "a"),
        (Execution(RunState.RUNNING, skipped), "b"),
    ]
    for execution, node in states:
        for candidate in (replace(event, node=node), StepStarted(node, 1)):
            with pytest.raises(ExecutionError) as caught:
                apply_event(plan, execution, candidate)
            assert caught.value.code in (
                "unknown_attempt", "illegal_transition", "unknown_output"
            )  # fmt: skip


@pytest.mark.parametrize(
    ("state", "after", "ignored"),
    [
        (RunState.PENDING, RunState.PENDING, Ignored.LATE),
        (RunState.RUNNING, RunState.FAILED, None),
        (RunState.SUCCEEDED, RunState.SUCCEEDED, Ignored.LATE),
        (RunState.FAILED, RunState.FAILED, Ignored.LATE),
        (RunState.CANCELLED, RunState.CANCELLED, Ignored.LATE),
    ],
)
def test_a_deadline_only_ends_a_run_that_is_running(
    state: RunState, after: RunState, ignored: Ignored | None
) -> None:
    run = Run("a:start", deadline=60)
    decision = apply_event(run.plan, Execution(state, run.execution.steps), RunExpired())
    assert (decision.execution.run, decision.ignored) == (after, ignored)


# Waiting


def test_a_failure_then_success() -> None:
    run = Run("a:load_first b", "a>b")
    run.play("a*", "aw")
    assert (run.execution.run, run.states) == ("running", "wp")  # Nothing after it starts.
    assert run.execution.steps["a"] == Step(StepState.WAITING, 1, retries=1)
    assert is_parked(run.execution)
    run.play("aR", "a*", "a+", "b*", "b+")
    assert (run.execution.run, run.states) == ("succeeded", "++")
    assert run.execution.steps["a"] == Step(StepState.SUCCEEDED, 2, MAIN, retries=1)


def test_a_waiting_step_can_not_be_executed() -> None:
    run = Run("a:load_first")
    run.play("a*", "aw")
    for attempt in (2, 3):
        with pytest.raises(ExecutionError):
            run.send(StepStarted("a", attempt))
    assert apply_event(run.plan, run.execution, StepStarted("a", 1)).ignored is Ignored.LATE
    assert run.states == "w"


def test_other_branches_go_on_and_a_merge_waits() -> None:
    run = Run("a:start b:load c:load d", "a>b", "a>c", "b>d", "c>d")
    run.play("a*", "a+", "b*", "c*", "bw")
    assert not is_parked(run.execution)
    run.play("c+")
    assert run.states == "+w+p"
    assert is_parked(run.execution)
    assert summarize(run.plan, run.execution).blocked == {"d": ("b",)}
    run.play("bR", "b*", "b+")
    assert run.states == "+++R"


def test_a_run_is_parked_only_while_a_step_waits() -> None:
    run = Run("a:load_first b", "a>b")
    assert not is_parked(initial_execution(run.plan))
    assert not is_parked(run.execution)
    run.play("a*", "aw")
    assert is_parked(run.execution)
    run.play("aR", "a*", "a+", "b*", "b+")
    assert not is_parked(run.execution)
    assert plan_execution(workflow("a:start"), SERVICES).policies == {}


def test_an_exhausted_policy_leaves_only_the_failure() -> None:
    run = Run("a:load_first b", "a>b")
    run.play("a*", "aw", "aR", "a*", "aw", "aR", "a*")
    with pytest.raises(ExecutionError, match="no retry left") as caught:
        run.play("aw")
    assert caught.value.code == "illegal_transition"
    run.play("a!")
    assert (run.execution.run, run.states) == ("failed", "!x")
    assert run.execution.steps["a"] == Step(StepState.FAILED, 3, retries=2)


def test_no_retry_without_a_policy_whatever_a_caller_says() -> None:
    plans = [
        plan_execution(workflow("a:load_first"), SERVICES),
        plan_execution(workflow_2("a:load_first"), SERVICES),
    ]
    for plan in plans:
        state = Execution(RunState.RUNNING, {"a": Step(StepState.RUNNING, 1)})
        with pytest.raises(ExecutionError, match="no retry left"):
            apply_event(plan, state, StepRetryScheduled("a", 1))


def test_a_failure_for_good_ends_the_waiting() -> None:
    run = Run("a:load_first b:load_first c:load_first d:load_first")
    run.play("a*", "b*", "c*", "aw", "b!")
    assert (run.execution.run, run.states) == ("running", "x!*x")
    with pytest.raises(ExecutionError, match="the run has failed"):
        run.play("cw")
    run.play("c!")
    assert (run.execution.run, run.states) == ("failed", "x!!x")


def test_a_lost_attempt_after_a_retry_starts_again_and_keeps_the_numbers() -> None:
    run = Run("a:load_first")
    run.play("a*", "aw", "aR", "a*", "a?")
    assert run.execution.steps["a"] == Step(StepState.READY, 2, retries=1)
    run.play("a*", "aw")
    assert run.execution.steps["a"] == Step(StepState.WAITING, 3, retries=2)


def test_a_late_failure_never_replaces_an_accepted_result() -> None:
    run = Run("a:load_first b", "a>b")
    run.play("a*", "a?", "a*", "a+")
    accepted = run.execution
    for late in (StepFailed("a", 1), StepRetryScheduled("a", 1), StepRetryDue("a", 1)):
        assert run.send(late).ignored is Ignored.LATE
    for contradiction in (StepFailed("a", 2), StepRetryScheduled("a", 2)):
        with pytest.raises(ExecutionError, match="already ended differently"):
            run.send(contradiction)
    assert run.execution is accepted


# Waking


def test_a_step_is_woken_from_its_time_on_and_never_before() -> None:
    run = Run("a:load_first b:load_first c:load_first")
    run.play("a*", "b*", "c*", "aw", "bw")
    times = {"a": NOON, "b": NOON + SECOND}
    assert wake(run.execution, times, NOON - MOMENT) == Decision(run.execution)
    first = run.keep(wake(run.execution, times, NOON))
    assert (first.ready, run.states) == (("a",), "Rw*")
    # A second orchestrator, or the same one again, has nothing left to do.
    assert wake(run.execution, times, NOON) == Decision(run.execution)
    assert run.keep(wake(run.execution, times, NOON + 30 * SECOND)).ready == ("b",)
    run.play("a*")
    assert not wake(run.execution, times, NOON + 30 * SECOND).transitions
    assert run.states == "*R*"


def test_the_same_moment_in_another_time_zone() -> None:
    run = Run("a:load_first")
    run.play("a*", "aw")
    elsewhere = NOON.astimezone(timezone(timedelta(hours=5, minutes=30)))
    assert wake(run.execution, {"a": elsewhere}, NOON).ready == ("a",)
    with pytest.raises(TypeError):  # Without a zone, a time says nothing.
        wake(run.execution, {"a": NOON.replace(tzinfo=None)}, NOON)


def test_nothing_is_woken_after_the_run_has_ended() -> None:
    run = Run("a:load_first b:load_first")
    run.play("a*", "b*", "aw")
    run.send(CancelRun())
    assert (run.execution.run, run.states) == ("cancelled", "xx")
    assert not wake(run.execution, {"a": NOON}, NOON + SECOND).transitions
    assert run.send(StepRetryDue("a", 1)).ignored is Ignored.LATE
    assert run.send(RunExpired()).ignored is Ignored.LATE


# Deadlines


def test_the_deadline_counts_from_the_start() -> None:
    assert deadline_of(Run("a:start").plan, NOON) is None
    assert deadline_of(Run("a:start", deadline=90).plan, NOON) == NOON + 90 * SECOND
    longest = Run("a:start", deadline=MAX_DEADLINE_SECONDS).plan
    assert deadline_of(longest, NOON) == NOON + timedelta(days=30)
    assert deadline_of(plan_execution(workflow("a:start"), SERVICES), NOON) is None


def test_a_run_ends_exactly_at_its_deadline() -> None:
    run = Run("a:load_first b:load_first c:load_first d:load_first e", "d>e", deadline=60)
    run.play("a*", "a+", "b*", "bw", "c*")
    assert run.states == "+w*Rp"
    assert expire(run.execution, NOON, NOON - MOMENT) == Decision(run.execution)
    assert expire(run.execution, None, NOON) == Decision(run.execution)
    decision = run.keep(expire(run.execution, NOON, NOON))
    assert (run.execution.run, run.states) == ("failed", "+xxxx")
    assert decision.ignored is None
    assert recover(run.plan, run.execution) == Decision(run.execution)
    # Whatever comes afterwards is late: the first event that was recorded decides.
    assert expire(run.execution, NOON, NOON).ignored is Ignored.LATE
    assert run.send(CancelRun()).ignored is Ignored.LATE
    for late in (StepSucceeded("c", 1, MAIN), StepFailed("c", 1), StepRetryScheduled("c", 1)):
        assert run.send(late).ignored is Ignored.LATE
    assert run.states == "+xxxx"


def test_the_deadline_comes_before_a_retry_that_is_due_at_the_same_moment() -> None:
    run = Run("a:load_first", deadline=60)
    run.play("a*", "aw")
    assert wake(run.execution, {"a": NOON}, NOON, NOON + MOMENT).ready == ("a",)
    assert wake(run.execution, {"a": NOON}, NOON, NOON) == Decision(run.execution)
    assert wake(run.execution, {"a": NOON - SECOND}, NOON + SECOND, NOON).ready == ()


def test_whether_a_planned_attempt_would_come_too_late() -> None:
    assert not is_over(None, NOON)
    assert not is_over(NOON, NOON - MOMENT)
    assert is_over(NOON, NOON)
    assert is_over(NOON, NOON + MOMENT)


@pytest.mark.parametrize("first", [CancelRun(), RunExpired(), StepSucceeded("a", 1, MAIN)])
@pytest.mark.parametrize("second", [CancelRun(), RunExpired(), StepSucceeded("a", 1, MAIN)])
def test_the_first_recorded_end_wins(first: Event, second: Event) -> None:
    run = Run("a:load_first", deadline=60)
    run.play("a*")
    run.send(first)
    ended = run.execution
    assert ended.run.is_terminal
    same = first == second and not isinstance(first, RunExpired)
    assert run.send(second).ignored is (Ignored.DUPLICATE if same else Ignored.LATE)
    assert run.execution is ended


# Saved states


def test_a_restart_leaves_waiting_steps_alone() -> None:
    run = Run("a:load_first b", "a>b")
    run.play("a*", "aw")
    assert recover(run.plan, run.execution) == Decision(run.execution)


@pytest.mark.parametrize(
    "step",
    [
        Step(StepState.WAITING, 1),
        Step(StepState.WAITING, 0, retries=1),
        Step(StepState.WAITING, 1, retries=2),
        Step(StepState.WAITING, 9, retries=3),
        Step(StepState.WAITING, 2, MAIN, retries=1),
        Step(StepState.READY, 1, retries=2),
        Step(StepState.RUNNING, 1, retries=1),
        Step(StepState.SUCCEEDED, 1, MAIN, retries=1),
        Step(StepState.RUNNING, 2, retries=-1),
        Step(StepState.PENDING, 0, retries=1),
        Step(StepState.REUSED, 1, MAIN),
    ],
)
def test_impossible_numbers_are_refused(step: Step) -> None:
    plan = plan_execution(workflow_2("a:load_first", retry=RETRY), SERVICES)
    with pytest.raises(ExecutionError) as caught:
        recover(plan, Execution(RunState.RUNNING, {"a": step}))
    assert (caught.value.code, caught.value.node) == ("inconsistent_state", "a")


def test_a_skipped_step_was_never_started() -> None:
    plan = plan_execution(workflow_2("s:start a:branch b", "s>a", "a.yes>b"), SERVICES)
    steps = {
        "s": Step(StepState.SUCCEEDED, 1, MAIN),
        "a": Step(StepState.SUCCEEDED, 1, frozenset({"no"})),
        "b": Step(StepState.SKIPPED),
    }
    recover(plan, Execution(RunState.SUCCEEDED, steps))
    steps["b"] = Step(StepState.SKIPPED, 1)
    with pytest.raises(ExecutionError):
        recover(plan, Execution(RunState.SUCCEEDED, steps))


def test_format_1_has_no_waiting_steps_and_no_deadline() -> None:
    plan = plan_execution(workflow("a:load_first"), SERVICES)
    for run, step in (
        (RunState.RUNNING, Step(StepState.WAITING, 1, retries=1)),
        (RunState.RUNNING, Step(StepState.READY, 1, retries=1)),
        (RunState.FAILED, Step(StepState.CANCELLED, 1)),
    ):
        with pytest.raises(ExecutionError) as caught:
            recover(plan, Execution(run, {"a": step}))
        assert caught.value.code == "inconsistent_state"


def test_a_run_that_failed_without_a_failed_step_needs_a_deadline() -> None:
    execution = Execution(RunState.FAILED, {"a": Step(StepState.CANCELLED, 1)})
    recover(Run("a:load_first", deadline=60).plan, execution)
    with pytest.raises(ExecutionError):
        recover(Run("a:load_first").plan, execution)
    done = Execution(RunState.FAILED, {"a": Step(StepState.SUCCEEDED, 1, MAIN)})
    with pytest.raises(ExecutionError):
        recover(Run("a:load_first", deadline=60).plan, done)
    # A deadline cancels everything at once, so nothing goes on beside a cancelled step.
    halfway = {"a": Step(StepState.CANCELLED, 1), "b": Step(StepState.RUNNING, 1)}
    with pytest.raises(ExecutionError):
        recover(
            Run("a:load_first b:load_first", deadline=60).plan, Execution(RunState.RUNNING, halfway)
        )


# Counting


@pytest.mark.parametrize(
    ("step", "about", "expected"),
    [
        (Step(), {}, (0, 0, 0, 0, 0)),
        (Step(StepState.RUNNING, 1), {}, (1, 0, 0, 0, 0)),
        (Step(StepState.WAITING, 1, retries=1), {}, (1, 1, 1, 0, 0)),
        (Step(StepState.READY, 2, retries=1), {}, (2, 1, 1, 1, 1)),
        (Step(StepState.RUNNING, 3, retries=1), {}, (3, 1, 1, 1, 1)),
        (Step(StepState.SUCCEEDED, 3, MAIN, 2), {}, (3, 2, 2, 0, 0)),
        (Step(StepState.FAILED, 4, retries=3), {}, (4, 3, 4, 0, 0)),
        (Step(StepState.FAILED, 6, retries=3), {"given_up": True}, (6, 3, 3, 3, 2)),
        (Step(StepState.FAILED, 1), {"given_up": True}, (1, 0, 0, 1, 0)),
        (Step(StepState.CANCELLED, 2, retries=1), {}, (2, 1, 1, 1, 1)),
        (Step(StepState.CANCELLED, 2, retries=1), {"interrupted": True}, (2, 1, 1, 0, 0)),
        (Step(StepState.FAILED, 13, retries=10), {"given_up": True}, (13, 10, 10, 3, 2)),
    ],
)
def test_lost_attempts_and_reported_failures_are_counted_apart(
    step: Step, about: dict[str, bool], expected: tuple[int, ...]
) -> None:
    counts = count_attempts(step, **about)
    assert counts == AttemptCounts(*expected)
    if step.attempt:
        # The formula of the page. A start that was granted may not have happened yet.
        granted = 1 + counts.retries + counts.recovery_starts
        assert granted - counts.starts in (0, 1)


def test_only_what_ended_that_way_can_be_counted_that_way() -> None:
    with pytest.raises(ValueError, match="only a failed step"):
        count_attempts(Step(StepState.RUNNING, 1), given_up=True)
    with pytest.raises(ValueError, match="only a failed step"):
        count_attempts(Step(StepState.FAILED, 1), interrupted=True)


def test_cancelling_a_parked_run_needs_no_plan() -> None:
    run = Run("a:load_first b", "a>b")
    run.play("a*", "aw")
    assert run.keep(cancel(run.execution)).ignored is None
    assert (run.execution.run, run.states) == ("cancelled", "xx")
