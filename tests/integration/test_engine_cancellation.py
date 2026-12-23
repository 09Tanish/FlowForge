"""Every valid run can be cancelled, also if this release no longer knows its node types."""

import asyncio
from typing import Any
from uuid import UUID

import pytest
from engines import Parts, Runs, chain, expire, hide_type, running

from flowforge_engine.config import EngineSettings
from flowforge_engine.storage import UnusableRunError

KNOWN = '"type"\\:"core.pass_through","type_version"\\:1'  # \\: is a colon for SQLAlchemy.
TYPE = KNOWN.replace("pass_through", "removed")
VERSION = KNOWN[:-1] + "9"


def replace(before: str, after: str) -> str:
    return f"replace(definition::text, '{before}', '{after}')"


async def cancel(runs: Runs, run_id: str) -> tuple[int, str]:
    response = await runs.api.post(f"/runs/{run_id}/cancel")
    body = response.json()
    return response.status_code, body.get("state") or body["error"]["code"]


async def history(runs: Runs, run_id: str) -> list[Any]:
    """Everything that is saved about a run."""
    tables = ("runs", "steps", "step_attempts", "step_outputs", "run_events")
    return [
        await runs.rows(
            f"SELECT * FROM {table} WHERE {'id' if table == 'runs' else 'run_id'} = :id "  # noqa: S608
            "ORDER BY 1, 2, 3",
            id=UUID(run_id),
        )
        for table in tables
    ]


@pytest.mark.parametrize("gone", [TYPE, VERSION], ids=["type", "version"])
async def test_a_run_with_a_missing_node_can_be_cancelled(
    runs: Runs, engine_settings: EngineSettings, gone: str
) -> None:
    """No engine is running here, so this also proves that none is needed."""
    run_id = await runs.submit(chain(4), {"kept": True})
    old = Parts(runs.database, engine_settings)  # Of the release that knew the node.
    await old.orchestrator.start_next_run()
    await old.complete("start", "s00000")
    claim = await old.claim()
    outputs = {"start": {"kept": True}, "s00000": {"kept": True}}
    await hide_type(runs, run_id, replace(KNOWN, gone))
    new = Parts(runs.database, engine_settings)
    await expire(runs)
    with pytest.raises(UnusableRunError):  # The new release can't continue it.
        await new.orchestrator.end_next_lost_attempt()

    assert await cancel(runs, run_id) == (200, "cancelled")
    assert await runs.steps(run_id) == {
        "start": ("succeeded", 1),
        "s00000": ("succeeded", 1),
        "s00001": ("cancelled", 1),
        "s00002": ("cancelled", 0),
        "s00003": ("cancelled", 0),
    }
    assert await runs.outputs(run_id) == outputs
    attempt = (await runs.step(run_id, "s00001"))["last_attempt"]
    assert (attempt["outcome"], attempt["error"]) == ("cancelled", None)
    assert attempt["finished_at"]
    events = await runs.rows("SELECT type FROM run_events ORDER BY sequence")
    assert [kind for (kind,) in events][-2:] == ["step_started", "run_cancelled"]

    # Repeating it and late results change nothing.
    before = await history(runs, run_id)
    assert await cancel(runs, run_id) == (200, "cancelled")
    await old.worker.record(claim, {"main": "late"}, None)
    assert await history(runs, run_id) == before
    await hide_type(runs, run_id, replace(gone, KNOWN))
    await runs.check(run_id)


async def test_a_pending_run_with_a_missing_node_can_be_cancelled(
    runs: Runs, engine_settings: EngineSettings
) -> None:
    run_id = await runs.submit(chain(1))
    await hide_type(runs, run_id)
    async with running(engine_settings):
        await asyncio.sleep(0.3)
        assert (await runs.read(run_id))["state"] == "pending"
        assert await cancel(runs, run_id) == (200, "cancelled")


async def test_even_an_unreadable_definition_does_not_prevent_it(
    runs: Runs, engine_settings: EngineSettings
) -> None:
    run_id = await runs.submit(chain(1))
    await hide_type(runs, run_id, "definition::jsonb - 'nodes' || '{\"schema_version\": 99}'")
    assert await cancel(runs, run_id) == (200, "cancelled")


async def test_a_cancelled_run_stays_cancelled_after_deployments(
    runs: Runs, engine_settings: EngineSettings
) -> None:
    """The node type disappears, the run is cancelled, and the type comes back."""
    run_id = await runs.submit(chain(3))
    old = Parts(runs.database, engine_settings)
    await old.orchestrator.start_next_run()
    await old.complete("start")
    await old.claim()
    await hide_type(runs, run_id, replace(KNOWN, TYPE))
    async with running(engine_settings):
        await expire(runs)
        await asyncio.sleep(0.3)
        assert await cancel(runs, run_id) == (200, "cancelled")
    before = await history(runs, run_id)
    await hide_type(runs, run_id, replace(TYPE, KNOWN))
    async with running(engine_settings):
        assert await runs.finish(await runs.submit(chain(2))) == "succeeded"
    assert await history(runs, run_id) == before
    await runs.check(run_id)


@pytest.mark.parametrize("known", [True, False], ids=["known", "missing"])
async def test_cancelling_while_the_last_step_ends(
    runs: Runs, engine_settings: EngineSettings, *, known: bool
) -> None:
    """Exactly one of them wins, whether or not the API knows the node type."""
    parts = Parts(runs.database, engine_settings)
    seen = set()
    for number in range(24):
        run_id = await runs.submit(chain(1), {"number": number})
        await parts.orchestrator.start_next_run()
        await parts.complete("start")
        claim = await parts.claim()
        if not known:
            await hide_type(runs, run_id, replace(KNOWN, TYPE))

        # At first the result is clearly earlier, and at the end the cancellation.
        lead = (number - 12) * 0.005

        async def complete(claim: Any = claim, wait: float = max(0, lead)) -> None:
            await asyncio.sleep(wait)
            await parts.worker.record(claim, {"main": "result"}, None)

        async def stop(run_id: str = run_id, wait: float = max(0, -lead)) -> Any:
            await asyncio.sleep(wait)
            return await cancel(runs, run_id)

        answer, _ = await asyncio.gather(stop(), complete())
        state = (await runs.read(run_id))["state"]
        has_output = "s00000" in await runs.outputs(run_id)
        assert (answer, state, has_output) in [
            ((200, "cancelled"), "cancelled", False),
            ((409, "run_finished"), "succeeded", True),
        ]
        seen.add(state)
        await hide_type(runs, run_id, replace(TYPE, KNOWN))
        await runs.check(run_id)
    assert seen == {"cancelled", "succeeded"}, "both orders should have happened"
