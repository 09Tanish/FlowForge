"""Random runs of random workflows with failures, crashes, cancellations, deadlines and recoveries.

The simulation keeps a history of everything that happens, and after each event compares the state
with it. It knows the promises of the rules, but not how they are implemented. In pytest it plays a
few hundred workflows. For a long run, with a seed that makes it repeatable:

    uv run python packages/core/tests/simulation.py --runs 100000 --seed 1
"""

import argparse
import random
import time
from collections import Counter, defaultdict
from collections.abc import Mapping
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import Any

from core_helpers import TYPES

from flowforge_core import planning as p
from flowforge_core.definition import read_definition
from flowforge_core.failures import FailureCode as F
from flowforge_core.recovery import (
    RecoveryError,
    RecoveryErrorCode,
    RunRecord,
    continue_run,
)
from flowforge_core.retries import FinalReason, Retry, RetryPolicy, longest_delay, most_starts
from flowforge_core.states import ExecutionError, RunState, StepState

MAX_LOSSES = 3
LONGEST_CHAIN = 6  # Of runs that continue each other.
CLOCK_STARTS = datetime(2026, 1, 1, tzinfo=UTC)
KINDS = ("start", "load", "load", "pay", "branch", "branch", "pair", "optional")

RETRYABLE = (
    F.DEPENDENCY_UNAVAILABLE,
    F.RATE_LIMITED,
    F.SERVICE_FAILED,
    F.TIMEOUT,
    F.NODE_FAILED,
)
# Written out a second time on purpose. After any other failure, an effect may have happened.
NOTHING_HAPPENED = {
    F.DEPENDENCY_UNAVAILABLE,
    F.RATE_LIMITED,
    F.AUTHENTICATION_FAILED,
    F.INVALID_CONFIGURATION,
    F.UNSUPPORTED_NODE,
    F.MISSING_INPUT,
    F.INVALID_INPUT_TYPE,
    F.INPUT_TOO_LARGE,
}
REPORTABLE = [code for code in F if code not in (F.LEASE_LOST, F.RECOVERY_LIMIT_EXCEEDED)]


def random_document(rng: random.Random, *, schema_version: int = 2) -> dict[str, Any]:
    """Node n0 comes first, and every node depends only on earlier ones."""
    kinds = ["start"]
    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []
    kinds += [rng.choice(KINDS) for _ in range(rng.randrange(9))]
    # Mostly the previous node leads to long chains, and mostly the first one to wide graphs.
    near = rng.choice(("any", "any", "previous", "first"))
    for index, kind in enumerate(kinds):
        node: dict[str, Any] = {"id": f"n{index}", "type": f"t.{kind}", "type_version": 1}
        nodes.append(node | {"name": kind})
        if index == 0:
            continue
        contract = TYPES.latest(f"t.{kind}")
        for port in contract.inputs:
            least = 1 if port.required or len(contract.inputs) == 1 else 0
            wanted = rng.randint(least, 3 if port.multiple else 1)
            sources = {"any": range(index), "previous": [index - 1], "first": [0]}[near]
            ends = [
                (f"n{source}", output.name)
                for source in sources
                for output in TYPES.latest(f"t.{kinds[source]}").outputs
            ]
            for source, output in rng.sample(ends, min(wanted, len(ends))):
                edge = {"id": f"e{len(edges)}", "source": source, "source_port": output}
                edges.append(edge | {"target": f"n{index}", "target_port": port.name})
    rng.shuffle(edges)
    head = {"schema_version": schema_version, "id": "random", "version": 1, "name": "Random"}
    if schema_version == 1:
        return head | {"nodes": nodes, "edges": edges}
    for node in nodes:
        if rng.random() < 0.7:
            node["retry"] = random_policy(rng)
    deadline = rng.randint(1, 200) if rng.random() < 0.3 else None
    return head | {"nodes": nodes, "edges": edges, "limits": {"deadline_seconds": deadline}}


def random_policy(rng: random.Random) -> dict[str, Any]:
    first = rng.randint(1, 20)
    return {
        "max_retries": rng.choice((1, 2, 3, 4, 10)),
        "initial_delay_seconds": first,
        "max_delay_seconds": first * rng.randint(1, 9),
        "multiplier": rng.randint(1, 4),
        "jitter": rng.choice(("full", "none")),
        "give_up_after_seconds": rng.choice((first, first + 15, 300, 3600, 604_800)),
        "on": [str(code) for code in rng.sample(RETRYABLE, rng.randint(1, 5))],
    }


@dataclass
class Attempt:
    started_at: float
    end: str | None = None  # succeeded, retried, failed, lost, given up or cancelled
    code: F | None = None


@dataclass
class World:
    """What outlives a run: effects outside FlowForge, and accepted results."""

    effects: Counter[str] = field(default_factory=Counter)
    confirmed_twice: Counter[str] = field(default_factory=Counter)
    accepted: set[str] = field(default_factory=set)


class Simulation:
    """One run, with everything that a database would remember about it."""

    def __init__(
        self,
        plan: p.ExecutionPlan,
        execution: p.Execution,
        world: World,
        rng: random.Random,
        stats: Counter[str],
    ) -> None:
        self.plan, self.initial, self.execution = plan, execution, execution
        self.world, self.rng, self.stats = world, rng, stats
        self.now = 0.0
        self.deadline: datetime | None = None
        self.events: list[p.Event] = []
        self.attempts: dict[str, list[Attempt]] = defaultdict(list)
        self.retry_at: dict[str, datetime] = {}
        # How often an attempt succeeds, and how often it doesn't end with a success or a loss.
        self.success, self.report = rng.choice(((0.7, 0.9), (0.25, 0.65), (0.03, 0.85)))
        self.frozen = rng.random() < 0.2  # Time only passes while nothing else can happen.

    @property
    def clock(self) -> datetime:
        return CLOCK_STARTS + timedelta(seconds=self.now)

    def is_repeatable(self, node: str) -> bool:
        return self.plan.contracts[node].repeatable

    def in_state(self, state: StepState) -> list[str]:
        return [node for node, step in self.execution.steps.items() if step.state is state]

    # What happens

    def play(self) -> None:
        for _ in range(20_000):
            if self.execution.run.is_terminal:
                break
            self.stats["events played"] += 1
            self.next_thing()
            self.compare_with_history()
        assert self.execution.run.is_terminal, "the run never ends"
        self.replay()
        self.stats[f"run {self.execution.run}"] += 1

    def next_thing(self) -> None:
        roll = self.rng.random()
        if self.execution.run is RunState.PENDING:
            self.save(p.CancelRun() if roll < 0.05 else p.StartRun())
            self.deadline = p.deadline_of(self.plan, self.clock)
            return
        if not self.frozen:
            self.now += min(self.rng.expovariate(1 / 2), 60)
        ready, running = self.in_state(StepState.READY), self.in_state(StepState.RUNNING)
        if roll < 0.005:
            self.save(p.CancelRun())
        elif roll < 0.10:
            self.check_the_deadline()
        elif roll < 0.25:
            self.repeat_something()
        elif roll < 0.35:
            self.contradict_something()
        elif roll < 0.45:
            self.wake()
        elif ready and (roll < 0.7 or not running):
            self.start(self.rng.choice(ready))
        elif running:
            self.end(self.rng.choice(running))
        else:
            self.wait_until_something_is_due()

    def check_the_deadline(self) -> None:
        decision = p.expire(self.execution, self.deadline, self.clock)
        if self.deadline is None or self.clock < self.deadline:
            assert decision == p.Decision(self.execution), "ended before the deadline"
            return
        self.save(p.RunExpired())
        assert self.execution == decision.execution
        self.stats["deadline passed"] += 1

    def wake(self) -> None:
        due = {node for node, moment in self.retry_at.items() if moment <= self.clock}
        if self.deadline and self.deadline <= self.clock:
            due = set()
        before = self.execution
        decision = p.wake(before, self.retry_at, self.clock, self.deadline)
        woken = {change.node for change in decision.transitions}
        assert woken == due, "woken too early, or not at all"
        for node in sorted(woken):  # Many at once is the same as one after another.
            self.save(p.StepRetryDue(node, before.steps[node].attempt))
        assert self.execution == decision.execution
        assert not p.wake(self.execution, dict.fromkeys(woken, self.clock), self.clock).transitions
        self.stats["woken"] += len(woken)

    def wait_until_something_is_due(self) -> None:
        assert p.is_parked(self.execution), "nothing is in progress, and nothing is planned"
        moments = [*self.retry_at.values(), *([self.deadline] if self.deadline else [])]
        self.now = max(self.now, (min(moments) - CLOCK_STARTS).total_seconds())
        self.check_the_deadline()
        if not self.execution.run.is_terminal:
            self.wake()
        self.stats["parked"] += 1

    def start(self, node: str) -> None:
        for edge in self.plan.incoming[node]:
            source = self.execution.steps[edge.source].state
            assert source in ("succeeded", "reused", "skipped"), "started too early"
        assert node not in self.world.accepted, "an accepted result would be made again"
        self.save(p.StepStarted(node, self.execution.steps[node].attempt + 1))
        self.attempts[node].append(Attempt(self.now))

    def end(self, node: str) -> None:
        if not self.frozen:
            self.now += self.rng.random() * 5
        step, attempt = self.execution.steps[node], self.attempts[node][-1]
        roll = self.rng.random()
        if roll < self.success:
            ports = [port.name for port in self.plan.contracts[node].outputs]
            used = frozenset(self.rng.sample(ports, self.rng.randint(0, len(ports))))
            attempt.end = "succeeded"
            self.world.effects[node] += 1
            self.world.accepted.add(node)
            self.save(p.StepSucceeded(node, step.attempt, used))
        elif roll < self.report:
            policy = self.policy(node)
            expected = [F(name) for name in policy.on] if policy else RETRYABLE
            usual = self.rng.random() < 0.9
            self.fail(node, self.rng.choice(expected if usual else REPORTABLE))
        else:
            self.lose(node)

    def fail(self, node: str, code: F) -> None:
        step, attempt = self.execution.steps[node], self.attempts[node][-1]
        attempt.code = code
        self.maybe_an_effect(node, code)
        elapsed = self.now - self.attempts[node][0].started_at
        not_before = self.rng.choice((0, 0, 0, self.rng.random() * 90))
        # The ends of the range are rare in random numbers, and most interesting.
        chance = self.rng.choice((0.0, 1.0, self.rng.random(), self.rng.random()))
        decision = p.decide_failure(
            self.plan,
            self.execution,
            node,
            code,
            elapsed=elapsed,
            chance=chance,
            not_before=not_before,
        )
        self.compare_decision(node, code, decision, elapsed, not_before)
        if isinstance(decision, Retry):
            attempt.end = "retried"
            self.retry_at[node] = self.clock + timedelta(seconds=decision.delay_seconds)
            self.save(p.StepRetryScheduled(node, step.attempt))
            self.stats["retries"] += 1
        else:
            attempt.end = "failed"
            self.save(p.StepFailed(node, step.attempt))
            self.stats[f"final {decision}"] += 1

    def lose(self, node: str) -> None:
        step, attempt = self.execution.steps[node], self.attempts[node][-1]
        self.maybe_an_effect(node, None)
        losses = 1 + sum(earlier.end == "lost" for earlier in self.attempts[node])
        reason = p.decide_loss(self.plan, self.execution, node, max_losses=MAX_LOSSES)
        if not self.is_repeatable(node):
            assert reason is FinalReason.OUTCOME_UNKNOWN
        else:
            assert reason == (FinalReason.LOSSES_EXHAUSTED if losses >= MAX_LOSSES else None)
        if reason is None:
            attempt.end, attempt.code = "lost", F.LEASE_LOST
            self.save(p.StepLost(node, step.attempt))
            self.stats["lost attempts"] += 1
            return
        in_doubt = reason is FinalReason.OUTCOME_UNKNOWN
        attempt.code = F.OUTCOME_UNKNOWN if in_doubt else F.RECOVERY_LIMIT_EXCEEDED
        attempt.end = "given up"
        self.save(p.StepFailed(node, step.attempt))
        self.stats[f"final {reason}"] += 1

    def maybe_an_effect(self, node: str, code: F | None) -> None:
        if code not in NOTHING_HAPPENED and self.rng.random() < 0.5:
            self.world.effects[node] += 1

    def repeat_something(self) -> None:
        """Whatever was said before is said again. That never changes anything."""
        if self.events:
            before = self.execution
            decision = p.apply_event(self.plan, before, self.rng.choice(self.events))
            assert decision.ignored and decision.execution is before and not decision.transitions
            self.stats[f"repeated: {decision.ignored}"] += 1

    def contradict_something(self) -> None:
        """An attempt that is over reports something else, or one that never was reports at all."""
        known = [node for node, attempts in self.attempts.items() if attempts]
        if not known:
            return
        node = self.rng.choice(known)
        number = self.rng.randint(1, len(self.attempts[node]) + 2)
        kinds = (p.StepFailed, p.StepLost, p.StepRetryScheduled, p.StepRetryDue)
        kind = self.rng.choice(kinds)
        event = self.rng.choice((kind(node, number), p.StepSucceeded(node, number, frozenset())))
        is_known = number <= len(self.attempts[node])
        if is_known and (
            self.attempts[node][number - 1].end is None
            or (isinstance(event, p.StepRetryDue) and node in self.retry_at)
        ):
            return  # It would be true.
        before = self.execution
        try:
            decision = p.apply_event(self.plan, before, event)
        except ExecutionError as error:
            assert error.code == ("conflicting_result" if is_known else "unknown_attempt")
            self.stats[f"refused: {error.code}"] += 1
        else:
            assert is_known and decision.ignored and decision.execution is before
            self.stats[f"contradiction ignored: {decision.ignored}"] += 1

    # What must be true

    def save(self, event: p.Event) -> None:
        before = self.execution
        decision = p.apply_event(self.plan, before, event)
        assert not decision.ignored and not before.run.is_terminal
        for change in decision.transitions:
            assert not change.before.is_terminal, "a step that had ended was changed"
            if change.before is StepState.WAITING:
                del self.retry_at[change.node]
            if change.before is StepState.RUNNING and change.after is StepState.CANCELLED:
                self.attempts[change.node][-1].end = "cancelled"
                self.maybe_an_effect(change.node, None)
        self.execution = decision.execution
        self.events.append(event)

    def compare_decision(
        self,
        node: str,
        code: F,
        decision: Retry | FinalReason,
        elapsed: float,
        not_before: float,
    ) -> None:
        policy = self.policy(node)
        retried = sum(attempt.end == "retried" for attempt in self.attempts[node])
        if isinstance(decision, FinalReason):
            in_doubt = self.is_in_doubt(node, code)
            assert (decision is FinalReason.OUTCOME_UNKNOWN) == in_doubt
            assert decision.needs_investigation == in_doubt
            if decision is FinalReason.RETRIES_EXHAUSTED:
                assert policy and retried == policy.max_retries
            return
        assert policy and code in policy.on and retried < policy.max_retries
        assert not self.is_in_doubt(node, code), "an uncertain effect would be repeated"
        assert not self.in_state(StepState.FAILED), "a retry in a run that has failed"
        assert elapsed + decision.delay_seconds <= policy.give_up_after_seconds + 1e-6
        assert not_before <= decision.delay_seconds + 1e-9
        assert decision.delay_seconds <= not_before + longest_delay(policy, retried)

    def is_in_doubt(self, node: str, code: F) -> bool:
        has_effects = not self.is_repeatable(node)
        return code is F.OUTCOME_UNKNOWN or (has_effects and code not in NOTHING_HAPPENED)

    def policy(self, node: str) -> RetryPolicy | None:
        return next(n for n in self.plan.definition.nodes if n.id == node).retry

    def compare_with_history(self) -> None:
        run, steps = self.execution.run, self.execution.steps
        assert p.recover(self.plan, self.execution) == p.Decision(self.execution)
        states = {step.state for step in steps.values()}
        if run is RunState.RUNNING:
            assert states & {StepState.READY, StepState.RUNNING, StepState.WAITING}
            assert not states >= {StepState.FAILED, StepState.WAITING}
        for node, step in steps.items():
            attempts = self.attempts[node]
            ends = Counter(attempt.end for attempt in attempts)
            assert (step.attempt, step.retries) == (len(attempts), ends["retried"])
            assert (step.state is StepState.WAITING) == (node in self.retry_at)
            assert ends["succeeded"] + ends["failed"] + ends["given up"] <= 1
            assert ends[None] == (step.state is StepState.RUNNING)
            assert step.attempt <= most_starts(self.policy(node), MAX_LOSSES)
            counts = p.count_attempts(
                step, given_up=bool(ends["given up"]), interrupted=bool(ends["cancelled"])
            )
            assert counts == p.AttemptCounts(
                starts=len(attempts),
                retries=ends["retried"],
                failures=ends["retried"] + ends["failed"],
                lost=ends["lost"] + ends["given up"],
                recovery_starts=ends["lost"],
            )
            if step.state is StepState.REUSED:
                assert not attempts, "a reused step was executed"
            allowed = 1 + self.world.confirmed_twice[node]
            assert self.is_repeatable(node) or self.world.effects[node] <= allowed

    def replay(self) -> None:
        execution = self.initial
        for event in self.events:
            execution = p.apply_event(self.plan, execution, event).execution
        assert execution == self.execution, "the events don't lead to this state"

    # A run that continues it

    def next_run(self) -> p.Execution:
        """Continue the run, after a person has looked at the steps that are in doubt."""
        record = RunRecord("random", 1, {"input": 1}, self.execution)
        failures = {n: a[-1].code for n, a in self.attempts.items() if a and a[-1].code}
        interrupted = {n for n, a in self.attempts.items() if a and a[-1].end == "cancelled"}
        expected = {
            node
            for node, step in self.execution.steps.items()
            if (step.state is StepState.FAILED and self.is_in_doubt(node, failures[node]))
            or (node in interrupted and not self.is_repeatable(node))
        }
        if expected:
            try:
                continue_run(self.plan, record, failures=failures, interrupted=interrupted)
            except RecoveryError as error:
                assert error.code is RecoveryErrorCode.CONFIRMATION_REQUIRED
                assert set(error.nodes) == expected
            else:
                raise AssertionError("an uncertain effect would be repeated without a person")
        following = continue_run(
            self.plan, record, failures=failures, interrupted=interrupted, confirmed=expected
        )
        assert replace(following, execution=self.execution) == record, "another version or input"
        self.world.confirmed_twice.update(expected)
        steps = following.execution.steps
        for node, step in steps.items():
            assert (step.state is StepState.REUSED) == (node in self.world.accepted)
            assert (step.attempt, step.retries) == (0, 0)
        # Cancelling it at once must not leave a state that can't be continued.
        cancelled = p.cancel(following.execution).execution
        assert p.recover(self.plan, cancelled) == p.Decision(cancelled)
        again = continue_run(
            self.plan, replace(record, execution=cancelled), failures={}, interrupted=set()
        )
        assert again == following
        self.stats["recovery runs"] += 1
        self.stats["reused results"] += len(self.world.accepted)
        self.stats["confirmed by a person"] += len(expected)
        return following.execution


def play_workflow(rng: random.Random, stats: Counter[str]) -> None:
    """Play one workflow, and continue its run until it succeeds or the chain is long enough."""
    plan = p.plan_execution(read_definition(random_document(rng)), TYPES)
    contracts = {
        node: replace(contract, repeatable=rng.random() < 0.7)
        for node, contract in plan.contracts.items()
    }
    plan = replace(plan, contracts=contracts)
    execution, world = p.initial_execution(plan), World()
    for _ in range(LONGEST_CHAIN):
        run = Simulation(plan, execution, world, rng, stats)
        run.play()
        stats["runs"] += 1
        starts = [step.attempt for step in run.execution.steps.values()]
        stats["most starts of a step"] = max(stats["most starts of a step"], *starts)
        if run.execution.run is RunState.SUCCEEDED:
            break
        execution = run.next_run()
    stats["workflows"] += 1


def play(seed: int, share: int, shares: int, runs: int) -> Counter[str]:
    """Play every so many-th workflow of a seed, until there were enough runs."""
    stats: Counter[str] = Counter()
    number = share
    while stats["runs"] < runs:
        try:
            play_workflow(random.Random(f"{seed}/{number}"), stats)  # noqa: S311
        except Exception as error:
            error.add_note(f"Again: --seed {seed} --workflow {number}")
            raise
        number += shares
    return stats


def together(parts: list[Counter[str]]) -> Mapping[str, int]:
    total = sum(parts, Counter[str]())
    total["most starts of a step"] = max(part["most starts of a step"] for part in parts)
    return dict(sorted(total.items()))


def main() -> None:
    options = argparse.ArgumentParser()
    options.add_argument("--runs", type=int, default=100_000)
    options.add_argument("--seed", type=int, default=1)
    options.add_argument("--processes", type=int, default=4)
    options.add_argument("--workflow", type=int, help="only this one, to look at a problem")
    chosen = options.parse_args()
    if chosen.workflow is not None:
        play(chosen.seed, chosen.workflow, 1, 1)
        return
    began, shares = time.monotonic(), chosen.processes
    with ProcessPoolExecutor(shares) as pool:
        each = -(-chosen.runs // shares)
        jobs = [pool.submit(play, chosen.seed, n, shares, each) for n in range(shares)]
        stats = together([job.result() for job in jobs])
    print(f"Seed {chosen.seed}, {shares} processes, {time.monotonic() - began:.0f} s")
    for name, number in stats.items():
        print(f"{number:>12,}  {name}")


if __name__ == "__main__":
    main()
