"""Failures between PostgreSQL and Redis. The letters are those of delivery-failure-matrix.md.

Runs.finish() checks after every run that the saved events, attempts and results agree. What is
added here: how often a step was started, and that nothing was started without a saved claim.
"""

import asyncio
import signal
import threading
import time
from collections import Counter
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from conftest import Stack
from engines import Parts, Runs, chain, expire, node, replacing, running, workflow
from outages import Gate, OwnRedis
from processes import executions_in, start_process
from redis.asyncio import Redis
from redis.exceptions import TimeoutError as RedisTimeoutError
from sqlalchemy.exc import DBAPIError

from flowforge_core.planning import StepStarted
from flowforge_engine import worker as worker_module
from flowforge_engine.config import EngineSettings
from flowforge_engine.handlers import Handlers, Task
from flowforge_engine.messages import StepMessage
from flowforge_engine.stream import READ_SECONDS, TaskStream
from flowforge_shared import runs as runs_module
from flowforge_shared.database import create_engine

BRANCHING = workflow(
    node("is_large", "condition", field="total", operator="greater_than", value=10),
    *(node(f"{side}{i}") for side in ("high", "low") for i in range(3)),
    node("join", "merge"),
    edges=[
        "start is_large",
        *(f"is_large:{'true' if side == 'high' else 'false'} {side}0" for side in ("high", "low")),
        *(f"{side}{i} {side}{i + 1}" for side in ("high", "low") for i in range(2)),
        "high2 join",
        "low2 join",
    ],
)
STARTS = "SELECT count(*), max(attempt) FROM step_attempts WHERE run_id = :id"


class Executions:
    """Counts what is really executed, and lets it take a moment."""

    def __init__(self, seconds: float = 0.01) -> None:
        self.number = 0
        self._seconds = seconds
        self._lock = threading.Lock()

    @property
    def handlers(self) -> Handlers:
        def run(task: Task) -> Mapping[str, Any]:
            with self._lock:
                self.number += 1
            time.sleep(self._seconds)
            return {"main": task.inputs["main"]}

        return replacing(run)


async def started_once(runs: Runs, run_id: str, steps: int) -> None:
    assert await runs.rows(STARTS, id=UUID(run_id)) == [(steps, 1)]


def counts(caplog: pytest.LogCaptureFixture) -> Counter[str]:
    """What the engine counted, from the log entry that it writes when it stops."""
    found: Counter[str] = Counter()
    for record in caplog.records:
        found.update(vars(record).get("counts", {}))
    return found


async def prepared(runs: Runs, settings: EngineSettings) -> Parts:
    """The parts of an engine that has created its stream already."""
    parts = Parts(runs.database, settings)
    while await parts.dispatcher.work():
        pass
    return parts


async def is_ready(runs: Runs, run_id: str, name: str = "start") -> bool:
    return (await runs.steps(run_id))[name][0] == "ready"


async def test_a_redis_fails_before_anything_is_sent(
    runs: Runs, gated_settings: EngineSettings, redis_gate: Gate
) -> None:
    redis_gate.close()
    run_id = await runs.submit(chain(3), {"kept": True})
    async with running(gated_settings):
        # The orchestrator doesn't need Redis. The step stays ready, and is known as not sent.
        await runs.wait(lambda: is_ready(runs, run_id))
        await asyncio.sleep(1)
        assert await runs.rows("SELECT dispatched_at FROM steps WHERE state = 'ready'") == [(None,)]
        assert await runs.rows(STARTS, id=UUID(run_id)) == [(0, None)]
        redis_gate.open()
        assert await runs.finish(run_id) == "succeeded"
    await started_once(runs, run_id, 4)


async def test_b_the_time_of_sending_cannot_be_saved(
    runs: Runs,
    gated_settings: EngineSettings,
    postgres_gate: Gate,
    own_redis: OwnRedis,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """PostgreSQL goes away in the moment after Redis has taken the message."""
    parts = await prepared(runs, gated_settings)
    run_id = await runs.submit(chain(3))
    await parts.orchestrator.start_next_run()
    submit = TaskStream.submit

    async def submit_and_lose_postgres(self: TaskStream, messages: Any) -> list[bool]:
        added = await submit(self, messages)
        postgres_gate.close()
        return added

    monkeypatch.setattr(TaskStream, "submit", submit_and_lose_postgres)
    # The engine of the fixture `runs` doesn't use the gate, so the parts need their own.
    gated = create_engine(gated_settings)
    parts.storage.engine = gated
    with pytest.raises((OSError, DBAPIError)):
        await parts.dispatcher.work()
    monkeypatch.undo()
    await gated.dispose()
    await parts.close()
    postgres_gate.open()
    assert await own_redis.client.xlen(gated_settings.engine_stream) == 1
    assert await runs.rows("SELECT dispatched_at FROM steps WHERE state = 'ready'") == [(None,)]
    executions = Executions()
    async with running(gated_settings, executions.handlers):
        assert await runs.finish(run_id) == "succeeded"
    await started_once(runs, run_id, 4)
    assert executions.number == 3


async def test_c_the_answer_of_redis_is_lost(
    runs: Runs,
    gated_settings: EngineSettings,
    redis_gate: Gate,
    own_redis: OwnRedis,
    caplog: pytest.LogCaptureFixture,
) -> None:
    patient = gated_settings.model_copy(update={"engine_reconcile_seconds": 60})
    parts = await prepared(runs, patient)
    run_id = await runs.submit(chain(2))
    await parts.orchestrator.start_next_run()
    for _ in range(3):
        await parts.stream.inspect()  # Uses a new connection after each failure.
        redis_gate.mute()
        with pytest.raises(RedisTimeoutError):
            await parts.dispatcher.work()
        redis_gate.open()
    await parts.close()
    # Redis has all three. PostgreSQL knows of none, so it is sent once more.
    assert await own_redis.client.xlen(gated_settings.engine_stream) == 3
    assert await runs.rows("SELECT dispatched_at FROM steps WHERE state = 'ready'") == [(None,)]
    with caplog.at_level("INFO"):
        async with running(gated_settings):
            assert await runs.finish(run_id) == "succeeded"
            await runs.wait(lambda: is_empty(own_redis.client, gated_settings))
    await started_once(runs, run_id, 3)
    assert counts(caplog)["claim_refused.duplicate"] + counts(caplog)["claim_refused.outdated"] >= 2


async def is_empty(redis: Redis, settings: EngineSettings) -> bool:
    return int(await redis.xlen(settings.engine_stream)) == 0


async def test_d_the_same_message_many_times(
    runs: Runs,
    gated_settings: EngineSettings,
    own_redis: OwnRedis,
    caplog: pytest.LogCaptureFixture,
) -> None:
    run_id = await runs.submit(chain(1), {"kept": True})
    parts = Parts(runs.database, gated_settings)
    await parts.orchestrator.start_next_run()
    while await parts.dispatcher.work():  # Creates the stream, then sends the original.
        pass
    assert await own_redis.client.xlen(gated_settings.engine_stream) == 1
    await parts.close()
    copy = StepMessage(run_id=UUID(run_id), node_id="start", attempt=1)
    for _ in range(100):
        await own_redis.client.xadd(gated_settings.engine_stream, copy.encode())  # type: ignore[arg-type]
    executions = Executions()
    # So patient that no copy expires. Each one has to be refused, however slow the machine is.
    patient = gated_settings.model_copy(
        update={"engine_reconcile_seconds": 60, "engine_redelivery_seconds": 60}
    )
    with caplog.at_level("INFO"):
        # Three engines at once, so that the copies really compete.
        async with (
            running(patient, executions.handlers),
            running(patient, executions.handlers),
            running(patient, executions.handlers),
        ):
            assert await runs.finish(run_id) == "succeeded"
            await runs.wait(lambda: is_empty(own_redis.client, gated_settings))
    await started_once(runs, run_id, 2)
    assert executions.number == 1
    counted = counts(caplog)
    assert sum(n for name, n in counted.items() if name.startswith("claim_refused")) >= 100
    assert not counted["messages_expired"]


async def test_d_two_copies_at_the_same_moment(runs: Runs, gated_settings: EngineSettings) -> None:
    """Both look before one of them has saved its claim. The second look decides."""
    run_id = await runs.submit(chain(1))
    parts = Parts(runs.database, gated_settings)
    await parts.orchestrator.start_next_run()
    message = StepMessage(run_id=UUID(run_id), node_id="start", attempt=1)
    async with runs.database.begin() as other:
        await other.exec_driver_sql("SELECT 1 FROM runs FOR UPDATE")
        claims = [asyncio.create_task(parts.worker.claim(message)) for _ in range(4)]
        await asyncio.sleep(0.3)  # All of them have found the step ready, and wait for the lock.
        assert not any(claim.done() for claim in claims)
    results = await asyncio.gather(*claims)
    assert len([claim for claim in results if claim]) == 1
    await started_once(runs, run_id, 1)
    refused = {what: n for what, n in parts.storage.monitor.counts.items() if what[1]}
    assert refused == {("claim_refused", "duplicate"): 3}
    await parts.close()


async def test_e_an_old_message_after_a_newer_attempt(
    runs: Runs, gated_settings: EngineSettings, own_redis: OwnRedis
) -> None:
    run_id = await runs.submit(chain(1))
    parts = Parts(runs.database, gated_settings)
    await parts.orchestrator.start_next_run()
    await parts.claim()
    await expire(runs)
    assert await parts.orchestrator.end_next_lost_attempt()
    # While the second attempt is only ready, and while it is executed.
    old, ahead = (
        StepMessage(run_id=UUID(run_id), node_id="start", attempt=attempt) for attempt in (1, 9)
    )
    assert await parts.worker.claim(old) is None
    assert await runs.steps(run_id) == {"start": ("ready", 1), "s00000": ("pending", 0)}
    newer = await parts.claim()
    before = await runs.rows("SELECT * FROM run_events ORDER BY sequence")
    for message in (old, ahead):
        assert await parts.worker.claim(message) is None
    # The same through the stream: it is refused, acknowledged and removed.
    await parts.dispatcher.work()
    await own_redis.client.xadd(gated_settings.engine_stream, old.encode())  # type: ignore[arg-type]
    await parts.worker.work()
    await parts.worker.work()
    assert await own_redis.client.xlen(gated_settings.engine_stream) == 0
    assert not parts.worker._tasks
    assert await runs.rows("SELECT * FROM run_events ORDER BY sequence") == before
    await parts.worker.record(newer, {"main": "accepted"}, None)
    assert (await runs.outputs(run_id))["start"] == "accepted"
    reasons = {reason for (_, reason) in parts.storage.monitor.counts}
    assert {"duplicate", "outdated", "unknown_attempt"} <= reasons
    await parts.close()


async def test_f_the_run_is_cancelled_while_the_message_waits(
    runs: Runs, gated_settings: EngineSettings, own_redis: OwnRedis
) -> None:
    run_id = await runs.submit(chain(2))
    parts = await prepared(runs, gated_settings)
    await parts.orchestrator.start_next_run()
    await parts.dispatcher.work()
    assert not await is_empty(own_redis.client, gated_settings)
    assert (await runs.api.post(f"/runs/{run_id}/cancel")).status_code == 200
    before = await runs.rows("SELECT * FROM run_events ORDER BY sequence")
    await parts.worker.work()  # Receives it.
    await parts.worker.work()  # Asks PostgreSQL.
    assert not parts.worker._tasks
    assert await is_empty(own_redis.client, gated_settings)
    assert await runs.rows("SELECT * FROM run_events ORDER BY sequence") == before
    assert await runs.rows(STARTS, id=UUID(run_id)) == [(0, None)]
    assert await runs.finish(run_id) == "cancelled"
    await parts.close()


async def test_cancelling_while_steps_are_sent_and_claimed(
    runs: Runs, gated_settings: EngineSettings
) -> None:
    """Whatever comes first, nothing starts after the cancellation."""
    executions = Executions()
    async with running(gated_settings, executions.handlers):
        for number in range(15):
            run_id = await runs.submit(BRANCHING, {"total": 100})
            await asyncio.sleep(number * 0.02)
            await runs.api.post(f"/runs/{run_id}/cancel")
            begun = await runs.rows(STARTS, id=UUID(run_id))
            await asyncio.sleep(0.05)
            assert await runs.rows(STARTS, id=UUID(run_id)) == begun
            assert await runs.finish(run_id) in ("cancelled", "succeeded")


@pytest.mark.parametrize(
    ("point", "before", "attempts"),
    [
        # G: nothing was claimed. Another worker takes the message over.
        pytest.param("before claim", (1, 0), [(1, "succeeded")], id="g"),
        # H: the message comes again and is refused. Only the lease ends the attempt.
        pytest.param("before acknowledging", (1, 1), [(1, "lost"), (2, "succeeded")], id="h"),
        # I: the message is gone. The lease doesn't need it.
        pytest.param("after acknowledging", (0, 1), [(1, "lost"), (2, "succeeded")], id="i"),
    ],
)
async def test_ghi_the_engine_dies(  # noqa: PLR0913 - the parts of the example
    runs: Runs,
    engine_settings: EngineSettings,
    stack: Stack,
    log: Path,
    *,
    point: str,
    before: tuple[int, int],
    attempts: list[tuple[int, str]],
) -> None:
    run_id = await runs.submit(chain(3), {"kept": True})
    # So patient that the reconciliation can't be what helps, and nothing is sent twice.
    process = await start_process(stack, log, point, "s00001", ENGINE_RECONCILE_SECONDS="60")
    assert await asyncio.wait_for(process.wait(), 20) == -signal.SIGKILL
    executed = executions_in(log)
    assert executed == 1  # Only the step before it.
    async with Redis(
        port=engine_settings.redis_port,
        password=engine_settings.redis_password.get_secret_value(),
    ) as redis:
        ((unacknowledged,),) = [(await redis.xlen(engine_settings.engine_stream),)]
    ((claimed,),) = await runs.rows("SELECT count(*) FROM step_attempts WHERE node_id = 's00001'")
    assert (unacknowledged, claimed) == before
    patient = engine_settings.model_copy(update={"engine_reconcile_seconds": 60})
    executions = Executions()
    async with running(patient, executions.handlers):
        assert await runs.finish(run_id) == "succeeded"
    query = "SELECT attempt, outcome FROM step_attempts WHERE node_id = 's00001' ORDER BY 1"
    assert await runs.rows(query) == attempts
    assert executions.number == 2  # s00001 and s00002, once each.
    assert (await runs.outputs(run_id))["s00002"] == {"kept": True}


async def test_g_another_worker_takes_a_message_over(
    runs: Runs, gated_settings: EngineSettings, own_redis: OwnRedis
) -> None:
    """The sending is recorded, so that only Redis can still help within a minute."""
    patient = gated_settings.model_copy(update={"engine_reconcile_seconds": 60})
    parts = await prepared(runs, patient)
    run_id = await runs.submit(chain(1))
    await parts.orchestrator.start_next_run()
    await parts.dispatcher.work()
    await parts.worker.work()  # Receives it, and is never heard of again.
    await parts.close()
    group = await own_redis.group(patient.engine_stream)
    assert group
    assert group["pending"] == 1
    async with running(patient):
        assert await runs.finish(run_id, seconds=5) == "succeeded"
    await started_once(runs, run_id, 2)


@pytest.mark.parametrize("loss", ["flush", "restart", "entries", "stream"])
async def test_j_redis_loses_every_message(
    runs: Runs,
    gated_settings: EngineSettings,
    own_redis: OwnRedis,
    loss: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Again and again, while runs are executed."""
    stream = gated_settings.engine_stream
    executions = Executions(0.02)
    ids = [await runs.submit(BRANCHING, {"total": 100, "run": n}) for n in range(8)]
    with caplog.at_level("INFO"):
        async with running(gated_settings, executions.handlers):
            for _ in range(2 if loss == "restart" else 6):
                await asyncio.sleep(0.15)
                match loss:
                    case "flush":
                        await own_redis.client.flushall()
                    case "restart":
                        await own_redis.disconnect()
                        await asyncio.to_thread(own_redis.stop)
                        await asyncio.to_thread(own_redis.start)
                    case "entries":  # The group stays, so only the reconciliation can notice.
                        await own_redis.client.xtrim(stream, maxlen=0, approximate=False)
                    case "stream":
                        await own_redis.client.delete(stream)
            for number, run_id in enumerate(ids):
                assert await runs.finish(run_id) == "succeeded"
                steps = await runs.steps(run_id)
                assert {steps[f"low{i}"] for i in range(3)} == {("skipped", 0)}
                assert (await runs.outputs(run_id))["join"] == [{"total": 100, "run": number}]
                await started_once(runs, run_id, 6)
    assert executions.number == 8 * 3
    if loss != "entries":
        assert counts(caplog)["stream_created.stream_missing"] >= 1


async def test_j_after_a_loss_nobody_waits_for_the_reconciliation(
    runs: Runs, gated_settings: EngineSettings, own_redis: OwnRedis
) -> None:
    """The engine sees that the stream is gone, so everything has to be sent again."""
    patient = gated_settings.model_copy(
        update={"engine_reconcile_seconds": 60, "engine_redelivery_seconds": 60}
    )
    run_id = await runs.submit(chain(2))
    parts = await prepared(runs, patient)
    await parts.orchestrator.start_next_run()
    await parts.dispatcher.work()
    assert await own_redis.client.xlen(patient.engine_stream) == 1
    ((sent,),) = await runs.rows("SELECT dispatched_at FROM steps WHERE state = 'ready'")
    assert sent
    await parts.close()
    await own_redis.client.flushall()
    started = time.monotonic()
    async with running(patient):
        assert await runs.finish(run_id) == "succeeded"
    assert time.monotonic() - started < 5
    await started_once(runs, run_id, 3)


async def test_j_a_loss_is_noticed_while_there_is_something_to_send(
    runs: Runs, gated_settings: EngineSettings, own_redis: OwnRedis
) -> None:
    """The next message must not create the stream, or nobody would miss the others."""
    patient = gated_settings.model_copy(update={"engine_reconcile_seconds": 60})
    parts = await prepared(runs, patient)
    await runs.submit(chain(1))
    await parts.orchestrator.start_next_run()
    await parts.dispatcher.work()
    await own_redis.client.flushall()
    await runs.submit(chain(1))
    await parts.orchestrator.start_next_run()
    for _ in range(3):
        await parts.dispatcher.work()
    assert await own_redis.client.xlen(patient.engine_stream) == 2
    await parts.close()


async def test_k_redis_freezes(
    runs: Runs, gated_settings: EngineSettings, redis_gate: Gate
) -> None:
    executions = Executions(0.3)
    run_id = await runs.submit(chain(6), {"kept": True})
    async with running(gated_settings, executions.handlers):
        await runs.wait_for_step(run_id, "s00001", "running")
        redis_gate.freeze()
        # The step in progress ends, its result is saved, and new runs are still started.
        await runs.wait_for_step(run_id, "s00001", "succeeded")
        other = await runs.submit(chain(1))
        await runs.wait(lambda: is_ready(runs, other))
        await asyncio.sleep(1)
        assert (await runs.steps(run_id))["s00002"] == ("ready", 0)
        idle = """
            SELECT count(*) FROM pg_stat_activity
            WHERE datname = 'engine_test' AND xact_start < now() - interval '0.3 s'
        """
        assert await runs.rows(idle) == [(0,)]  # Nothing is open while Redis hangs.
        redis_gate.open()  # Now everything arrives that was sent meanwhile.
        assert await runs.finish(run_id) == "succeeded"
        assert await runs.finish(other) == "succeeded"
    await started_once(runs, run_id, 7)
    assert executions.number == 7


async def test_l_postgres_is_away_while_messages_wait(
    runs: Runs, gated_settings: EngineSettings, postgres_gate: Gate, own_redis: OwnRedis
) -> None:
    patient = gated_settings.model_copy(
        update={"engine_reconcile_seconds": 60, "engine_redelivery_seconds": 60}
    )
    run_id = await runs.submit(chain(2))
    parts = await prepared(runs, patient)
    await parts.orchestrator.start_next_run()
    await parts.dispatcher.work()
    await parts.close()
    executions = Executions()
    postgres_gate.close()
    async with running(patient, executions.handlers):
        # The dispatcher can't create the group while PostgreSQL is away, but it exists already.
        await asyncio.sleep(2.5)
        group = await own_redis.group(patient.engine_stream)
        assert group
        assert group["pending"] <= 1
        assert await own_redis.client.xlen(patient.engine_stream) == 1  # Not acknowledged.
        assert executions.number == 0
        postgres_gate.open()
        assert await runs.finish(run_id) == "succeeded"
    await started_once(runs, run_id, 3)


async def test_l_postgres_goes_away_when_the_worker_has_the_message(
    runs: Runs, gated_settings: EngineSettings, postgres_gate: Gate, own_redis: OwnRedis
) -> None:
    """It keeps the message and asks again, instead of acknowledging or losing it."""
    parts = await prepared(runs, gated_settings)
    run_id = await runs.submit(chain(1))
    await parts.orchestrator.start_next_run()
    await parts.dispatcher.work()
    await parts.worker.work()  # Receives it.
    parts.storage.engine = gated = create_engine(gated_settings)
    postgres_gate.close()
    for _ in range(3):
        with pytest.raises((OSError, DBAPIError)):
            await parts.worker.work()
        assert await own_redis.client.xlen(gated_settings.engine_stream) == 1
        assert not parts.worker._tasks
    postgres_gate.open()
    await parts.worker.work()
    assert await is_empty(own_redis.client, gated_settings)
    await asyncio.gather(*parts.worker._tasks.values())
    assert (await runs.steps(run_id))["start"] == ("succeeded", 1)
    await gated.dispose()
    await parts.close()


async def test_l_nobody_knows_whether_the_claim_was_saved(
    runs: Runs,
    gated_settings: EngineSettings,
    postgres_gate: Gate,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """PostgreSQL saves the claim, but its answer is lost. Then the step must not be executed."""
    save = runs_module.save_event
    lost = False

    async def lose_the_answer(session: Any, plan: Any, saved: Any, event: Any, **data: Any) -> Any:
        nonlocal lost
        result = await save(session, plan, saved, event, **data)
        if isinstance(event, StepStarted) and event.node == "s00000" and not lost:
            lost = True
            postgres_gate.mute()
            asyncio.get_running_loop().call_later(1.5, postgres_gate.close)
            asyncio.get_running_loop().call_later(1.7, postgres_gate.open)
        return result

    monkeypatch.setattr(worker_module, "save_event", lose_the_answer)
    run_id = await runs.submit(chain(1))
    executions = Executions()
    async with running(gated_settings, executions.handlers):
        assert await runs.finish(run_id) == "succeeded"
    query = "SELECT attempt, outcome FROM step_attempts WHERE node_id = 's00000' ORDER BY 1"
    assert await runs.rows(query) == [(1, "lost"), (2, "succeeded")]
    assert executions.number == 1  # Only the attempt that was surely claimed.


@pytest.mark.parametrize("first", ["redis", "postgres"])
async def test_m_both_come_back_one_after_the_other(  # noqa: PLR0913 - two gates
    runs: Runs,
    gated_settings: EngineSettings,
    *,
    redis_gate: Gate,
    postgres_gate: Gate,
    own_redis: OwnRedis,
    first: str,
) -> None:
    executions = Executions(0.02)
    # Long enough for the outage, so that no attempt has to be repeated.
    settings = gated_settings.model_copy(update={"engine_lease_seconds": 20})
    ids = [await runs.submit(BRANCHING, {"total": 100}) for _ in range(10)]
    gates = {"redis": redis_gate, "postgres": postgres_gate}
    async with running(settings, executions.handlers):
        await asyncio.sleep(0.3)
        for gate in gates.values():
            gate.close()
        await own_redis.client.flushall()
        await asyncio.sleep(1)
        gates.pop(first).open()
        await asyncio.sleep(1)
        for gate in gates.values():
            gate.open()
        states = [await runs.finish(run_id) for run_id in ids]
    assert states == ["succeeded"] * 10
    accepted = "SELECT count(*), count(DISTINCT (run_id, node_id)) FROM step_attempts WHERE outcome = 'succeeded'"  # noqa: E501
    assert await runs.rows(accepted) == [(60, 60)]


async def test_n_invalid_messages_between_valid_ones(
    runs: Runs,
    gated_settings: EngineSettings,
    own_redis: OwnRedis,
    caplog: pytest.LogCaptureFixture,
) -> None:
    ids = [await runs.submit(chain(3)) for _ in range(3)]
    valid = StepMessage(run_id=UUID(ids[0]), node_id="start", attempt=1).encode()
    rubbish: list[dict[Any, Any]] = [
        {"private": "a private value"},
        valid | {"v": "2"},
        valid | {"node_id": "a private value"},
        valid | {"attempt": "many"},
        valid | {"input": "a private value"},
        {b"\xff\xfe": b"\x00\xff"},
        StepMessage(run_id=uuid4(), node_id="start", attempt=1).encode(),
        valid | {"node_id": "unknown"},
        valid | {"attempt": "7"},
    ]
    async with running(gated_settings):
        await runs.wait(lambda: exists(own_redis.client, gated_settings))
    with caplog.at_level("INFO"):
        async with running(gated_settings):
            for _ in range(5):
                for fields in rubbish:
                    await own_redis.client.xadd(gated_settings.engine_stream, fields)
            for run_id in ids:
                assert await runs.finish(run_id) == "succeeded"
                await started_once(runs, run_id, 4)
            await runs.wait(lambda: is_empty(own_redis.client, gated_settings))
    found = counts(caplog)
    assert found["message_refused.malformed"] == 25
    assert found["message_refused.unsupported_version"] == 5
    assert found["claim_refused.run_not_running"] >= 5
    assert "private" not in " ".join(str(vars(record)) for record in caplog.records)


async def exists(redis: Redis, settings: EngineSettings) -> bool:
    return bool(await redis.exists(settings.engine_stream))


async def test_o_the_consumer_group_disappears(
    runs: Runs,
    gated_settings: EngineSettings,
    own_redis: OwnRedis,
    caplog: pytest.LogCaptureFixture,
) -> None:
    ids = [await runs.submit(chain(10)) for _ in range(5)]
    with caplog.at_level("INFO"):
        async with running(gated_settings, Executions().handlers):
            await runs.wait(lambda: exists(own_redis.client, gated_settings))
            for _ in range(5):
                await asyncio.sleep(0.1)
                await own_redis.client.xgroup_destroy(gated_settings.engine_stream, "workers")
            for run_id in ids:
                assert await runs.finish(run_id) == "succeeded"
                await started_once(runs, run_id, 11)
    assert counts(caplog)["stream_created.group_missing"] >= 3


async def test_o_waiting_messages_survive_the_loss_of_the_group(
    runs: Runs, gated_settings: EngineSettings, own_redis: OwnRedis
) -> None:
    patient = gated_settings.model_copy(update={"engine_reconcile_seconds": 60})
    parts = await prepared(runs, patient)
    run_id = await runs.submit(chain(1))
    await parts.orchestrator.start_next_run()
    await parts.dispatcher.work()
    await parts.close()
    await own_redis.client.xgroup_destroy(patient.engine_stream, "workers")
    async with running(patient):
        assert await runs.finish(run_id, seconds=5) == "succeeded"


@pytest.mark.parametrize("state", ["working", "frozen"])
async def test_p_stopping_during_a_blocking_read(
    runs: Runs,
    gated_settings: EngineSettings,
    own_redis: OwnRedis,
    redis_gate: Gate,
    state: str,
) -> None:
    async with running(gated_settings):
        assert await runs.finish(await runs.submit(chain(1))) == "succeeded"
        await asyncio.sleep(0.2)  # Now it only waits for messages.
        if state == "frozen":
            redis_gate.freeze()
        started = time.monotonic()
    # Less than the read itself. A frozen Redis costs the limits for giving back and closing.
    assert time.monotonic() - started < (0.4 if state == "working" else 1.3) < READ_SECONDS
    if state == "working":
        consumers = await own_redis.client.xinfo_consumers(gated_settings.engine_stream, "workers")
        assert consumers == []


async def test_p_a_stopping_engine_gives_messages_back(
    runs: Runs, gated_settings: EngineSettings, own_redis: OwnRedis
) -> None:
    patient = gated_settings.model_copy(
        update={"engine_reconcile_seconds": 60, "engine_redelivery_seconds": 60}
    )
    run_id = await runs.submit(chain(1))
    parts = await prepared(runs, patient)
    await parts.orchestrator.start_next_run()
    await parts.dispatcher.work()
    await parts.worker.work()  # Received, but not claimed yet.
    assert len(parts.worker._received) == 1
    await parts.stream.leave()
    await parts.close()
    async with running(patient):  # Without waiting for any of the two times.
        assert await runs.finish(run_id, seconds=5) == "succeeded"
    await started_once(runs, run_id, 2)
