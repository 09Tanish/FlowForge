"""The storage that the engine will use: the core decides, and PostgreSQL remembers."""
# ruff: noqa: E501 - one line for each statement is easier to compare

import asyncio
import json
import random
from collections.abc import AsyncIterator
from dataclasses import replace
from typing import Any
from uuid import UUID, uuid4

import pytest
from conftest import ROOT
from helpers import pages, published, start
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from flowforge_core.builtin import BUILTIN_TYPES
from flowforge_core.definition import WorkflowDefinition
from flowforge_core.failures import FailureCode
from flowforge_core.json_values import parse_strictly
from flowforge_core.planning import (
    CancelRun,
    Decision,
    Event,
    ExecutionPlan,
    Ignored,
    StartRun,
    StepFailed,
    StepLost,
    StepRetryScheduled,
    StepStarted,
    StepSucceeded,
    initial_execution,
    plan_execution,
    recover,
)
from flowforge_core.retries import FinalReason, Retry
from flowforge_core.states import ExecutionError, RunState, StepState
from flowforge_shared import runs
from flowforge_shared.runs import (
    Failure,
    Lease,
    RunNotFoundError,
    SavedRun,
    load_execution,
    lock_run,
    record_event,
)

EXAMPLE = json.loads(
    (ROOT / "docs" / "architecture" / "examples" / "order-review.json").read_text(encoding="utf-8")
)
MAIN = {"main": {"total": 1}}
OWNER = uuid4()
FAILURE = Failure(FailureCode.NODE_FAILED, "It failed.", uuid4())
TABLES = ("runs", "steps", "step_attempts", "step_outputs", "run_events", "run_reviews")


class Saved:
    """One run in the database."""

    def __init__(self, engine: AsyncEngine, plan: ExecutionPlan, run_id: UUID) -> None:
        self.engine, self.plan, self.id = engine, plan, run_id

    async def send(self, event: Event, outputs: dict[str, Any] | None = None) -> Decision:
        """Record an event, and check that the database now says what the core decided."""
        async with AsyncSession(self.engine) as session, session.begin():
            decision = await record_event(
                session, self.plan, self.id, event, **self.data(event), outputs=outputs
            )
        async with AsyncSession(self.engine) as session:
            saved = await load_execution(session, self.id)
        assert saved == decision.execution
        assert recover(self.plan, saved) == Decision(saved)
        return decision

    @staticmethod
    def data(event: Event) -> dict[str, Any]:
        """What has to be known about an event besides the event itself."""
        if isinstance(event, StepStarted):
            return {"lease": Lease(OWNER, seconds=30)}
        if isinstance(event, StepFailed):
            return {"failure": FAILURE, "follows": FinalReason.PERMANENT}
        return {}

    async def succeed(self, node: str, attempt: int, outputs: dict[str, Any]) -> Decision:
        return await self.send(StepSucceeded(node, attempt, frozenset(outputs)), outputs)

    async def run_step(self, node: str, outputs: dict[str, Any] | None = None) -> Decision:
        await self.send(StepStarted(node, 1))
        return await self.succeed(node, 1, MAIN if outputs is None else outputs)

    async def rows(self, table: str, columns: str = "*") -> list[tuple[Any, ...]]:
        key = "id" if table == "runs" else "run_id"
        async with self.engine.connect() as connection:
            query = text(f"SELECT {columns} FROM {table} WHERE {key} = :id ORDER BY 1, 2, 3")  # noqa: S608
            return [tuple(row) for row in await connection.execute(query, {"id": self.id})]

    async def everything(self) -> list[Any]:
        return [await self.rows(table) for table in TABLES]


@pytest.fixture
async def run(api: AsyncClient, engine: AsyncEngine) -> Saved:
    workflow_id = await published(api, EXAMPLE)
    created = await start(api, workflow_id)
    version = (await api.get(f"/workflows/{workflow_id}/versions/1")).json()
    definition = parse_strictly(WorkflowDefinition, version["definition"])
    saved = Saved(engine, plan_execution(definition, BUILTIN_TYPES), UUID(created["id"]))
    async with AsyncSession(engine) as session:
        assert await load_execution(session, saved.id) == initial_execution(saved.plan)
    return saved


async def test_a_whole_run_is_remembered(run: Saved, api: AsyncClient) -> None:
    assert (await run.send(StartRun())).ready == ("start",)
    await run.run_step("start")
    await run.run_step("order")
    assert (await run.run_step("is_large", {"false": {"total": 1}})).ready == ("join",)
    await run.run_step("join", {"main": [None]})
    last = await run.run_step("record", {"main": None})
    assert last.execution.run is RunState.SUCCEEDED

    finished = (await api.get(f"/runs/{run.id}")).json()
    assert finished["state"] == "succeeded"
    assert finished["created_at"] < finished["started_at"] < finished["finished_at"]
    outputs = {(node, port): data for _, node, port, data in await run.rows("step_outputs")}
    assert outputs["is_large", "false"] == {"total": 1}
    assert outputs["join", "main"] == [None]
    assert outputs["record", "main"] is None  # Null is data, and not a missing output.
    assert ("is_large", "true") not in outputs
    assert ("for_review", "main") not in outputs

    events = await run.rows("run_events", "sequence, type, node_id, attempt")
    assert [sequence for sequence, *_ in events] == list(range(1, 13))
    shown = await pages(api, f"/runs/{run.id}/events", limit=5)
    assert [(e["sequence"], e["type"], e["node_id"], e["attempt"]) for e in shown] == events
    assert events[:4] == [
        (1, "run_created", None, None),
        (2, "run_started", None, None),
        (3, "step_started", "start", 1),
        (4, "step_succeeded", "start", 1),
    ]


async def test_an_event_writes_only_the_steps_it_changes(run: Saved) -> None:
    await run.send(StartRun())
    before = {node: xmin for node, xmin, _ in await run.rows("steps", "node_id, xmin::text, 1")}
    await run.run_step("start")
    after = {node: xmin for node, xmin, _ in await run.rows("steps", "node_id, xmin::text, 1")}
    assert {node for node in after if after[node] != before[node]} == {"start", "order"}


async def test_a_late_attempt_cannot_replace_the_accepted_result(run: Saved) -> None:
    await run.send(StartRun())
    await run.send(StepStarted("start", 1))
    await run.send(StepLost("start", 1))
    await run.send(StepStarted("start", 2))
    await run.succeed("start", 2, {"main": "accepted"})
    accepted = await run.everything()
    late = await run.succeed("start", 1, {"main": "late"})
    assert late.ignored is Ignored.LATE
    assert (await run.send(StepFailed("start", 1))).ignored is Ignored.LATE
    assert (await run.succeed("start", 2, {"main": "other"})).ignored is Ignored.DUPLICATE
    assert await run.everything() == accepted
    attempts = await run.rows("step_attempts", "attempt, outcome, finished_at IS NULL")
    assert attempts == [(1, "lost", False), (2, "succeeded", False)]


async def test_impossible_events_change_nothing(run: Saved) -> None:
    await run.send(StartRun())
    before = await run.everything()
    for event in (StepStarted("order", 1), StepStarted("start", 2), StepFailed("start", 1)):
        with pytest.raises(ExecutionError):
            await run.send(event)
    with pytest.raises(ValueError, match="doesn't match the output ports"):
        await run.send(StepSucceeded("start", 1, frozenset({"main"})), {})
    assert await run.everything() == before


async def test_the_same_event_from_several_places_counts_once(run: Saved) -> None:
    await run.send(StartRun())

    async def deliver(event: Event, outputs: dict[str, Any] | None = None) -> Decision:
        async with AsyncSession(run.engine) as session, session.begin():
            return await record_event(
                session, run.plan, run.id, event, **run.data(event), outputs=outputs
            )

    success = StepSucceeded("start", 1, frozenset({"main"}))
    for event, outputs in ((StepStarted("start", 1), None), (success, MAIN)):
        decisions = await asyncio.gather(*(deliver(event, outputs) for _ in range(5)))
        assert sorted(d.ignored or "applied" for d in decisions) == ["applied", *["duplicate"] * 4]
    assert len(await run.rows("step_attempts")) == 1
    assert len(await run.rows("run_events")) == 4


async def test_a_failure_while_saving_changes_nothing(
    run: Saved, monkeypatch: pytest.MonkeyPatch
) -> None:
    await run.send(StartRun())
    await run.send(StepStarted("start", 1))
    before = await run.everything()

    save = vars(runs)["_save_together"]

    async def fail(*args: Any, **of_run: Any) -> None:
        await save(*args, **of_run)
        raise RuntimeError("after everything was written")

    with monkeypatch.context() as patch:
        patch.setattr(runs, "_save_together", fail)
        with pytest.raises(RuntimeError):
            await run.succeed("start", 1, MAIN)
    assert await run.everything() == before
    assert (await run.succeed("start", 1, MAIN)).ready == ("order",)


async def test_cancelling_closes_open_attempts(run: Saved) -> None:
    await run.send(StartRun())
    await run.send(StepStarted("start", 1))
    await run.send(CancelRun())
    assert {state for _, state, _ in await run.rows("steps", "node_id, state, 1")} == {"cancelled"}
    ((outcome, still_open, _),) = await run.rows("step_attempts", "outcome, finished_at IS NULL, 1")
    assert (outcome, still_open) == ("cancelled", False)


async def test_a_lost_step_has_to_be_sent_again(run: Saved, engine: AsyncEngine) -> None:
    await run.send(StartRun())
    async with engine.begin() as connection:
        sent = text("UPDATE steps SET dispatched_at = now() WHERE run_id = :id AND state = 'ready'")
        await connection.execute(sent, {"id": run.id})
    await run.send(StepStarted("start", 1))
    await run.send(StepLost("start", 1))
    ready = await run.rows("steps", "node_id, state, dispatched_at")
    assert ("start", "ready", None) in ready


async def random_events(run: Saved, seed: int) -> AsyncIterator[Decision]:
    """Execute a started run in a random order, with failures and lost attempts."""
    rng = random.Random(seed)  # noqa: S311 - not a secret
    async with AsyncSession(run.engine) as session:
        execution = await load_execution(session, run.id)
    while not execution.run.is_terminal:
        steps = execution.steps
        active = [n for n in run.plan.order if steps[n].state in ("ready", "running")]
        node = rng.choice(active)
        attempt = steps[node].attempt
        if steps[node].state is StepState.READY:
            decision = await run.send(StepStarted(node, attempt + 1))
        elif (luck := rng.random()) < 0.1:
            decision = await run.send(StepFailed(node, attempt))
        elif luck < 0.3:
            decision = await run.send(StepLost(node, attempt))
        else:
            ports = [port.name for port in run.plan.contracts[node].outputs]
            decision = await run.succeed(node, attempt, {rng.choice(ports): seed})
        execution = decision.execution
        yield decision


@pytest.mark.parametrize("seed", range(8))
async def test_random_runs_are_remembered_after_every_event(run: Saved, seed: int) -> None:
    await run.send(StartRun())
    states = [decision.execution.run async for decision in random_events(run, seed)]
    assert states[-1].is_terminal


async def test_a_known_state_is_only_used_while_it_is_current(run: Saved) -> None:
    async with AsyncSession(run.engine) as session, session.begin():
        first = await lock_run(session, run.id)
        assert await lock_run(session, run.id, lambda _: first) is first
    await run.send(StartRun())
    async with AsyncSession(run.engine) as session, session.begin():
        second = await lock_run(session, run.id, lambda _: first)
    assert (first.sequence, second.sequence) == (1, 2)
    assert second.execution.run is RunState.RUNNING


@pytest.mark.parametrize("seed", range(4))
async def test_a_remembered_state_catches_up_from_the_events(
    run: Saved, seed: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Whatever another process did meanwhile, without loading the whole state again."""

    async def current(known: SavedRun | None = None) -> SavedRun:
        async with AsyncSession(run.engine) as session, session.begin():
            return await lock_run(session, run.id, lambda _: known, run.plan)

    earlier = [await current()]
    await run.send(StartRun())
    earlier.append(await current())
    async for _ in random_events(run, seed):
        earlier.append(await current())
        if seed == 0 and len(earlier) == 4:
            await run.send(CancelRun())
            break
    complete = await current()
    assert len(earlier) > 3

    def refuse(*_: object) -> None:
        raise AssertionError("loaded completely")

    monkeypatch.setattr(runs, "load_execution", refuse)
    for known in earlier:
        assert await current(known) == complete


async def test_what_cannot_be_caught_up_is_loaded_completely(
    run: Saved, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def current(known: SavedRun, plan: ExecutionPlan | None) -> SavedRun:
        async with AsyncSession(run.engine) as session, session.begin():
            return await lock_run(session, run.id, lambda _: known, plan)

    async with AsyncSession(run.engine) as session, session.begin():
        first = await lock_run(session, run.id)
    await run.send(StartRun())
    await run.run_step("start")
    complete = await current(first, run.plan)
    assert await current(first, None) == complete  # Nobody can apply events without the plan.
    # An event that isn't there, as after restoring a backup.
    assert await current(replace(first, sequence=99), run.plan) == complete
    monkeypatch.setattr(runs, "MAX_MISSED_EVENTS", 2)
    assert await current(first, run.plan) == complete
    monkeypatch.undo()
    async with run.engine.begin() as connection:
        query = text(
            "UPDATE run_events SET type = 'run_recovered' WHERE sequence = 2 AND run_id = :id"
        )
        await connection.execute(query, {"id": run.id})
    assert await current(first, run.plan) == complete
    async with run.engine.begin() as connection:
        await connection.execute(
            text("DELETE FROM run_events WHERE sequence = 2 AND run_id = :id"), {"id": run.id}
        )
    assert await current(first, run.plan) == complete  # One in the middle is missing.


async def test_an_event_of_a_newer_release_is_not_guessed(run: Saved) -> None:
    """During an update, processes of two releases change the same run."""
    async with AsyncSession(run.engine) as session, session.begin():
        first = await lock_run(session, run.id)
    await run.send(StartRun())
    await run.run_step("start")
    async with AsyncSession(run.engine) as session:  # Never committed.
        complete = await lock_run(session, run.id)
        await session.execute(text("ALTER TABLE run_events DROP CONSTRAINT ck_run_events_type"))
        newer = "UPDATE run_events SET type = 'step_postponed' WHERE type = 'step_succeeded'"
        await session.execute(text(f"{newer} AND run_id = :id"), {"id": run.id})
        assert await lock_run(session, run.id, lambda _: first, run.plan) == complete


async def test_events_need_the_data_that_belongs_to_them(run: Saved) -> None:
    async with AsyncSession(run.engine) as session, session.begin():
        for event, data in (
            (StartRun(), {"lease": Lease(OWNER, 1)}),
            (StepStarted("start", 1), {}),
            (StepFailed("start", 1), {}),
            (StepFailed("start", 1), {"failure": FAILURE}),
            (StepRetryScheduled("start", 1), {"failure": FAILURE}),
            (
                StepRetryScheduled("start", 1),
                {"failure": FAILURE, "follows": FinalReason.PERMANENT},
            ),
            (StepLost("start", 1), {"follows": Retry(1)}),
            (StepLost("start", 1), {"failure": FAILURE}),
        ):
            with pytest.raises(ValueError, match="nothing else has one"):
                await record_event(session, run.plan, run.id, event, **data)


async def test_a_failure_is_saved_with_its_reason(run: Saved) -> None:
    await run.send(StartRun())
    await run.send(StepStarted("start", 1))
    await run.send(StepLost("start", 1))
    await run.send(StepStarted("start", 2))
    decision = await run.send(StepFailed("start", 2))
    assert decision.execution.run is RunState.FAILED
    columns = "attempt, outcome, error_code, error_message, error_reference, final_reason"
    assert await run.rows("step_attempts", columns) == [
        (1, "lost", "lease_lost", "The worker was lost before this attempt ended.", None, None),
        (2, "failed", "node_failed", "It failed.", FAILURE.reference, "permanent"),
    ]


async def test_an_unknown_run(run: Saved) -> None:
    async with AsyncSession(run.engine) as session:
        with pytest.raises(RunNotFoundError):
            await load_execution(session, uuid4())
        with pytest.raises(RunNotFoundError):
            await record_event(session, run.plan, uuid4(), StartRun())


@pytest.mark.parametrize(
    ("statement", "constraint"),
    [
        ("UPDATE workflows SET revision = 0 WHERE id = :workflow", "ck_workflows_revision"),
        (
            'UPDATE workflows SET draft = \'{"id": "x", "name": "x"}\' WHERE id = :workflow',
            "ck_workflows_draft_id",
        ),
        (
            "DELETE FROM workflows WHERE id = :workflow",
            "fk_workflow_versions_workflow_id_workflows",
        ),
        (
            "INSERT INTO workflow_versions VALUES (:workflow, 1, (SELECT draft FROM workflows WHERE id = :workflow))",
            "ck_workflow_versions_definition_identity",
        ),
        (
            "INSERT INTO workflow_versions SELECT workflow_id, version, definition FROM workflow_versions WHERE workflow_id = :workflow",
            "pk_workflow_versions",
        ),
        ("UPDATE runs SET state = 'unknown' WHERE id = :run", "ck_runs_state"),
        ("UPDATE runs SET state = 'failed' WHERE id = :run", "ck_runs_finished_at"),
        ("UPDATE runs SET finished_at = now() WHERE id = :run", "ck_runs_finished_at"),
        (
            "UPDATE runs SET workflow_version = 9 WHERE id = :run",
            "fk_runs_workflow_id_workflow_versions",
        ),
        (
            "INSERT INTO runs SELECT gen_random_uuid(), workflow_id, workflow_version, state, input, idempotency_key FROM runs WHERE id = :run",
            "uq_runs_workflow_id",
        ),
        ("UPDATE steps SET state = 'unknown' WHERE run_id = :run", "ck_steps_state"),
        ("UPDATE steps SET state = 'reused' WHERE run_id = :run", "ck_steps_reused_from_run_id"),
        (
            "UPDATE steps SET reused_from_run_id = :run WHERE run_id = :run",
            "ck_steps_reused_from_run_id",
        ),
        (
            "UPDATE steps SET state = 'reused', reused_from_run_id = gen_random_uuid() WHERE run_id = :run",
            "fk_steps_reused_from",
        ),
        ("UPDATE runs SET idempotency_key = NULL WHERE id = :run", "ck_runs_recovery"),
        (
            "UPDATE runs SET recovers_run_id = id, origin_run_id = id WHERE id = :run",
            "recovery_links",
        ),
        ("UPDATE steps SET attempt = -1 WHERE run_id = :run", "ck_steps_attempt"),
        ("UPDATE steps SET retries = 2 WHERE run_id = :run", "ck_steps_retries"),
        ("UPDATE steps SET retries = -1 WHERE run_id = :run", "ck_steps_retries"),
        ("UPDATE steps SET state = 'waiting' WHERE run_id = :run", "ck_steps_retry_at"),
        ("UPDATE steps SET retry_at = now() WHERE run_id = :run", "ck_steps_retry_at"),
        (
            "UPDATE runs SET parked = true, state = 'cancelled', finished_at = now() WHERE id = :run",
            "ck_runs_parked",
        ),
        ("UPDATE runs SET error_code = 'deadline_exceeded' WHERE id = :run", "ck_runs_error_code"),
        (
            "UPDATE runs SET error_code = 'other', state = 'failed', finished_at = now() WHERE id = :run",
            "ck_runs_error_code",
        ),
        (
            "UPDATE step_attempts SET final_reason = 'permanent' WHERE run_id = :run",
            "ck_step_attempts_final_reason",
        ),
        (
            "UPDATE step_attempts SET outcome = 'retry_scheduled', finished_at = now(), error_code = 'timeout', error_message = 'x', final_reason = 'permanent' WHERE run_id = :run",
            "ck_step_attempts_final_reason",
        ),
        (
            "UPDATE step_attempts SET outcome = 'failed', finished_at = now(), error_code = 'timeout', error_message = 'x', final_reason = 'other' WHERE run_id = :run",
            "ck_step_attempts_final_reason",
        ),
        (
            "UPDATE step_attempts SET outcome = 'retry_scheduled', finished_at = now() WHERE run_id = :run",
            "ck_step_attempts_error",
        ),
        ("INSERT INTO steps VALUES (gen_random_uuid(), 'x', 'pending')", "fk_steps_run_id_runs"),
        (
            "INSERT INTO step_attempts VALUES (:run, 'ghost', 1, NULL, now(), NULL, :run, now())",
            "fk_step_attempts_run_id_steps",
        ),
        (
            "INSERT INTO step_attempts VALUES (:run, 'start', 2, NULL, now(), NULL, :run, now())",
            "uq_step_attempts_open",
        ),
        (
            "INSERT INTO step_attempts VALUES (:run, 'order', 0, NULL, now(), NULL, :run, now())",
            "ck_step_attempts_attempt",
        ),
        (
            "UPDATE step_attempts SET outcome = 'unknown', finished_at = now() WHERE run_id = :run",
            "ck_step_attempts_outcome",
        ),
        (
            "UPDATE step_attempts SET outcome = 'succeeded' WHERE run_id = :run",
            "ck_step_attempts_finished_at",
        ),
        (
            "UPDATE step_attempts SET outcome = 'failed', finished_at = now() WHERE run_id = :run",
            "ck_step_attempts_error",
        ),
        (
            "UPDATE step_attempts SET error_code = 'timeout', error_message = 'x' WHERE run_id = :run",
            "ck_step_attempts_error",
        ),
        (
            "UPDATE step_attempts SET outcome = 'failed', finished_at = now(), error_code = 'other', error_message = 'x' WHERE run_id = :run",
            "ck_step_attempts_error_code",
        ),
        (
            "UPDATE step_attempts SET lease_owner = NULL WHERE run_id = :run",
            "lease_owner",
        ),
        (
            "INSERT INTO step_outputs VALUES (:run, 'ghost', 'main', '1')",
            "fk_step_outputs_run_id_steps",
        ),
        (
            "INSERT INTO run_events VALUES (:run, 1, 'run_started', NULL, NULL, now())",
            "pk_run_events",
        ),
        (
            "INSERT INTO run_events VALUES (:run, 0, 'run_started', NULL, NULL, now())",
            "ck_run_events_sequence",
        ),
        (
            "INSERT INTO run_events VALUES (:run, 9, 'unknown', NULL, NULL, now())",
            "ck_run_events_type",
        ),
        (
            "INSERT INTO run_events VALUES (:run, 9, 'step_started', NULL, NULL, now())",
            "ck_run_events_step",
        ),
        (
            "INSERT INTO run_events VALUES (:run, 9, 'step_started', 'start', NULL, now())",
            "ck_run_events_step",
        ),
        (
            "INSERT INTO run_events VALUES (:run, 9, 'step_started', 'ghost', 1, now())",
            "fk_run_events_step",
        ),
        ("INSERT INTO run_reviews VALUES (:run, 'open', '')", "ck_run_reviews_status"),
        (
            "INSERT INTO run_reviews VALUES (:run, 'ignored', repeat('x', 2001))",
            "ck_run_reviews_note",
        ),
        (
            "INSERT INTO run_reviews VALUES (gen_random_uuid(), 'ignored', '')",
            "fk_run_reviews_run_id_runs",
        ),
    ],
)
async def test_the_database_refuses_impossible_rows(
    run: Saved, statement: str, constraint: str
) -> None:
    await run.send(StartRun())
    await run.send(StepStarted("start", 1))
    ids = {"workflow": UUID(run.plan.definition.id), "run": run.id}
    used = {name: value for name, value in ids.items() if f":{name}" in statement}
    async with run.engine.connect() as connection:
        with pytest.raises(IntegrityError) as caught:
            await connection.execute(text(statement), used)
    assert f'"{constraint}"' in str(caught.value.orig)


async def test_deleting_a_run_leaves_nothing_of_it(run: Saved) -> None:
    await run.send(StartRun())
    await run.run_step("start")
    async with run.engine.begin() as connection:
        review = text("INSERT INTO run_reviews VALUES (:id, 'ignored', '')")
        await connection.execute(review, {"id": run.id})
        await connection.execute(text("DELETE FROM runs WHERE id = :id"), {"id": run.id})
    assert await run.everything() == [[]] * len(TABLES)
