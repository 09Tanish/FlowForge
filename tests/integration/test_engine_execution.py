"""Whole runs with the real engine, the real API and the real database."""

import asyncio
import time
from collections.abc import Mapping
from typing import Any
from uuid import uuid4

import pytest
from engines import Parts, Runs, chain, node, running, workflow
from helpers import published, start

from flowforge_core.failures import FailureCode, NodeError
from flowforge_engine.config import EngineSettings
from flowforge_engine.handlers import BUILTIN_HANDLERS, Handler, Handlers, Task
from flowforge_shared import runs as saved_runs

ORDER = workflow(
    node("is_large", "condition", field="total", operator="greater_than", value=1000),
    node("high", "map_fields", fields={"review": "number"}),
    node("normal", "map_fields", fields={"accepted": "number"}),
    node("join", "merge"),
    node("record"),
    edges=[
        "start is_large",
        "is_large:true high",
        "is_large:false normal",
        "high join",
        "normal join",
        "join record",
    ],
)
PARALLEL = workflow(
    *(node(f"p{i}", "constant", value=i) for i in range(6)),
    node("join", "merge"),
    # Not in the order of the names, to see that the edges decide.
    edges=[*(f"start p{i}" for i in range(6)), *(f"p{i} join" for i in (3, 1, 5, 0, 4, 2))],
)


def replacing(run: Any, *, kind: str = "pass_through", repeatable: bool = True) -> Handlers:
    return {**BUILTIN_HANDLERS, (f"core.{kind}", 1): Handler(run, repeatable)}


async def test_a_basic_transformation(runs: Runs, engine_settings: EngineSettings) -> None:
    body = workflow(
        node("map", "map_fields", fields={"id": "number"}),
        node("end"),
        edges=["start map", "map end"],
    )
    run_id = await runs.submit(body, {"number": "A-1", "other": 1})
    async with running(engine_settings):
        assert await runs.finish(run_id) == "succeeded"
    assert await runs.outputs(run_id) == {
        "start": {"number": "A-1", "other": 1},
        "map": {"id": "A-1"},
        "end": {"id": "A-1"},
    }


@pytest.mark.parametrize(
    ("total", "taken", "result"),
    [(1250, "high", {"review": "A-1"}), (80, "normal", {"accepted": "A-1"})],
)
async def test_a_condition_chooses_one_path(
    runs: Runs, engine_settings: EngineSettings, total: int, taken: str, result: Any
) -> None:
    run_id = await runs.submit(ORDER, {"number": "A-1", "total": total})
    async with running(engine_settings):
        assert await runs.finish(run_id) == "succeeded"
    steps = await runs.steps(run_id)
    assert steps[taken] == ("succeeded", 1)
    (skipped,) = {"high", "normal"} - {taken}
    assert steps[skipped] == ("skipped", 0)
    assert (await runs.outputs(run_id))["record"] == [result]


async def test_a_merge_waits_for_every_branch(runs: Runs, engine_settings: EngineSettings) -> None:
    def slow_constant(task: Task) -> Mapping[str, Any]:
        time.sleep(0.05 * (6 - task.settings.value))  # The last one is the quickest.
        return {"main": task.settings.value}

    run_id = await runs.submit(PARALLEL)
    settings = engine_settings.model_copy(update={"engine_concurrency": 6})
    async with running(settings, replacing(slow_constant, kind="constant")):
        assert await runs.finish(run_id) == "succeeded"
    assert (await runs.outputs(run_id))["join"] == [3, 1, 5, 0, 4, 2]
    query = """
        SELECT max(b.finished_at) < min(j.started_at), max(b.started_at) < min(b.finished_at)
        FROM step_attempts b, step_attempts j WHERE b.node_id LIKE 'p%' AND j.node_id = 'join'
    """
    assert await runs.rows(query) == [(True, True)]  # It waited, and they overlapped.


async def test_invalid_data_fails_the_run_and_stops_what_follows(
    runs: Runs, engine_settings: EngineSettings
) -> None:
    run_id = await runs.submit(ORDER, {"number": "A-1", "total": "a private value"})
    async with running(engine_settings):
        assert await runs.finish(run_id) == "failed"
    steps = await runs.steps(run_id)
    assert steps["start"] == ("succeeded", 1)
    assert steps["is_large"] == ("failed", 1)
    assert {steps[n] for n in ("high", "normal", "join", "record")} == {("cancelled", 0)}
    error = (await runs.step(run_id, "is_large"))["last_attempt"]["error"]
    assert error.pop("reference")
    assert error == {
        "code": "invalid_input_type",
        "message": "The field 'total' isn't a number, so it can't be compared.",
    }


def raise_private(_: Task) -> Mapping[str, Any]:
    raise RuntimeError("a private value")


def raise_stable(_: Task) -> Mapping[str, Any]:
    raise NodeError(FailureCode.NODE_FAILED, "Known problem.")


def hang(_: Task) -> Mapping[str, Any]:
    time.sleep(1)
    return {}


@pytest.mark.parametrize(
    ("run", "code"),
    [
        (raise_private, "node_failed"),
        (raise_stable, "node_failed"),
        (hang, "timeout"),
        (lambda _: {"main": {1}}, "invalid_output"),
        (lambda _: {"other": 1}, "invalid_output"),
        (lambda _: {"main": "x" * 2000}, "output_too_large"),
    ],
)
async def test_a_failing_node_gets_a_stable_code(
    runs: Runs,
    engine_settings: EngineSettings,
    caplog: pytest.LogCaptureFixture,
    run: Any,
    code: str,
) -> None:
    limits = {"engine_step_timeout_seconds": 0.3, "engine_max_data_bytes": 1024}
    run_id = await runs.submit(chain(2))
    async with running(engine_settings.model_copy(update=limits), replacing(run)):
        assert await runs.finish(run_id) == "failed"
    step = await runs.step(run_id, "s00000")
    error = step["last_attempt"]["error"]
    assert error["code"] == code
    assert error["reference"] in {str(vars(r).get("reference")) for r in caplog.records}
    assert "private" not in str(error)
    assert step["outputs"] == []
    assert (await runs.steps(run_id))["s00001"] == ("cancelled", 0)


async def test_the_inputs_of_a_step_are_limited_together(
    runs: Runs, engine_settings: EngineSettings
) -> None:
    body = workflow(
        node("a", "constant", value="x" * 600),
        node("b", "constant", value="y" * 600),
        node("join", "merge"),
        edges=["start a", "start b", "a join", "b join"],
    )
    run_id = await runs.submit(body)
    async with running(engine_settings.model_copy(update={"engine_max_data_bytes": 1024})):
        assert await runs.finish(run_id) == "failed"
    failed = await runs.step(run_id, "join")
    assert failed["last_attempt"]["error"]["code"] == "input_too_large"


async def test_a_merge_can_have_very_many_inputs(
    runs: Runs, engine_settings: EngineSettings
) -> None:
    names = [f"p{i:04}" for i in range(9_998)]
    edges = [*(f"start {name}" for name in names), *(f"{name} join" for name in names)]
    run_id = await runs.submit(workflow(*map(node, names), node("join", "merge"), edges=edges))
    # Executing them all takes minutes, so only the last step is real.
    await runs.rows(
        "WITH done AS (UPDATE steps SET state = 'succeeded', attempt = 1 WHERE node_id <> 'join'"
        " RETURNING run_id, node_id), sent AS (INSERT INTO step_outputs"
        " (run_id, node_id, port, data)"
        " SELECT run_id, node_id, 'main', to_json(node_id) FROM done)"
        " UPDATE runs SET state = 'running', started_at = now() RETURNING id"
    )
    await runs.rows("UPDATE steps SET state = 'ready' WHERE node_id = 'join' RETURNING node_id")
    async with running(engine_settings):
        await runs.wait(lambda: runs.has_ended(run_id))
    ((data,),) = await runs.rows("SELECT data FROM step_outputs WHERE node_id = 'join'")
    assert data == names


async def test_a_type_without_a_handler_fails(runs: Runs, engine_settings: EngineSettings) -> None:
    known = {key: h for key, h in BUILTIN_HANDLERS.items() if key[0] != "core.pass_through"}
    run_id = await runs.submit(chain(1))
    async with running(engine_settings, known):
        assert await runs.finish(run_id) == "failed"
    step = await runs.step(run_id, "s00000")
    assert step["last_attempt"]["error"]["code"] == "unsupported_node"


async def test_running_steps_may_finish_after_a_failure(
    runs: Runs, engine_settings: EngineSettings
) -> None:
    def slow_or_failing(task: Task) -> Mapping[str, Any]:
        if task.settings.value == "fail":
            time.sleep(0.2)  # So that the other one is running by then.
            raise RuntimeError
        time.sleep(0.6)
        return {"main": "finished"}

    body = workflow(
        node("bad", "constant", value="fail"),
        node("good", "constant", value="ok"),
        node("next"),
        edges=["start bad", "start good", "good next"],
    )
    run_id = await runs.submit(body)
    async with running(engine_settings, replacing(slow_or_failing, kind="constant")):
        assert await runs.finish(run_id) == "failed"
    steps = await runs.steps(run_id)
    assert (steps["good"], steps["next"]) == (("succeeded", 1), ("cancelled", 0))
    assert (await runs.outputs(run_id))["good"] == "finished"


async def test_cancelling_a_running_run(runs: Runs, engine_settings: EngineSettings) -> None:
    def slow(task: Task) -> Mapping[str, Any]:
        time.sleep(0.5)
        return {"main": task.inputs["main"]}

    run_id = await runs.submit(chain(3))
    async with running(engine_settings, replacing(slow)):
        await runs.wait_for_step(run_id, "s00001", "running")
        for _ in range(3):  # Repeating it is safe.
            response = await runs.api.post(f"/runs/{run_id}/cancel")
            assert (response.status_code, response.json()["state"]) == (200, "cancelled")
        before = await runs.rows("SELECT * FROM run_events ORDER BY sequence")
        await asyncio.sleep(1)  # The step ends in the meantime.
        assert await runs.rows("SELECT * FROM run_events ORDER BY sequence") == before
    assert await runs.finish(run_id) == "cancelled"
    assert await runs.steps(run_id) == {
        "start": ("succeeded", 1),
        "s00000": ("succeeded", 1),
        "s00001": ("cancelled", 1),
        "s00002": ("cancelled", 0),
    }
    assert "s00001" not in await runs.outputs(run_id)


async def test_cancelling_a_pending_and_a_finished_run(
    runs: Runs, engine_settings: EngineSettings
) -> None:
    pending, finished = await runs.submit(chain(1)), await runs.submit(chain(1))
    assert (await runs.api.post(f"/runs/{pending}/cancel")).json()["state"] == "cancelled"
    async with running(engine_settings):
        assert await runs.finish(finished) == "succeeded"
    assert {state for state, _ in (await runs.steps(pending)).values()} == {"cancelled"}
    response = await runs.api.post(f"/runs/{finished}/cancel")
    assert (response.status_code, response.json()["error"]["code"]) == (409, "run_finished")
    assert (await runs.api.post(f"/runs/{uuid4()}/cancel")).status_code == 404


async def test_cancelling_at_any_moment(runs: Runs, engine_settings: EngineSettings) -> None:
    ids = [await runs.submit(chain(8)) for _ in range(12)]

    async def cancel(run_id: str, seconds: float) -> int:
        await asyncio.sleep(seconds)
        return (await runs.api.post(f"/runs/{run_id}/cancel")).status_code

    async with running(engine_settings):
        codes = await asyncio.gather(*(cancel(run_id, i * 0.08) for i, run_id in enumerate(ids)))
        states = [await runs.finish(run_id) for run_id in ids]
    for code, state in zip(codes, states, strict=True):
        assert (code, state) in {(200, "cancelled"), (409, "succeeded")}


async def test_many_runs_with_several_engines(runs: Runs, engine_settings: EngineSettings) -> None:
    """One engine is the plan, but a second one, as during a deployment, must do no harm."""
    workflow_id = await published(runs.api, ORDER)
    totals = [500, 2000] * 10
    created = await asyncio.gather(
        *(start(runs.api, workflow_id, input={"number": n, "total": n}) for n in totals)
    )
    async with running(engine_settings), running(engine_settings), running(engine_settings):
        states = [await runs.finish(run["id"]) for run in created]
    assert set(states) == {"succeeded"}
    repeated = "SELECT count(*) FROM step_attempts WHERE attempt > 1 OR outcome <> 'succeeded'"
    assert await runs.rows(repeated) == [(0,)]


async def test_a_long_run_does_not_delay_a_short_one(
    runs: Runs, engine_settings: EngineSettings
) -> None:
    long, short = await runs.submit(chain(300)), await runs.submit(chain(3))
    async with running(engine_settings):
        assert await runs.finish(short) == "succeeded"
        assert (await runs.read(long))["state"] == "running"
        assert await runs.finish(long, seconds=60) == "succeeded"


async def test_the_state_is_remembered_with_parallel_steps(
    runs: Runs, engine_settings: EngineSettings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Loading it for every result made a wide run four times slower than a chain."""
    loads = 0
    load = saved_runs.load_execution

    async def counted(*args: Any) -> Any:
        nonlocal loads
        loads += 1
        return await load(*args)

    monkeypatch.setattr(saved_runs, "load_execution", counted)
    names = [f"p{i:03}" for i in range(100)]
    edges = [f"start {name}" for name in names]
    run_id = await runs.submit(workflow(*(node(name) for name in names), edges=edges))
    async with running(engine_settings):
        assert await runs.finish(run_id) == "succeeded"
    assert loads < 20  # Of about 200 events.


async def test_steps_are_claimed_in_a_fixed_order(
    runs: Runs, engine_settings: EngineSettings
) -> None:
    first = await runs.submit(PARALLEL)
    second = await runs.submit(PARALLEL)
    parts = Parts(runs.database, engine_settings)
    await parts.orchestrator.start_next_run()
    await parts.orchestrator.start_next_run()
    await parts.complete("start", "start")
    claims = [await parts.claim() for _ in range(12)]
    assert [(str(c.run_id), c.node) for c in claims] == [
        (run_id, f"p{i}") for i in range(6) for run_id in (first, second)
    ]
    assert await parts.worker.claim() is None


async def test_the_step_is_saved_as_running_before_it_is_executed(
    runs: Runs, engine_settings: EngineSettings
) -> None:
    run_id = await runs.submit(chain(1))
    parts = Parts(runs.database, engine_settings)
    await parts.orchestrator.start_next_run()
    claim = await parts.claim()
    assert (await runs.steps(run_id))["start"] == ("running", 1)
    owner = "SELECT lease_owner, lease_expires_at > now() FROM step_attempts"
    assert await runs.rows(owner) == [(parts.worker.owner, True)]
    # No transaction is open while the node works.
    idle = """
        SELECT count(*) FROM pg_stat_activity
        WHERE datname = 'engine_test' AND state LIKE 'idle in transaction%'
    """
    assert await runs.rows(idle) == [(0,)]
    await parts.worker._handle(claim)
    assert (await runs.steps(run_id))["start"] == ("succeeded", 1)


async def test_inspecting_a_step(runs: Runs, engine_settings: EngineSettings) -> None:
    body = workflow(
        node("long", "constant", value="é" * 20_000),
        node("short", "constant", value={"a": 1}),
        node("join", "merge"),
        edges=["start long", "start short", "short join", "long join"],
    )
    run_id = await runs.submit(body)
    async with running(engine_settings):
        assert await runs.finish(run_id) == "succeeded"
    step = await runs.step(run_id, "join")
    assert (step["name"], step["type"], step["state"]) == ("join", "core.merge", "succeeded")
    assert [(a["attempt"], a["outcome"]) for a in step["attempts"]] == [(1, "succeeded")]
    small, large = step["inputs"]
    assert small == {
        "port": "main",
        "source": "short",
        "source_port": "main",
        "size_bytes": 7,
        "text": '{"a":1}',
        "is_complete": True,
    }
    assert (large["source"], large["size_bytes"], large["is_complete"]) == ("long", 40_002, False)
    assert len(large["text"]) == 16 * 1024
    assert step["input_count"] == 2
    assert step["outputs"][0]["is_complete"] is False
    listed = (await runs.api.get("/runs")).json()["items"][0]
    assert (listed["workflow_name"], listed["step_counts"]) == ("Example", {"succeeded": 4})
    missing = await runs.api.get(f"/runs/{run_id}/steps/ghost")
    assert (missing.status_code, missing.json()["error"]["code"]) == (404, "step_not_found")
    missing = await runs.api.get(f"/runs/{uuid4()}/steps/ghost")
    assert missing.json()["error"]["code"] == "run_not_found"
