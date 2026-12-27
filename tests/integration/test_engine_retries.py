"""Retries and deadlines with a real PostgreSQL: T-1 to T-20 of the accepted plan.

The nodes are those of nodes.py, which fail as they are told and count their starts outside
FlowForge. Runs.finish() compares the saved events, attempts and states after each run.
"""

import asyncio
import random
import re
from collections import Counter
from contextlib import suppress
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from engines import (
    ALL_DUE,
    QUEUE,
    Parts,
    Runs,
    chain,
    copy_run,
    expire,
    hide_type,
    node,
    play,
    queued,
    running,
    using,
    workflow,
)
from nodes import Outside, call
from sqlalchemy import TextClause

from flowforge_core.failures import FailureCode
from flowforge_core.states import ExecutionError
from flowforge_engine.config import EngineSettings
from flowforge_engine.dispatcher import WAITING, WAITING_IN_TURN
from flowforge_engine.handlers import BUILTIN_HANDLERS, Handlers
from flowforge_engine.monitoring import Happened
from flowforge_engine.storage import UnusableRunError
from flowforge_engine.worker import Claim, Worker
from flowforge_shared import runs as runs_module
from flowforge_shared.runs import Failure

pytestmark = pytest.mark.usefixtures("nothing_remains", "retries_enabled")

BUSY = Failure(FailureCode.SERVICE_FAILED, "The service said no.", uuid4())
STEP = "SELECT state, attempt, retries, retry_at FROM steps WHERE run_id = :id AND node_id = :node"
ATTEMPTS = """
    SELECT outcome, error_code, final_reason FROM step_attempts
    WHERE run_id = :id AND node_id = :node ORDER BY attempt
"""
RETRIES = "('step_retry_scheduled', 'step_retry_due')"


@pytest.fixture
def handlers(outside: Outside) -> Handlers:
    return {**BUILTIN_HANDLERS, **outside.handlers()}


@pytest.fixture
def parts(runs: Runs, engine_settings: EngineSettings, handlers: Handlers) -> Parts:
    # Nothing in these tests waits for a lease to end.
    settings = engine_settings.model_copy(update={"engine_lease_seconds": 60})
    return Parts(runs.database, settings, handlers)


def one(*starts: str, after: bool = True, kind: str = "call", **retry: Any) -> dict[str, Any]:
    """A workflow whose step "call" does what is said, and then a step "after"."""
    nodes, edges = [call("call", *starts, kind=kind, **retry)], ["start call"]
    if after:
        nodes.append(node("after"))
        edges.append("call after")
    return workflow(*nodes, edges=edges)


async def attempts(runs: Runs, run_id: str, name: str = "call") -> list[tuple[Any, ...]]:
    return await runs.rows(ATTEMPTS, id=UUID(run_id), node=name)


async def step(runs: Runs, run_id: str, name: str = "call") -> tuple[Any, ...]:
    return (await runs.rows(STEP, id=UUID(run_id), node=name))[0]


async def events(runs: Runs, run_id: str, kinds: str = RETRIES) -> list[tuple[Any, ...]]:
    query = f"SELECT type, attempt FROM run_events WHERE run_id = :id AND type IN {kinds}"  # noqa: S608
    return await runs.rows(f"{query} ORDER BY sequence", id=UUID(run_id))


async def until_waiting(runs: Runs, parts: Parts, body: dict[str, Any]) -> tuple[str, Claim]:
    """A run whose step "call" has failed once, and waits. Return the claim that failed, too."""
    run_id = await runs.submit(body, {"kept": True})
    await parts.orchestrator.start_next_run()
    await parts.complete("start")
    claim = await parts.claim()
    assert claim.node == "call"
    await parts.worker._handle(claim)
    assert (await step(runs, run_id))[0] == "waiting"
    return run_id, claim


# T-1


async def test_a_temporary_failure_is_followed_by_a_success(
    runs: Runs, engine_settings: EngineSettings, outside: Outside, handlers: Handlers
) -> None:
    """As a whole: a real engine, Redis, and a delay that passes."""
    run_id = await runs.submit(one("service_failed", max_retries=3, jitter="none"))
    async with running(engine_settings, handlers):
        await runs.wait_for_step(run_id, "call", "waiting")
        shown = await runs.step(run_id, "call")
        due = datetime.fromisoformat(shown["retry_at"])
        assert (shown["attempt"], shown["retries"]) == (1, 1)
        assert shown["last_attempt"]["outcome"] == "retry_scheduled"
        assert shown["last_attempt"]["error"]["code"] == "service_failed"
        assert shown["last_attempt"]["reason"] is None
        delay = due - datetime.fromisoformat(shown["last_attempt"]["finished_at"])
        assert timedelta(seconds=4.99) < delay < timedelta(seconds=5.01)
        assert await runs.finish(run_id) == "succeeded"
    done = await runs.step(run_id, "call")
    assert (done["state"], done["attempt"], done["retries"]) == ("succeeded", 2, 1)
    assert done["retry_at"] is None
    late = datetime.fromisoformat(done["last_attempt"]["started_at"]) - due
    assert timedelta(0) <= late < timedelta(seconds=1)
    assert await attempts(runs, run_id) == [
        ("retry_scheduled", "service_failed", None),
        ("succeeded", None, None),
    ]
    assert (await runs.outputs(run_id))["after"] == {"start": 2}
    assert outside.of(run_id, "call") == 2
    assert await events(runs, run_id) == [("step_retry_scheduled", 1), ("step_retry_due", 1)]
    assert (await runs.steps(run_id))["after"] == ("succeeded", 1)


# T-2


async def test_a_permanent_failure_ends_the_run_in_spite_of_a_policy(
    runs: Runs, parts: Parts
) -> None:
    """Whatever was waiting, ready or pending beside it ends too."""
    body = workflow(
        call("a", "service_failed", max_retries=5),
        call("b", "authentication_failed", max_retries=5),
        call("c"),
        node("after"),
        edges=["start a", "start b", "start c", "a after"],
    )
    run_id = await runs.submit(body)
    await parts.orchestrator.start_next_run()
    await parts.complete("start", "a", "b")
    assert await runs.finish(run_id) == "failed"
    assert await attempts(runs, run_id, "b") == [("failed", "authentication_failed", "permanent")]
    states = {name: state for name, (state, _) in (await runs.steps(run_id)).items()}
    assert states == {
        "start": "succeeded", "a": "cancelled", "b": "failed", "c": "cancelled",
        "after": "cancelled",
    }  # fmt: skip
    assert (await step(runs, run_id, "a"))[3] is None
    shown = await runs.read(run_id)
    assert (shown["error_code"], shown["deadline_at"]) == (None, None)


# T-3


async def test_the_retries_are_used_up(runs: Runs, parts: Parts, outside: Outside) -> None:
    run_id = await runs.submit(one(*["rate_limited"] * 9, max_retries=2))
    assert await play(runs, parts, run_id) == "failed"
    assert await attempts(runs, run_id) == [
        ("retry_scheduled", "rate_limited", None),
        ("retry_scheduled", "rate_limited", None),
        ("failed", "rate_limited", "retries_exhausted"),
    ]
    assert outside.of(run_id, "call") == 3
    assert (await step(runs, run_id))[:3] == ("failed", 3, 2)
    assert (await runs.step(run_id, "call"))["last_attempt"]["reason"] == "retries_exhausted"
    assert parts.storage.monitor.counts[Happened.RETRY_SCHEDULED, "rate_limited"] == 2
    assert parts.storage.monitor.total(Happened.RETRY_DUE) == 2


# T-5, with processes in test_distributed_retries.py


async def test_lost_attempts_and_failures_have_limits_of_their_own(
    runs: Runs, parts: Parts, outside: Outside
) -> None:
    """In turn: three losses end the step, however many retries are left, and none was used up."""
    run_id = await runs.submit(one(*["service_failed"] * 20, max_retries=10))
    await parts.orchestrator.start_next_run()
    await parts.complete("start")
    for _ in range(2):
        await parts.worker._handle(await parts.claim())
        await runs.rows(ALL_DUE)
        assert not await parts.orchestrator.wake_due_steps()
        await parts.claim()
        await expire(runs)
        assert await parts.orchestrator.end_next_lost_attempt()
        # A lost attempt is repeated at once, and isn't a retry.
        assert (await step(runs, run_id))[3] is None
    assert (await step(runs, run_id))[:3] == ("ready", 4, 2)
    await parts.claim()
    await expire(runs)
    await parts.orchestrator.end_next_lost_attempt()
    assert await runs.finish(run_id) == "failed"
    ends = [(outcome, reason) for outcome, _, reason in await attempts(runs, run_id)]
    assert ends == [
        ("retry_scheduled", None), ("lost", None), ("retry_scheduled", None), ("lost", None),
        ("failed", "losses_exhausted"),
    ]  # fmt: skip
    assert outside.of(run_id, "call") == 2


async def test_most_starts_of_a_step(runs: Runs, parts: Parts) -> None:
    """Every retry and every loss that is allowed: max_retries + 3, and not one more."""
    run_id = await runs.submit(one(*["service_failed"] * 20, max_retries=2))
    await parts.orchestrator.start_next_run()
    await parts.complete("start")
    for lost in (True, False, True, False, True):
        claim = await parts.claim()
        if lost:
            await expire(runs)
            await parts.orchestrator.end_next_lost_attempt()
        else:
            await parts.worker._handle(claim)
            await runs.rows(ALL_DUE)
            await parts.orchestrator.wake_due_steps()
    assert await runs.finish(run_id) == "failed"
    assert (await step(runs, run_id))[:3] == ("failed", 5, 2)


# T-6, with processes in test_distributed_retries.py


@pytest.mark.parametrize("code", ["service_failed", "dependency_unavailable"])
async def test_a_node_with_effects_is_not_tried_again_when_it_may_have_had_them(
    runs: Runs, parts: Parts, outside: Outside, code: str
) -> None:
    """Whether the service wasn't reached at all is the only thing that makes a difference."""
    run_id = await runs.submit(one(code, kind="charge", max_retries=3))
    state = await play(runs, parts, run_id)
    if code == "dependency_unavailable":
        assert (state, outside.of(run_id, "call")) == ("succeeded", 2)
    else:
        assert (state, outside.of(run_id, "call")) == ("failed", 1)
        assert await attempts(runs, run_id) == [("failed", code, "outcome_unknown")]


# T-7


async def test_the_same_failure_is_reported_twice(
    runs: Runs, parts: Parts, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The answer to the first commit got lost, so the worker reports again."""
    record = Worker.record
    calls = 0

    async def lose_the_answer(self: Any, claim: Any, outputs: Any, failure: Any) -> None:
        nonlocal calls
        await record(self, claim, outputs, failure)
        if claim.node == "call":
            calls += 1
            if calls == 1:
                raise ConnectionResetError

    monkeypatch.setattr(Worker, "record", lose_the_answer)
    run_id, claim = await until_waiting(runs, parts, one("service_failed", max_retries=1))
    assert calls == 2
    before = await step(runs, run_id)
    assert before[1:3] == (1, 1)
    # Also much later, and although no retry would be left for a second failure.
    await parts.worker.record(claim, {}, BUSY)
    assert await step(runs, run_id) == before
    assert await events(runs, run_id) == [("step_retry_scheduled", 1)]
    assert await attempts(runs, run_id) == [("retry_scheduled", "service_failed", None)]
    await runs.rows(ALL_DUE)
    await parts.orchestrator.wake_due_steps()
    await parts.worker.record(claim, {}, BUSY)  # And when it is ready again.
    second = await parts.claim()
    await parts.worker.record(claim, {}, BUSY)  # And during the next attempt.
    await parts.worker._handle(second)
    assert await play(runs, parts, run_id) == "succeeded"
    assert len(await attempts(runs, run_id)) == 2


# T-8


async def test_two_orchestrators_wake_the_same_steps(
    runs: Runs, engine_settings: EngineSettings, handlers: Handlers, outside: Outside
) -> None:
    several = [Parts(runs.database, engine_settings, handlers) for _ in range(2)]
    names = [f"c{number}" for number in range(8)]
    nodes = [call(name, "service_failed", max_retries=1) for name in names]
    body = workflow(*nodes, edges=[f"start {name}" for name in names])
    ids = [await runs.submit(body) for _ in range(5)]
    while await several[0].orchestrator.start_next_run():
        pass
    while claim := await several[0].next_claim():
        await several[0].worker._handle(claim)
    await runs.rows(ALL_DUE)

    async def wake(parts: Parts) -> None:
        for _ in range(20):
            await parts.orchestrator.wake_due_steps()
            await parts.orchestrator.continue_next_overdue_run()

    await asyncio.gather(*map(wake, several))
    count = "SELECT count(*), count(DISTINCT (run_id, node_id)) FROM run_events WHERE type = :type"
    assert await runs.rows(count, type="step_retry_due") == [(40, 40)]
    assert sum(parts.storage.monitor.total(Happened.RETRY_DUE) for parts in several) == 40
    while claim := await several[1].next_claim():
        await several[1].worker._handle(claim)
    for run_id in ids:
        assert await runs.finish(run_id) == "succeeded"
    assert set(outside.starts.values()) == {2}


# T-9


async def test_a_late_result_while_the_step_waits(runs: Runs, parts: Parts) -> None:
    """The worker of attempt 1 was cut off and comes back while the step waits after attempt 2."""
    run_id = await runs.submit(one("service_failed", max_retries=3))
    await parts.orchestrator.start_next_run()
    await parts.complete("start")
    lost = await parts.claim()
    await expire(runs)
    await parts.orchestrator.end_next_lost_attempt()
    failed = await parts.claim()
    await parts.worker._handle(failed)
    before = await step(runs, run_id)
    assert before[:3] == ("waiting", 2, 1)
    await parts.worker.record(lost, {"main": "late"}, None)
    await parts.worker.record(lost, {}, BUSY)
    assert await step(runs, run_id) == before
    assert set(await runs.outputs(run_id)) == {"start"}
    # Something else about the attempt that has ended is a contradiction, and changes nothing.
    with pytest.raises(ExecutionError, match="attempt 2"):
        await parts.worker.record(failed, {"main": "other"}, None)
    assert await step(runs, run_id) == before
    assert await play(runs, parts, run_id) == "succeeded"
    assert (await runs.outputs(run_id))["call"] == {"start": 2}


# T-10


async def test_a_waiting_run_is_cancelled(runs: Runs, parts: Parts, outside: Outside) -> None:
    """Without orchestrator and worker, and also if this release can't read the workflow."""
    run_id, claim = await until_waiting(runs, parts, one("service_failed", max_retries=3))
    assert await runs.rows("SELECT parked FROM runs") == [(True,)]
    await hide_type(runs, run_id, "replace(definition::text, 'test.call', 'test.gone')")
    cancelled = await runs.api.post(f"/runs/{run_id}/cancel")
    assert (cancelled.status_code, cancelled.json()["state"]) == (200, "cancelled")
    assert await step(runs, run_id) == ("cancelled", 1, 1, None)
    assert await runs.rows("SELECT parked FROM runs") == [(False,)]
    await hide_type(runs, run_id, "replace(definition::text, 'test.gone', 'test.call')")
    assert not await parts.orchestrator.work()
    assert await parts.next_claim() is None
    await parts.worker.record(claim, {}, BUSY)  # A repeated report doesn't bring it back.
    assert await runs.finish(run_id) == "cancelled"
    assert await attempts(runs, run_id) == [("retry_scheduled", "service_failed", None)]
    assert outside.of(run_id, "call") == 1


@pytest.mark.parametrize("lead", [-0.004, -0.002, 0, 0.002, 0.004])
async def test_a_run_is_cancelled_while_its_step_is_woken(
    runs: Runs, parts: Parts, lead: float
) -> None:
    """One of them waits for the other, and both orders end the same way."""
    run_id, _ = await until_waiting(runs, parts, one("service_failed", max_retries=3))
    await runs.rows(ALL_DUE)

    async def cancel() -> int:
        await asyncio.sleep(max(0, -lead))
        return (await runs.api.post(f"/runs/{run_id}/cancel")).status_code

    async def wake() -> None:
        await asyncio.sleep(max(0, lead))
        await parts.orchestrator.wake_due_steps()
        await parts.orchestrator.continue_next_overdue_run()

    status, _ = await asyncio.gather(cancel(), wake())
    assert status == 200
    assert await runs.finish(run_id) == "cancelled"
    assert await parts.next_claim() is None


# T-17: each field of a policy. Everything it refuses is tested in test_workflows.py.


@pytest.mark.parametrize(
    ("retry", "delays"),
    [
        ({"jitter": "none"}, [5, 10, 20]),
        ({"jitter": "none", "initial_delay_seconds": 1}, [1, 2, 4]),
        ({"jitter": "none", "multiplier": 10}, [5, 50, 300]),
        ({"jitter": "none", "max_delay_seconds": 7}, [5, 7, 7]),
        ({"jitter": "full"}, None),
        ({}, None),
    ],
)
async def test_the_delays_of_a_policy(
    runs: Runs, parts: Parts, retry: dict[str, Any], delays: list[int] | None
) -> None:
    run_id = await runs.submit(one(*["service_failed"] * 3, max_retries=3, **retry))
    await parts.orchestrator.start_next_run()
    await parts.complete("start")
    found = []
    for _ in range(3):
        await parts.worker._handle(await parts.claim())
        ((delay,),) = await runs.rows(
            "SELECT extract(epoch FROM retry_at - finished_at)::float FROM steps "
            "JOIN step_attempts USING (run_id, node_id, attempt) WHERE state = 'waiting'"
        )
        found.append(delay)
        await runs.rows(ALL_DUE)
        await parts.orchestrator.wake_due_steps()
    if delays:
        assert found == pytest.approx(delays, abs=0.01)
    else:  # At least the first second, and at most what it would be without jitter.
        assert all(0 < delay <= most + 0.01 for delay, most in zip(found, [5, 10, 20], strict=True))
        assert found != pytest.approx([5, 10, 20], abs=0.01)
    assert await play(runs, parts, run_id) == "succeeded"


@pytest.mark.parametrize(
    ("codes", "outcome"),
    [
        (["rate_limited"], ("failed", "service_failed", "not_in_policy")),
        (["service_failed"], ("retry_scheduled", "service_failed", None)),
    ],
)
async def test_only_the_codes_of_a_policy(
    runs: Runs, parts: Parts, codes: list[str], outcome: tuple[Any, ...]
) -> None:
    run_id = await runs.submit(one("service_failed", max_retries=3, on=codes))
    await play(runs, parts, run_id)
    assert (await attempts(runs, run_id))[0] == outcome


async def test_the_time_of_a_policy_is_over(runs: Runs, parts: Parts) -> None:
    """It counts from the first attempt, by the clock of PostgreSQL."""
    policy: dict[str, Any] = {"max_retries": 9, "jitter": "none", "give_up_after_seconds": 60}
    run_id, _ = await until_waiting(runs, parts, one(*["service_failed"] * 9, **policy))
    await runs.rows(ALL_DUE)
    await parts.orchestrator.wake_due_steps()
    earlier = (
        "UPDATE step_attempts SET started_at = started_at - interval '{} s' "
        "WHERE attempt = 1 AND node_id = 'call'"
    )
    await runs.rows(earlier.format(57))
    await parts.worker._handle(await parts.claim())
    # The next delay would be 10 seconds. It is cut, so that the last retry comes just in time.
    ((left,),) = await runs.rows(
        "SELECT extract(epoch FROM retry_at - now())::float FROM steps WHERE state = 'waiting'"
    )
    assert 0 < left < 3
    await runs.rows(ALL_DUE)
    await parts.orchestrator.wake_due_steps()
    await runs.rows(earlier.format(3))
    await parts.worker._handle(await parts.claim())
    assert await runs.finish(run_id) == "failed"
    assert (await step(runs, run_id))[:3] == ("failed", 3, 2)
    assert (await attempts(runs, run_id))[-1] == ("failed", "service_failed", "time_exhausted")


async def test_no_policy_means_no_retry(runs: Runs, parts: Parts) -> None:
    run_id = await runs.submit(one("service_failed"))
    assert await play(runs, parts, run_id) == "failed"
    assert await attempts(runs, run_id) == [("failed", "service_failed", "not_in_policy")]


# T-19


HOUR = {"schema_version": 2, "limits": {"deadline_seconds": 3600}}
LONG_AGO = "UPDATE runs SET deadline_at = now() - interval '1 s'"


@pytest.mark.parametrize("what", ["waiting", "ready", "in progress"])
@pytest.mark.parametrize("known", [True, False], ids=["known", "unknown type"])
async def test_the_deadline_passes(
    runs: Runs, parts: Parts, what: str, outside: Outside, *, known: bool
) -> None:
    body = one("service_failed", max_retries=3) | HOUR
    run_id, claim = await until_waiting(runs, parts, body)
    ((seconds,),) = await runs.rows(
        "SELECT extract(epoch FROM deadline_at - started_at)::float FROM runs"
    )
    assert seconds == 3600
    if what != "waiting":
        await runs.rows(ALL_DUE)
        await parts.orchestrator.wake_due_steps()
    if what == "in progress":
        claim = await parts.claim()
    assert not await parts.orchestrator.expire_next_run()
    if not known:
        await hide_type(runs, run_id, "replace(definition::text, 'test.call', 'test.gone')")
    await runs.rows(ALL_DUE)
    await runs.rows(LONG_AGO)
    # Both are due now, and the deadline wins, whoever looks first.
    assert not await parts.orchestrator.wake_due_steps()
    assert (await step(runs, run_id))[0] != "ready" or what == "ready"
    assert await parts.orchestrator.expire_next_run()
    assert not await parts.orchestrator.expire_next_run()
    shown = await runs.read(run_id)
    assert (shown["state"], shown["error_code"]) == ("failed", "deadline_exceeded")
    assert shown["finished_at"] > shown["deadline_at"]
    states = {name: state for name, (state, _) in (await runs.steps(run_id)).items()}
    assert states == {"start": "succeeded", "call": "cancelled", "after": "cancelled"}
    ends = [outcome for outcome, _, _ in await attempts(runs, run_id)]
    assert ends == ["retry_scheduled", *(["cancelled"] if what == "in progress" else [])]
    before = outside.of(run_id, "call")
    late = ({"main": "late"}, None) if what == "in progress" else ({}, BUSY)
    await parts.worker.record(claim, *late)
    assert await parts.next_claim() is None
    if not known:
        await hide_type(runs, run_id, "replace(definition::text, 'test.gone', 'test.call')")
    assert await runs.finish(run_id) == "failed"
    assert outside.of(run_id, "call") == before
    assert set(await runs.outputs(run_id)) == {"start"}


async def test_a_deadline_passes_while_no_orchestrator_is_active(
    runs: Runs, engine_settings: EngineSettings, handlers: Handlers, outside: Outside
) -> None:
    """The next one ends the run first, although a retry is due as well."""
    body = one(*["service_failed"] * 2, max_retries=3) | HOUR | {"limits": {"deadline_seconds": 2}}
    async with running(engine_settings, handlers):
        run_id = await runs.submit(body)
        await runs.wait_for_step(run_id, "call", "waiting")
    await runs.rows(
        "UPDATE steps SET retry_at = started_at + interval '1 s' FROM runs "
        "WHERE steps.state = 'waiting'"
    )
    await asyncio.sleep(2)
    assert (await runs.read(run_id))["state"] == "running"
    async with running(engine_settings, handlers):
        assert await runs.finish(run_id) == "failed"
    assert (await runs.read(run_id))["error_code"] == "deadline_exceeded"
    assert outside.of(run_id, "call") == 1


async def test_a_step_that_hangs_does_not_outlive_the_deadline(
    runs: Runs, engine_settings: EngineSettings, handlers: Handlers
) -> None:
    slow = call("call", seconds=3)
    body = workflow(slow, edges=["start call"], limits={"deadline_seconds": 1})
    async with running(engine_settings, handlers):
        run_id = await runs.submit(body)
        assert await runs.finish(run_id) == "failed"
    shown = await runs.read(run_id)
    late = datetime.fromisoformat(shown["finished_at"]) - datetime.fromisoformat(
        shown["deadline_at"]
    )
    assert timedelta(0) <= late < timedelta(seconds=1)


async def test_a_run_that_ends_in_time_keeps_its_result(runs: Runs, parts: Parts) -> None:
    run_id = await runs.submit(one() | HOUR)
    assert await play(runs, parts, run_id) == "succeeded"
    await runs.rows(LONG_AGO)
    assert not await parts.orchestrator.expire_next_run()
    assert (await runs.read(run_id))["state"] == "succeeded"


async def test_a_run_that_cannot_even_be_ended_does_not_stop_the_others(
    runs: Runs, parts: Parts, monkeypatch: pytest.MonkeyPatch
) -> None:
    body = one() | HOUR
    broken, other = [await runs.submit(body) for _ in range(2)]
    while await parts.orchestrator.start_next_run():
        pass
    await runs.rows(LONG_AGO)
    await runs.rows(
        "UPDATE runs SET deadline_at = deadline_at - interval '1 h' WHERE id = :id", id=UUID(broken)
    )
    expire_really = runs_module.expire_run

    async def fail_once(session: Any, run_id: UUID) -> bool:
        if run_id == UUID(broken):
            raise ValueError("a state of a newer release")
        return await expire_really(session, run_id)

    monkeypatch.setattr("flowforge_engine.orchestrator.expire_run", fail_once)
    with pytest.raises(UnusableRunError):
        await parts.orchestrator.expire_next_run()
    assert await parts.orchestrator.expire_next_run()
    assert not await parts.orchestrator.expire_next_run()
    assert (await runs.read(other))["error_code"] == "deadline_exceeded"
    assert (await runs.read(broken))["state"] == "running"


# T-21, with processes in test_distributed_retries.py. Lost attempts have the same rules, which
# test_engine_contention.py explains.


@pytest.fixture
def patient(runs: Runs, engine_settings: EngineSettings, handlers: Handlers) -> Parts:
    """It queues for 6 seconds, which is long enough on any machine."""
    settings = engine_settings.model_copy(update={"database_timeout_seconds": 60})
    return Parts(runs.database, settings, handlers)


@pytest.fixture
def impatient(runs: Runs, engine_settings: EngineSettings, handlers: Handlers) -> Parts:
    """It queues for 0.2 seconds, and then for 0.5."""
    settings = engine_settings.model_copy(update={"database_timeout_seconds": 2})
    return Parts(runs.database, settings, handlers)


async def find_due_work(runs: Runs, parts: Parts, what: str) -> tuple[str, tuple[Any, ...]]:
    """Something is due in a run that others use, and the search has just skipped it."""
    run_id, _ = await until_waiting(runs, parts, one("service_failed", max_retries=1) | HOUR)
    before = await step(runs, run_id)
    if what == "a retry":
        await runs.rows(ALL_DUE)
    else:
        await runs.rows("UPDATE runs SET deadline_at = now()")
    async with using(runs, run_id):
        await asyncio.wait_for(parts.orchestrator.work(), 5)  # Nobody waits here.
    assert (await step(runs, run_id))[:3] == before[:3]
    return run_id, ("ready", 1, 1, None) if what == "a retry" else ("cancelled", 1, 1, None)


@pytest.mark.parametrize("what", ["a retry", "a deadline"])
async def test_due_work_queues_for_a_run_that_others_use(
    runs: Runs, patient: Parts, what: str
) -> None:
    run_id, expected = await find_due_work(runs, patient, what)
    assert not await patient.orchestrator.work()  # It isn't found again, although nobody uses it.
    async with using(runs, run_id):
        waiting = await queued(runs, patient.orchestrator.recover())
    assert await waiting
    assert await step(runs, run_id) == expected
    assert not await patient.orchestrator.recover()
    end = "succeeded" if what == "a retry" else "failed"
    assert await play(runs, patient, run_id) == end


@pytest.mark.parametrize("what", ["a retry", "a deadline"])
async def test_the_queue_for_due_work_has_a_limit(runs: Runs, impatient: Parts, what: str) -> None:
    """Afterwards it is somebody else's turn, and nothing is forgotten."""
    run_id, expected = await find_due_work(runs, impatient, what)
    async with using(runs, run_id):
        for number in (1, 2, 3):
            assert await (await queued(runs, impatient.orchestrator.recover()))
            assert await runs.rows(QUEUE) == [(0,)]
            assert impatient.storage.monitor.total(Happened.DUE_POSTPONED) == number
    assert impatient.storage.aside == []
    assert await impatient.orchestrator.recover()
    assert await step(runs, run_id) == expected


async def test_a_longer_queue_for_due_work_the_second_time(runs: Runs, impatient: Parts) -> None:
    """Whoever begins to wait gets the run after 0.35 seconds, which is between both limits."""
    run_id, expected = await find_due_work(runs, impatient, "a retry")

    async def try_for_a_while() -> None:
        async with using(runs, run_id):
            waiting = await queued(runs, impatient.orchestrator.recover())
            await asyncio.wait([waiting], timeout=0.35)
        await waiting

    await try_for_a_while()
    assert (await step(runs, run_id))[0] == "waiting"
    await try_for_a_while()
    assert await step(runs, run_id) == expected


async def test_a_run_that_stays_locked_does_not_hold_up_other_retries(
    runs: Runs, impatient: Parts
) -> None:
    (stuck, _), (other, _) = [
        await until_waiting(runs, impatient, one("service_failed", max_retries=1)) for _ in "ab"
    ]
    await runs.rows(ALL_DUE)
    async with using(runs, stuck):
        async with using(runs, other):
            await impatient.orchestrator.wake_due_steps()
        turns = 0
        while (await step(runs, other))[0] == "waiting":
            assert await impatient.orchestrator.recover()
            turns += 1
        assert turns <= 2
    assert await impatient.orchestrator.recover()
    assert (await step(runs, stuck))[0] == "ready"


async def test_very_many_due_steps_of_a_run_that_others_use(runs: Runs, patient: Parts) -> None:
    """A hundred at a time, so that others get the run in between."""
    names = [f"c{number:03}" for number in range(250)]
    nodes = [call(name, "service_failed", max_retries=1) for name in names]
    run_id = await runs.submit(workflow(*nodes, edges=[f"start {name}" for name in names]))
    await patient.orchestrator.start_next_run()
    for _ in range(251):
        await patient.worker._handle(await patient.claim())
    await runs.rows(ALL_DUE)
    async with using(runs, run_id):
        await patient.orchestrator.wake_due_steps()
    ready = "SELECT count(*) FROM steps WHERE state = 'ready'"
    woken = [
        (await runs.rows(ready))[0][0] for _ in range(3) if await patient.orchestrator.recover()
    ]
    assert woken == [100, 200, 250]
    assert not await patient.orchestrator.recover()


# T-20 and parked runs


async def test_what_is_shown_of_a_waiting_step(runs: Runs, parts: Parts) -> None:
    """Waiting for a retry isn't waiting for a worker, and both have a number of their own."""
    run_id, _ = await until_waiting(
        runs, parts, one("rate_limited", max_retries=3, jitter="none") | HOUR
    )
    others = [await runs.submit(one()) for _ in range(2)]
    while await parts.orchestrator.start_next_run():
        pass
    shown = (await runs.api.get("/operations")).json()
    assert shown["runs"] == {"pending": 0, "running": 3, "parked": 1}
    steps = shown["steps"]
    assert (steps["waiting"], steps["waiting_for_retry"], steps["active_leases"]) == (2, 1, 0)
    ((due, deadline),) = await runs.rows(
        "SELECT retry_at, deadline_at FROM steps JOIN runs ON id = run_id WHERE retry_at > now()"
    )
    run = await runs.read(run_id)
    assert datetime.fromisoformat(run["deadline_at"]) == deadline
    assert run["step_counts"] == {"pending": 1, "succeeded": 1, "waiting": 1}
    listed = (await runs.api.get("/runs")).json()["items"]
    assert [item["deadline_at"] is None for item in listed] == [True, True, False]
    (waiting,) = (
        item
        for item in (await runs.api.get(f"/runs/{run_id}/steps")).json()["items"]
        if item["state"] == "waiting"
    )
    assert (waiting["node_id"], waiting["attempt"], waiting["retries"]) == ("call", 1, 1)
    assert datetime.fromisoformat(waiting["retry_at"]) == due
    detail = await runs.step(run_id, "call")
    assert detail["attempts"] == [waiting["last_attempt"]]
    assert waiting["last_attempt"]["outcome"] == "retry_scheduled"
    events = (await runs.api.get(f"/runs/{run_id}/events")).json()["items"]
    assert (events[-1]["type"], events[-1]["attempt"]) == ("step_retry_scheduled", 1)
    for other in others:
        assert await play(runs, parts, other) == "succeeded"


async def test_waiting_runs_do_not_keep_others_from_starting(
    runs: Runs, engine_settings: EngineSettings, handlers: Handlers
) -> None:
    settings = engine_settings.model_copy(update={"engine_max_active_runs": 3})
    parts = Parts(runs.database, settings, handlers)
    waiting = [await runs.submit(one("service_failed", max_retries=3)) for _ in range(7)]
    for _ in waiting:
        assert await parts.orchestrator.start_next_run()
        while claim := await parts.next_claim():
            await parts.worker._handle(claim)
    assert await runs.rows("SELECT parked, count(*) FROM runs GROUP BY 1") == [(True, 7)]
    others = [await runs.submit(chain(1)) for _ in range(4)]
    for _ in range(3):
        assert await parts.orchestrator.start_next_run()
    assert not await parts.orchestrator.start_next_run()  # The limit still counts the others.
    # Woken runs count again, so they wait for a place like new ones.
    await runs.rows(ALL_DUE)
    await parts.orchestrator.wake_due_steps()
    assert await runs.rows("SELECT count(*) FROM runs WHERE NOT parked") == [(4,)]
    for run_id in (*waiting, *others):
        assert await play(runs, parts, run_id) == "succeeded"


async def test_a_run_is_parked_only_while_nothing_else_can_be_done(
    runs: Runs, parts: Parts
) -> None:
    body = workflow(
        call("a", "service_failed", max_retries=3),
        call("b", "service_failed", max_retries=3, jitter="none"),
        node("c"),
        edges=["start a", "start b", "b c"],
    )
    run_id = await runs.submit(body)
    parked = "SELECT parked FROM runs"
    await parts.orchestrator.start_next_run()
    await parts.complete("start", "a")
    assert await runs.rows(parked) == [(False,)]  # b is ready.
    claim = await parts.claim()
    assert await runs.rows(parked) == [(False,)]  # b is running.
    await parts.worker._handle(claim)
    assert await runs.rows(parked) == [(True,)]
    await runs.rows(f"{ALL_DUE} AND node_id = 'a'")
    await parts.orchestrator.wake_due_steps()
    assert await runs.rows(parked) == [(False,)]
    await parts.complete("a")
    assert await runs.rows(parked) == [(True,)]  # c depends on b.
    assert await play(runs, parts, run_id) == "succeeded"


async def test_a_wrong_flag_is_corrected_after_a_start(
    runs: Runs,
    engine_settings: EngineSettings,
    handlers: Handlers,
    parts: Parts,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Nothing in FlowForge causes it. But a run that is wrongly parked would wait forever."""
    waits, _ = await until_waiting(runs, parts, one("service_failed", max_retries=3))
    others = {}
    for what in ("ready", "in progress"):
        others[what] = await runs.submit(one())
        await parts.orchestrator.start_next_run()
        await parts.complete("start")
    running_claim = await parts.claim()
    await runs.rows("UPDATE runs SET parked = NOT parked")
    assert await parts.next_claim() is None
    fresh = Parts(runs.database, engine_settings, handlers)
    await fresh.orchestrator.check_next_run()
    assert caplog.text.count("The run was wrongly parked or active") == 3
    parked = dict(await runs.rows("SELECT id::text, parked FROM runs"))
    assert parked == {waits: True, **dict.fromkeys(others.values(), False)}
    while await fresh.orchestrator.check_next_run():
        pass
    assert caplog.text.count("The run was wrongly parked or active") == 3
    await parts.worker._handle(running_claim)
    for run_id in (waits, *others.values()):
        assert await play(runs, parts, run_id) == "succeeded"


async def test_parked_runs_are_not_checked_one_by_one_after_a_start(
    runs: Runs,
    engine_settings: EngineSettings,
    parts: Parts,
    handlers: Handlers,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level("INFO")
    await until_waiting(runs, parts, one("service_failed", max_retries=3))
    fresh = Parts(runs.database, engine_settings, handlers)
    assert not await fresh.orchestrator.check_next_run()
    assert "Unfinished runs checked" in caplog.text


# Waking


async def test_nothing_is_woken_too_early(runs: Runs, parts: Parts) -> None:
    await until_waiting(runs, parts, one("service_failed", max_retries=3, jitter="none"))
    await runs.rows("UPDATE steps SET dispatched_at = now()")  # As if Redis was in use.
    assert not await parts.orchestrator.wake_due_steps()
    assert await runs.rows("SELECT count(*) FROM steps WHERE state = 'ready'") == [(0,)]
    await runs.rows(ALL_DUE)
    parts.storage.dispatch.clear()
    await parts.orchestrator.wake_due_steps()
    (state,) = await runs.rows(
        "SELECT state, retry_at, dispatched_at, ready_at > now() - interval '5 s' FROM steps "
        "WHERE node_id = 'call'"
    )
    assert state == ("ready", None, None, True)
    assert parts.storage.dispatch.is_set()


async def test_a_run_beyond_its_deadline_takes_no_place_of_others(
    runs: Runs, parts: Parts, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its steps have waited longest, but it is about to end."""
    monkeypatch.setattr("flowforge_engine.orchestrator.MAX_WOKEN_TOGETHER", 1)
    late, _ = await until_waiting(runs, parts, one("service_failed", max_retries=1) | HOUR)
    await runs.rows(f"{LONG_AGO} WHERE deadline_at IS NOT NULL")
    await runs.rows("UPDATE steps SET retry_at = now() - interval '1 h' WHERE state = 'waiting'")
    other, _ = await until_waiting(runs, parts, one("service_failed", max_retries=1))
    await runs.rows("UPDATE steps SET retry_at = now() WHERE retry_at > now()")
    await parts.orchestrator.wake_due_steps()
    assert [(await step(runs, run_id))[0] for run_id in (late, other)] == ["waiting", "ready"]


async def test_many_steps_are_woken_in_several_transactions(
    runs: Runs, parts: Parts, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The oldest ones first, and the events of each run without a gap."""
    monkeypatch.setattr("flowforge_engine.orchestrator.MAX_WOKEN_TOGETHER", 4)
    names = [f"c{number}" for number in range(6)]
    nodes = [call(name, "service_failed", max_retries=1) for name in names]
    body = workflow(*nodes, edges=[f"start {name}" for name in names])
    ids = [await runs.submit(body) for _ in range(2)]
    while await parts.orchestrator.start_next_run():
        pass
    while claim := await parts.next_claim():
        await parts.worker._handle(claim)
    await runs.rows(
        "UPDATE steps SET retry_at = now() - make_interval(secs => (hashtext(run_id::text || "
        "node_id) % 1000)::int + 1000) WHERE state = 'waiting'"
    )
    order = "SELECT run_id, node_id FROM steps WHERE state = 'waiting' ORDER BY retry_at"
    due = await runs.rows(order)
    for number in (4, 8, 12):
        more = await parts.orchestrator.wake_due_steps()
        assert more
        ready = await runs.rows("SELECT run_id, node_id FROM steps WHERE state = 'ready'")
        assert set(ready) == set(due[:number])
    assert not await parts.orchestrator.wake_due_steps()
    for run_id in ids:
        assert await play(runs, parts, run_id) == "succeeded"


async def test_a_run_that_was_set_aside_does_not_block_the_others(runs: Runs, parts: Parts) -> None:
    first, _ = await until_waiting(runs, parts, one("service_failed", max_retries=3))
    second, _ = await until_waiting(runs, parts, one("service_failed", max_retries=3))
    await runs.rows(ALL_DUE)
    parts.storage.set_aside(UUID(first))
    await parts.orchestrator.wake_due_steps()
    assert (await step(runs, first))[0] == "waiting"
    assert (await step(runs, second))[0] == "ready"


# Everything together, in any order


@pytest.mark.parametrize("seed", range(6))
async def test_random_runs(runs: Runs, parts: Parts, seed: int, outside: Outside) -> None:
    """Failures, losses, waking, deadlines and cancellations. Runs.finish() checks each run."""
    rng = random.Random(seed)  # noqa: S311 - not a secret
    codes = ["service_failed", "rate_limited", "dependency_unavailable", "authentication_failed"]
    weights = [6, 3, 3, 1]
    ids = []
    for _ in range(6):
        nodes, edges = [], []
        for number in range(6):
            starts = rng.choices(codes, weights, k=rng.choice([0, 0, 1, 2, 4]))
            retry: dict[str, Any] = {}
            if rng.random() < 0.8:
                retry["max_retries"] = rng.randint(1, 4)
            nodes.append(call(f"c{number}", *starts, **retry))
            before = [f"c{n}" for n in range(number)]
            edges.append(f"{rng.choice(['start', *before])} c{number}")
        limits = {"deadline_seconds": 3600} if rng.random() < 0.5 else {}
        ids.append(await runs.submit(workflow(*nodes, edges=edges, limits=limits)))
    claims: list[Claim] = []
    async with asyncio.timeout(60):
        while not all([await runs.has_ended(run_id) for run_id in ids]):
            luck = rng.random()
            if luck < 0.03:
                await runs.api.post(f"/runs/{rng.choice(ids)}/cancel")
            elif luck < 0.05:
                late = "UPDATE runs SET deadline_at = now() WHERE id = :id AND deadline_at > now()"
                await runs.rows(late, id=UUID(rng.choice(ids)))
            elif luck < 0.35:
                await runs.rows(f"{ALL_DUE} AND random() < 0.5")
                await parts.orchestrator.work()
            elif luck < 0.45 and claims:
                claims.pop(rng.randrange(len(claims)))  # Its worker disappears.
                await expire(runs)
                claims.clear()
                while await parts.orchestrator.end_next_lost_attempt():
                    pass
            elif luck < 0.7 and claims:
                claim = claims.pop(rng.randrange(len(claims)))
                await parts.worker._handle(claim)
                if rng.random() < 0.3:
                    with suppress(ExecutionError):
                        await parts.worker.record(claim, {}, BUSY)
            elif following := await parts.next_claim():
                claims.append(following)
    states = Counter([await runs.finish(run_id) for run_id in ids])
    assert states.total() == 6
    most = "SELECT max(attempt - retries), max(retries) FROM steps"
    ((lost, retried),) = await runs.rows(most)
    assert lost <= 3
    assert retried <= 4


@pytest.mark.parametrize(("search", "most"), [(WAITING, 2000), (WAITING_IN_TURN, 5000)])
async def test_choosing_what_to_send_after_very_many_were_woken(
    runs: Runs, engine_settings: EngineSettings, handlers: Handlers, search: TextClause, most: int
) -> None:
    """PostgreSQL still believes that hardly any step is ready. That must not matter."""
    settings = engine_settings.model_copy(update={"engine_max_active_runs": 2000})
    parts = Parts(runs.database, settings, handlers)
    run_id, _ = await until_waiting(runs, parts, one("service_failed", max_retries=1))
    await copy_run(runs, run_id, 1999)
    await runs.rows("UPDATE runs SET claimed_at = now() - interval '1 h' * random()")
    await runs.rows("ANALYZE runs, steps")
    await runs.rows(ALL_DUE)
    names = {":interval": "$1", ":aside": "$2", ":batch": "$3", ":places": "$4"}
    names[":last_was_retry"] = "$5"
    query = re.sub("|".join(names), lambda name: names[name[0]], search.text)

    def compared(plan: dict[str, Any]) -> float:
        removed = ("Rows Removed by Join Filter", "Rows Removed by Filter")
        here: float = sum(plan.get(name, 0) for name in removed) * plan["Actual Loops"]
        return here + sum(compared(part) for part in plan.get("Plans", []))

    explain = "EXPLAIN (ANALYZE, FORMAT JSON) EXECUTE"
    arguments = "(30, '{}', 20, 20, false)"
    # A plan is kept for the next times. Which one it is depends on when it is made.
    async with runs.database.connect() as connection:
        await connection.exec_driver_sql("SET plan_cache_mode = force_generic_plan")
        plans: list[str] = []
        while await parts.orchestrator.wake_due_steps():
            plans.append(f"plan_{len(plans)}")
            await connection.exec_driver_sql(
                f"PREPARE {plans[-1]} (float8, uuid[], integer, integer, bool) AS {query}"
            )
            await connection.exec_driver_sql(f"{explain} {plans[-1]} {arguments}")
        assert len(plans) == 20
        for plan in plans:
            execute = f"{explain} {plan} {arguments}"
            ((explained,),) = await connection.exec_driver_sql(execute)
            # With turns, each is looked at once for retries and once for others.
            # Reading all of them for each of the 40 runs that are looked at would be about 80,000.
            assert compared(explained[0]["Plan"]) <= most, plan
    assert len(await parts.dispatcher.find()) == 20
