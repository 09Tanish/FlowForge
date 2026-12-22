from pathlib import Path
from typing import Any

import pytest
from core_helpers import TYPES, valid_workflows, workflow
from hypothesis import given, settings
from hypothesis import strategies as st

from flowforge_core.builtin import BUILTIN_TYPES
from flowforge_core.definition import WorkflowDefinition
from flowforge_core.issues import InvalidWorkflowError, IssueCode
from flowforge_core.json_values import parse_strictly
from flowforge_core.planning import (
    CancelRun,
    Decision,
    Event,
    Execution,
    ExecutionPlan,
    Ignored,
    StartRun,
    Step,
    StepFailed,
    StepLost,
    StepStarted,
    StepSucceeded,
    Transition,
    active_inputs,
    apply_event,
    initial_execution,
    plan_execution,
    recover,
    summarize,
)
from flowforge_core.serialization import parse_json, to_json
from flowforge_core.states import STEP_TRANSITIONS, ExecutionError, RunState, StepState

MAIN = frozenset({"main"})
NOTHING: frozenset[str] = frozenset()


class Run:
    """Plays events one after another."""

    def __init__(self, nodes: str, *edges: str) -> None:
        self.plan = plan_execution(workflow(nodes, *edges), TYPES)
        self.execution = initial_execution(self.plan)
        self.send(StartRun())

    def send(self, event: Event) -> Decision:
        decision = apply_event(self.plan, self.execution, event)
        self.execution = decision.execution
        return decision

    def start(self, node: str) -> Decision:
        return self.send(StepStarted(node, self.execution.steps[node].attempt + 1))

    def succeed(self, node: str, *outputs: str) -> Decision:
        """Without outputs, the step uses its port "main"."""
        self.start(node)
        used = frozenset(outputs) or MAIN
        return self.send(StepSucceeded(node, self.execution.steps[node].attempt, used))

    def fail(self, node: str) -> Decision:
        self.start(node)
        return self.send(StepFailed(node, self.execution.steps[node].attempt))

    @property
    def states(self) -> str:
        """One letter for each step by ID: pending, Ready, running (*), succeeded (+), failed (!),
        skipped (-), cancelled (x)."""
        letters = {
            StepState.PENDING: "p",
            StepState.READY: "R",
            StepState.RUNNING: "*",
            StepState.SUCCEEDED: "+",
            StepState.FAILED: "!",
            StepState.SKIPPED: "-",
            StepState.CANCELLED: "x",
        }
        steps = sorted(self.execution.steps.items())
        return "".join(letters[step.state] for _, step in steps)


def test_only_valid_workflows_can_be_planned() -> None:
    with pytest.raises(InvalidWorkflowError) as caught:
        plan_execution(workflow("a:start b", "b>b"), TYPES)
    assert IssueCode.SELF_CONNECTION in {issue.code for issue in caught.value.result.issues}


def test_a_run_starts_with_every_node_that_waits_for_nothing() -> None:
    plan = plan_execution(workflow("a:start b c:start", "a>b"), TYPES)
    before = initial_execution(plan)
    assert (before.run, {step.state for step in before.steps.values()}) == ("pending", {"pending"})
    decision = apply_event(plan, before, StartRun())
    assert decision.execution.run is RunState.RUNNING
    assert decision.ready == ("a", "c")


def test_a_chain_ends_successfully() -> None:
    run = Run("a:start b c", "a>b", "b>c")
    assert run.succeed("a").ready == ("b",)
    assert run.succeed("b").ready == ("c",)
    assert run.succeed("c").ready == ()
    assert (run.execution.run, run.states) == (RunState.SUCCEEDED, "+++")


def test_a_join_waits_for_every_branch() -> None:
    run = Run("a:start b c d", "a>b", "a>c", "b>d", "c>d")
    run.succeed("a")
    assert run.succeed("b").ready == ()
    assert run.states == "++Rp"
    assert run.succeed("c").ready == ("d",)


def test_an_inactive_branch_is_skipped_to_its_end_and_the_join_still_runs() -> None:
    run = Run("a:start b:branch c d e f", "a>b", "b.yes>c", "b.no>d", "d>e", "c>f", "e>f")
    run.succeed("a")
    decision = run.succeed("b", "yes")
    assert run.states == "++R--p"
    assert decision.transitions[-2:] == (
        Transition("d", StepState.PENDING, StepState.SKIPPED),
        Transition("e", StepState.PENDING, StepState.SKIPPED),
    )
    assert run.succeed("c").ready == ("f",)
    run.succeed("f")
    assert run.execution.run is RunState.SUCCEEDED


def test_nested_branches() -> None:
    run = Run(
        "a:start b:branch c:branch d e f g",
        "a>b", "b.yes>c", "b.no>d", "c.yes>e", "c.no>f", "d>g", "e>g", "f>g",
    )  # fmt: skip
    run.succeed("a")
    run.succeed("b", "yes")
    run.succeed("c", "no")
    assert run.states == "+++--Rp"
    run.succeed("f")
    assert run.states == "+++--+R"


def test_a_step_that_uses_no_output_ends_its_path() -> None:
    run = Run("a:start b c", "a>b", "b>c")
    run.start("a")
    run.send(StepSucceeded("a", 1, NOTHING))
    assert (run.execution.run, run.states) == (RunState.SUCCEEDED, "+--")


@pytest.mark.parametrize(
    ("left", "right", "extra", "expected"),
    [
        ("active", "active", "active", "R"),
        ("active", "active", "inactive", "R"),
        ("active", "inactive", "active", "-"),
        ("inactive", "active", "inactive", "-"),
        ("inactive", "inactive", "active", "-"),
        ("inactive", "inactive", "inactive", "-"),
        ("active", "active", "waiting", "p"),
        ("inactive", "waiting", "active", "p"),
        ("active", "failed", "active", "x"),
        ("inactive", "failed", "inactive", "x"),
    ],
)
def test_the_truth_table_for_joins(left: str, right: str, extra: str, expected: str) -> None:
    """The table in docs/architecture/failure-semantics.md. The first two inputs are required."""
    run = Run(
        "l:branch m:branch n:branch s:start z:pair",
        "s>l", "s>m", "s>n", "l.yes>z.left", "m.yes>z.right", "n.yes>z.extra",
    )  # fmt: skip
    run.succeed("s")
    sources = {"l": left, "m": right, "n": extra}
    for node, kind in sorted(sources.items(), key=lambda item: item[1] == "failed"):
        if kind in ("active", "inactive"):
            run.succeed(node, "yes" if kind == "active" else "no")
        elif kind == "failed":
            run.fail(node)
    assert run.states[-1] == expected


def test_an_optional_input_alone_is_enough_if_nothing_is_required() -> None:
    run = Run("a:start b:branch c:optional d:optional", "a>b", "b.yes>c", "b.no>d")
    run.succeed("a")
    run.succeed("b", "yes")
    assert run.states == "++R-"


def test_a_failure_cancels_what_has_not_started_and_waits_for_what_is_running() -> None:
    run = Run("a:start b c d e", "a>b", "a>c", "a>d", "b>e")
    run.succeed("a")
    run.start("c")
    run.fail("b")
    assert (run.execution.run, run.states) == (RunState.RUNNING, "+!*xx")
    run.send(StepSucceeded("c", 1, MAIN))
    assert (run.execution.run, run.states) == (RunState.FAILED, "+!+xx")


def test_a_lost_step_is_started_again() -> None:
    run = Run("a:start")
    run.start("a")
    assert run.send(StepLost("a", 1)).ready == ("a",)
    run.start("a")
    assert run.execution.steps["a"].attempt == 2
    run.send(StepSucceeded("a", 2, MAIN))
    assert run.execution.run is RunState.SUCCEEDED


def test_a_lost_step_is_not_started_again_after_a_failure() -> None:
    run = Run("a:start b:start")
    run.start("a")
    run.fail("b")
    decision = run.send(StepLost("a", 1))
    assert [change.after for change in decision.transitions] == ["ready", "cancelled"]
    assert decision.ready == ()
    assert (run.execution.run, run.states) == (RunState.FAILED, "x!")


def test_cancelling_ends_everything_at_once() -> None:
    run = Run("a:start b:start c:start d", "a>d")
    run.succeed("a")
    run.start("b")
    run.send(CancelRun())
    assert (run.execution.run, run.states) == (RunState.CANCELLED, "+xxx")
    assert run.send(StepSucceeded("b", 1, MAIN)).ignored is Ignored.LATE
    assert run.send(StepLost("b", 1)).ignored is Ignored.LATE
    with pytest.raises(ExecutionError, match="can't change from cancelled to running"):
        run.start("c")


def test_a_run_can_be_cancelled_before_it_starts() -> None:
    plan = plan_execution(workflow("a:start"), TYPES)
    decision = apply_event(plan, initial_execution(plan), CancelRun())
    assert decision.execution.run is RunState.CANCELLED
    assert apply_event(plan, decision.execution, CancelRun()).ignored is Ignored.DUPLICATE
    assert apply_event(plan, decision.execution, StartRun()).ignored is Ignored.LATE


def test_a_finished_run_cannot_be_cancelled_or_started() -> None:
    run = Run("a:start")
    run.succeed("a")
    assert run.send(CancelRun()).ignored is Ignored.LATE
    assert run.send(StartRun()).ignored is Ignored.DUPLICATE
    assert run.execution.run is RunState.SUCCEEDED


def test_events_of_an_earlier_attempt_are_late() -> None:
    run = Run("a:start b", "a>b")
    run.start("a")
    run.send(StepLost("a", 1))
    late = (StepSucceeded("a", 1, MAIN), StepFailed("a", 1))
    assert [run.send(event).ignored for event in late] == [Ignored.LATE] * 2
    assert run.send(StepLost("a", 1)).ignored is Ignored.DUPLICATE
    run.start("a")
    again = (*late, StepLost("a", 1), StepStarted("a", 1))
    assert [run.send(event).ignored for event in again] == [Ignored.LATE] * 4
    assert run.send(StepStarted("a", 2)).ignored is Ignored.DUPLICATE
    assert run.states == "*p"


def test_a_step_keeps_one_outcome_however_many_attempts_report() -> None:
    run = Run("a:start b", "a>b")
    run.start("a")
    run.send(StepLost("a", 1))
    run.start("a")
    assert run.send(StepSucceeded("a", 2, MAIN)).ready == ("b",)
    accepted = run.execution
    for late in (StepSucceeded("a", 1, NOTHING), StepFailed("a", 1), StepLost("a", 1)):
        assert run.send(late).ignored is Ignored.LATE
    assert run.send(StepSucceeded("a", 2, MAIN)).ignored is Ignored.DUPLICATE
    assert run.execution == accepted
    assert accepted.steps["a"] == Step(StepState.SUCCEEDED, 2, MAIN)


@pytest.mark.parametrize(
    ("first", "second", "result"),
    [
        (StepSucceeded("a", 1, MAIN), StepSucceeded("a", 1, MAIN), Ignored.DUPLICATE),
        (StepSucceeded("a", 1, MAIN), StepSucceeded("a", 1, NOTHING), "conflicting_result"),
        (StepSucceeded("a", 1, MAIN), StepFailed("a", 1), "conflicting_result"),
        (StepSucceeded("a", 1, MAIN), StepLost("a", 1), Ignored.LATE),
        (StepSucceeded("a", 1, MAIN), StepStarted("a", 1), Ignored.LATE),
        (StepSucceeded("a", 1, MAIN), StepStarted("a", 2), "illegal_transition"),
        (StepFailed("a", 1), StepFailed("a", 1), Ignored.DUPLICATE),
        (StepFailed("a", 1), StepSucceeded("a", 1, MAIN), "conflicting_result"),
        (StepFailed("a", 1), StepLost("a", 1), Ignored.LATE),
    ],
)
def test_events_after_a_result(first: Event, second: Event, result: str) -> None:
    run = Run("a:start b", "a>b")
    run.start("a")
    run.send(first)
    before = run.execution
    if isinstance(result, Ignored):
        decision = run.send(second)
        assert (decision.ignored, decision.transitions) == (result, ())
    else:
        with pytest.raises(ExecutionError) as caught:
            run.send(second)
        assert (caught.value.code, caught.value.node) == (result, "a")
    assert run.execution == before


@pytest.mark.parametrize(
    ("event", "code"),
    [
        (StepStarted("x", 1), "unknown_step"),
        (StepStarted("a", 2), "unknown_attempt"),
        (StepStarted("a", 0), "unknown_attempt"),
        (StepStarted("b", 1), "illegal_transition"),
        (StepSucceeded("a", 1, MAIN), "unknown_attempt"),
        (StepSucceeded("a", 0, MAIN), "unknown_attempt"),
        (StepSucceeded("a", 1, frozenset({"side"})), "unknown_output"),
    ],
)
def test_impossible_events_are_refused(event: Event, code: str) -> None:
    run = Run("a:start b", "a>b")
    with pytest.raises(ExecutionError) as caught:
        run.send(event)
    assert caught.value.code == code


def test_nothing_starts_before_the_run_does() -> None:
    plan = plan_execution(workflow("a:start"), TYPES)
    with pytest.raises(ExecutionError, match="can't change from pending to running"):
        apply_event(plan, initial_execution(plan), StepStarted("a", 1))


def test_inputs_follow_the_document_and_show_what_is_missing() -> None:
    run = Run(
        "a:start b:start c:branch d e:pair",
        "b>d", "a>d", "a>c", "c.no>e.extra", "a>e.left", "b>e.right",
    )  # fmt: skip
    for node in "ab":
        run.succeed(node)
    run.succeed("c", "yes")

    def sources(node: str) -> dict[str, list[str]]:
        inputs = active_inputs(run.plan, run.execution, node)
        return {port: [edge.source for edge in edges] for port, edges in inputs.items()}

    assert sources("d") == {"main": ["b", "a"]}
    assert sources("e") == {"left": ["a"], "right": ["b"], "extra": []}
    assert sources("a") == {}


def test_progress_says_what_a_step_waits_for() -> None:
    run = Run("a:start b c d", "a>b", "a>c", "b>d", "c>d")
    run.succeed("a")
    run.succeed("b")
    progress = summarize(run.plan, run.execution)
    assert progress.run is RunState.RUNNING
    assert progress.steps[StepState.SUCCEEDED] == ("a", "b")
    assert progress.steps[StepState.READY] == ("c",)
    assert progress.steps[StepState.FAILED] == ()
    assert progress.blocked == {"d": ("c",)}


@pytest.mark.parametrize(
    "saved",
    [
        {"a": Step(StepState.SUCCEEDED, 1, MAIN)},
        {"a": Step(StepState.SUCCEEDED, 0, MAIN), "b": Step()},
        {"a": Step(StepState.SUCCEEDED, 1, frozenset({"side"})), "b": Step()},
        {"a": Step(StepState.FAILED, 1, MAIN), "b": Step()},
        {"a": Step(StepState.PENDING, 1), "b": Step()},
        {"a": Step(StepState.SKIPPED), "b": Step()},
        {"a": Step(StepState.READY), "b": Step(StepState.READY)},
        {"a": Step(StepState.READY), "b": Step(StepState.CANCELLED)},
        {"a": Step(StepState.SUCCEEDED, 1, MAIN), "b": Step(StepState.SKIPPED)},
        {"a": Step(StepState.SUCCEEDED, 1, NOTHING), "b": Step(StepState.RUNNING, 1)},
    ],
)
def test_contradictory_saved_states_are_refused(saved: dict[str, Step]) -> None:
    plan = plan_execution(workflow("a:start b", "a>b"), TYPES)
    with pytest.raises(ExecutionError) as caught:
        recover(plan, Execution(RunState.RUNNING, saved))
    assert caught.value.code == "inconsistent_state"


@pytest.mark.parametrize(
    ("run", "step"),
    [
        (RunState.PENDING, Step(StepState.READY)),
        (RunState.SUCCEEDED, Step(StepState.RUNNING, 1)),
        (RunState.SUCCEEDED, Step(StepState.FAILED, 1)),
        (RunState.SUCCEEDED, Step(StepState.CANCELLED)),
        (RunState.FAILED, Step(StepState.SUCCEEDED, 1, MAIN)),
    ],
)
def test_a_run_has_to_match_its_steps(run: RunState, step: Step) -> None:
    plan = plan_execution(workflow("a:start"), TYPES)
    with pytest.raises(ExecutionError) as caught:
        recover(plan, Execution(run, {"a": step}))
    assert caught.value.code == "inconsistent_state"


def test_recovery_continues_after_only_the_result_was_saved() -> None:
    plan = plan_execution(workflow("a:start b:branch c d", "a>b", "b.yes>c", "b.no>d"), TYPES)
    done, taken = Step(StepState.SUCCEEDED, 1, MAIN), frozenset({"yes"})
    steps = {"a": done, "b": Step(StepState.SUCCEEDED, 1, taken), "c": Step(), "d": Step()}
    decision = recover(plan, Execution(RunState.RUNNING, steps))
    assert decision.ready == ("c",)
    assert decision.execution.steps["d"].state is StepState.SKIPPED

    steps["b"] = Step(StepState.FAILED, 1)
    ended = recover(plan, Execution(RunState.RUNNING, steps)).execution
    assert ended.run is RunState.FAILED
    assert ended.steps["c"].state is StepState.CANCELLED


@pytest.mark.parametrize("answer", ["true", "false"])
def test_the_documented_example(answer: str) -> None:
    """The table in docs/architecture/execution-planning.md."""
    path = Path(__file__).parents[3] / "docs" / "architecture" / "examples" / "order-review.json"
    document = parse_json(path.read_text(encoding="utf-8"))
    plan = plan_execution(parse_strictly(WorkflowDefinition, document), BUILTIN_TYPES)
    decision = apply_event(plan, initial_execution(plan), StartRun())
    started = []
    while decision.ready:
        (node,) = decision.ready
        started.append(node)
        used = frozenset({answer}) if node == "is_large" else MAIN
        running = apply_event(plan, decision.execution, StepStarted(node, 1))
        decision = apply_event(plan, running.execution, StepSucceeded(node, 1, used))
        if node == "is_large" and answer == "false":
            assert decision.ready == ("join",)
    middle = ["for_review"] if answer == "true" else []
    assert started == ["start", "order", "is_large", *middle, "join", "record"]
    assert decision.execution.run is RunState.SUCCEEDED
    skipped = summarize(plan, decision.execution).steps[StepState.SKIPPED]
    assert skipped == (() if middle else ("for_review",))


def expected_steps(plan: ExecutionPlan, outputs: dict[str, frozenset[str]]) -> dict[str, Step]:
    """A second, simpler statement of the rules. Generated nodes only depend on earlier ones."""
    result: dict[str, Step] = {}
    for node in plan.definition.nodes:
        edges = [edge for edge in plan.definition.edges if edge.target == node.id]
        supplied = {e.target_port for e in edges if e.source_port in result[e.source].outputs}
        required = {p.name for p in plan.contracts[node.id].inputs if p.required}
        runs = node.type in ("t.start", "t.old") or (supplied and required <= supplied)
        result[node.id] = (
            Step(StepState.SUCCEEDED, 1, outputs[node.id]) if runs else Step(StepState.SKIPPED)
        )
    return result


def play(
    plan: ExecutionPlan, outputs: dict[str, frozenset[str]], draw: Any, trouble: bool
) -> Execution:
    """Run with many workers that end in any order, and check every rule on the way."""
    execution = initial_execution(plan)
    event: Event = StartRun()
    offered: list[tuple[str, int]] = []
    ended: dict[str, Step] = {}
    for _ in range(20 * len(plan.order) + 5):
        before = execution
        decision = apply_event(plan, before, event)
        assert apply_event(plan, before, event) == decision  # Equal input, equal decision.
        execution = decision.execution

        for change in decision.transitions:
            assert change.after in STEP_TRANSITIONS[change.before]
        for node in decision.ready:
            assert all(execution.steps[n].state.is_terminal for n in plan.graph.predecessors[node])
            offered.append((node, execution.steps[node].attempt))
        assert len(offered) == len(set(offered))  # Never the same work twice.

        for node, step in ended.items():
            assert execution.steps[node] == step  # What has ended stays as it is.
        ended = {n: s for n, s in execution.steps.items() if s.state.is_terminal}

        # Deciding step by step gives the same as deciding from the saved state alone.
        assert recover(plan, execution) == Decision(execution)
        assert apply_event(plan, execution, event).ignored  # Delivered twice.

        if execution.run.is_terminal:
            assert len(ended) == len(plan.order)
            return execution
        active = [n for n in plan.order if execution.steps[n].state in ("ready", "running")]
        assert active, "the run waits forever"
        node = draw(st.sampled_from(active))
        step = execution.steps[node]
        if step.state is StepState.READY:
            event = StepStarted(node, step.attempt + 1)
            continue
        events: list[Event] = [StepSucceeded(node, step.attempt, outputs[node])]
        if trouble:
            events += [events[0], StepFailed(node, step.attempt), CancelRun()]
            events += [StepLost(node, step.attempt)] * (step.attempt < 3)
        event = draw(st.sampled_from(events))
    raise AssertionError("the run never ended")


@settings(max_examples=300, deadline=None)
@given(valid_workflows(), st.data())
def test_any_run_follows_the_rules(definition: WorkflowDefinition, data: st.DataObject) -> None:
    text = to_json(definition)
    plan = plan_execution(definition, TYPES)
    outputs = {
        node: data.draw(st.frozensets(st.sampled_from([p.name for p in contract.outputs])))
        for node, contract in plan.contracts.items()
    }
    smooth = play(plan, outputs, data.draw, trouble=False)
    assert (smooth.run, smooth.steps) == (RunState.SUCCEEDED, expected_steps(plan, outputs))

    ended = play(plan, outputs, data.draw, trouble=True)
    states = {step.state for step in ended.steps.values()}
    if ended.run is RunState.SUCCEEDED:
        assert states <= {StepState.SUCCEEDED, StepState.SKIPPED}
    elif ended.run is RunState.FAILED:
        assert StepState.FAILED in states
    for node, step in ended.steps.items():  # Inactive branches never run, whatever else happens.
        if step.attempt:
            assert smooth.steps[node].state is StepState.SUCCEEDED
    assert to_json(definition) == text


def test_decisions_do_not_depend_on_the_order_in_the_document() -> None:
    one = workflow("a:start b c d e", "a>b", "a>c", "a>d", "b>e", "c>e", "d>e")
    other = one.model_copy(update={"nodes": one.nodes[::-1], "edges": one.edges[::-1]})
    decisions = []
    for definition in (one, other):
        plan = plan_execution(definition, TYPES)
        started = apply_event(plan, initial_execution(plan), StartRun()).execution
        running = apply_event(plan, started, StepStarted("a", 1)).execution
        decisions.append(apply_event(plan, running, StepSucceeded("a", 1, MAIN)))
    assert decisions[0] == decisions[1]
    assert decisions[0].ready == ("b", "c", "d")


def test_an_execution_cannot_be_changed() -> None:
    run = Run("a:start")
    steps: Any = run.execution.steps
    with pytest.raises(TypeError):
        steps["a"] = Step()
    before = run.execution
    run.succeed("a")
    assert before.steps["a"] == Step(StepState.READY)
