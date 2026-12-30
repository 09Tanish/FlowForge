"""Decision 0012: very many due retries and new runs share the places and the turns."""

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from itertools import pairwise
from typing import Any
from uuid import UUID

import pytest
from engines import ALL_DUE, Parts, Runs, chain, copy_run, fan_out, node, play, using, workflow
from nodes import Outside, call
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from flowforge_engine.config import EngineSettings
from flowforge_engine.dispatcher import WAITING_IN_TURN
from flowforge_engine.handlers import BUILTIN_HANDLERS
from flowforge_engine.messages import StepMessage

pytestmark = pytest.mark.usefixtures("nothing_remains", "retries_enabled")

ACTIVE = "SELECT count(*) FROM runs WHERE state = 'running' AND NOT parked"
RETRY = workflow(
    call("call", "service_failed", max_retries=1),
    node("after"),
    edges=["start call", "call after"],
    limits={"deadline_seconds": 3600},
)
Limited = Callable[..., Parts]


@pytest.fixture
def limited(runs: Runs, engine_settings: EngineSettings, outside: Outside) -> Limited:
    """An engine with other limits."""

    def create(**limits: int) -> Parts:
        settings = engine_settings.model_copy(update={"engine_lease_seconds": 60, **limits})
        return Parts(runs.database, settings, {**BUILTIN_HANDLERS, **outside.handlers()})

    return create


async def parked(runs: Runs, parts: Parts, number: int) -> None:
    """Runs that wait for a retry, all of which are due."""
    run_id = await runs.submit(RETRY)
    assert await parts.orchestrator.start_next_run()
    await parts.complete("start", "call")
    await copy_run(runs, run_id, number - 1)
    await runs.rows(ALL_DUE)
    assert await runs.rows("SELECT count(*) FROM runs WHERE parked") == [(number,)]


async def active_and_due(runs: Runs, parts: Parts) -> str:
    """A run with a due retry that is active anyway, because of another step."""
    body = workflow(
        call("call", "service_failed", max_retries=1),
        node("other"),
        edges=["start call", "start other"],
    )
    run_id = await runs.submit(body)
    assert await parts.orchestrator.start_next_run()
    for name in ("start", "call"):
        claim = await parts.worker.claim(StepMessage(run_id=UUID(run_id), node_id=name, attempt=1))
        assert claim
        await parts.worker._handle(claim)
    due = "UPDATE steps SET retry_at = now() WHERE state = 'waiting' AND run_id = :id"
    await runs.rows(due, id=UUID(run_id))
    return run_id


async def active(runs: Runs) -> int:
    return int((await runs.rows(ACTIVE))[0][0])


async def cancel_one(runs: Runs, condition: str = "NOT parked") -> None:
    """Make one place free."""
    query = f"SELECT id FROM runs WHERE state = 'running' AND {condition} LIMIT 1"  # noqa: S608
    ((run_id,),) = await runs.rows(query)
    assert (await runs.api.post(f"/runs/{run_id}/cancel")).status_code == 200


async def test_due_retries_wait_for_a_place(runs: Runs, limited: Limited) -> None:
    parts = limited(engine_max_active_runs=5)
    await parked(runs, parts, 9)
    assert not await parts.orchestrator.wake_due_steps()
    assert await active(runs) == 5
    await parts.orchestrator.wake_due_steps()
    assert await active(runs) == 5
    for _ in range(2):
        await cancel_one(runs)
    await parts.orchestrator.wake_due_steps()
    assert await active(runs) == 5
    for (run_id,) in await runs.rows("SELECT id FROM runs WHERE state = 'running'"):
        await play(runs, parts, str(run_id))


async def test_free_places_go_to_new_and_parked_runs_in_turn(runs: Runs, limited: Limited) -> None:
    parts = limited(engine_max_active_runs=4)
    await parked(runs, parts, 12)
    for _ in range(8):
        await runs.submit(chain(1))
    while await parts.orchestrator.work():
        pass
    kinds = "SELECT count(*) FROM runs WHERE state = 'pending'"
    filled = [(await runs.rows(kinds))[0][0]]
    assert await active(runs) == 4
    assert filled == [6], "both kinds get half of what is free at the beginning"
    for _ in range(8):
        await cancel_one(runs)
        for _ in range(2):  # Whoever has its turn. The other one doesn't get it by looking again.
            await parts.orchestrator.work()
        assert await active(runs) == 4
        filled.append((await runs.rows(kinds))[0][0])
    # One place after another: a new run gets each second one, and so does a parked one.
    steps = [before - after for before, after in pairwise(filled)]
    assert steps in ([0, 1] * 4, [1, 0] * 4)


async def test_nobody_saves_up_places(runs: Runs, limited: Limited) -> None:
    """Whoever was alone and got everything doesn't owe anything to those who come later."""
    parts = limited(engine_max_active_runs=6)
    pending = "SELECT count(*) FROM runs WHERE state = 'pending'"
    await parked(runs, parts, 20)
    await parts.orchestrator.wake_due_steps()  # Six parked runs, and nobody else.
    for _ in range(9):
        await runs.submit(chain(1))
    for _ in range(4):
        await cancel_one(runs)
    while await parts.orchestrator.work():
        pass
    assert await runs.rows(pending) == [(7,)], "two of four places"
    await runs.rows("UPDATE steps SET retry_at = now() + interval '1 h' WHERE state = 'waiting'")
    for _ in range(4):
        await cancel_one(runs)
    while await parts.orchestrator.work():
        pass
    assert await runs.rows(pending) == [(3,)], "all four, because no retry is due"
    await runs.rows(ALL_DUE)
    for _ in range(4):
        await cancel_one(runs)
    while await parts.orchestrator.work():
        pass
    assert await runs.rows(pending) == [(1,)], "two of four places again"


async def test_whoever_was_ahead_owes_nothing_after_the_others_have_gone(
    runs: Runs, limited: Limited
) -> None:
    parts = limited(engine_max_active_runs=4)
    pending = "SELECT count(*) FROM runs WHERE state = 'pending'"
    await parked(runs, limited(), 12)
    await runs.submit(chain(1))
    while await parts.orchestrator.work():  # Two for parked runs, one for the new one.
        pass
    await parts.orchestrator.wake_due_steps()  # The last one, because nobody new waits.
    assert await active(runs) == 4
    for _ in range(2):
        await runs.submit(chain(1))
        await cancel_one(runs)
    while await parts.orchestrator.work():
        pass
    assert await runs.rows(pending) == [(1,)], "one of two places"


async def test_the_retry_of_an_active_run_is_no_place_for_a_parked_one(
    runs: Runs, limited: Limited
) -> None:
    before, parts = limited(), limited(engine_max_active_runs=4)
    pending = "SELECT count(*) FROM runs WHERE state = 'pending'"
    await parked(runs, before, 9)
    await active_and_due(runs, before)
    for _ in range(6):
        await runs.submit(chain(1))
    while await parts.orchestrator.work():
        pass
    assert await active(runs) == 4
    assert await runs.rows(pending) == [(4,)], "one place for a parked run, and two for new ones"
    await cancel_one(runs)
    await parts.orchestrator.work()
    assert await runs.rows(pending) == [(4,)], "now it is the turn of a parked one"


async def test_looking_behind_parked_runs(
    runs: Runs, limited: Limited, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It takes what is due in active runs, one after the other, and leaves everything else."""
    monkeypatch.setattr("flowforge_engine.orchestrator.MAX_WOKEN_TOGETHER", 1)
    parts = limited(engine_max_active_runs=5, engine_poll_seconds=0)
    await parked(runs, parts, 3)
    names = ("busy", "due", "later", "expired", "next")
    ids = {name: await active_and_due(runs, parts) for name in names}
    due = "UPDATE steps SET retry_at = now() - make_interval(secs => :ago) WHERE state = 'waiting'"
    await runs.rows(due, ago=1000)
    ago = {"busy": 50, "due": 40, "later": -3600, "expired": 45, "next": 30}
    for name, seconds in ago.items():
        await runs.rows(f"{due} AND run_id = :id", ago=seconds, id=UUID(ids[name]))
    expired = "UPDATE runs SET deadline_at = now() WHERE id = :id"
    await runs.rows(expired, id=UUID(ids["expired"]))

    async def ready() -> set[str]:
        states = {name: (await runs.steps(run_id))["call"][0] for name, run_id in ids.items()}
        return {name for name, state in states.items() if state == "ready"}

    async with using(runs, ids["busy"]):
        assert not await parts.orchestrator.wake_due_steps()
        assert set(parts.orchestrator._overdue) == {UUID(ids["busy"])}
        assert await ready() == set()
        await parts.orchestrator.wake_due_steps()
        assert await ready() == {"due"}
        parts.storage.settings = parts.storage.settings.model_copy(
            update={"engine_poll_seconds": 60}
        )
        await parts.orchestrator.wake_due_steps()
        assert await ready() == {"due", "next"}
    again = await active_and_due(runs, limited(engine_max_active_runs=50))
    await parts.orchestrator.wake_due_steps()  # Not in every round, because this search is slow.
    assert (await runs.steps(again))["call"][0] == "waiting"
    parts.orchestrator._look_in_active_at = 0
    await parts.orchestrator.wake_due_steps()
    assert (await runs.steps(again))["call"][0] == "ready"
    parts.orchestrator._look_in_active_at = 0
    await parts.orchestrator.wake_due_steps()
    async with using(runs, ids["later"]):
        parts.orchestrator._look_in_active_at = 0
        await parts.orchestrator.wake_due_steps()
        assert set(parts.orchestrator._overdue) == {UUID(ids["busy"])}


async def test_a_new_run_that_cannot_start_takes_no_places(runs: Runs, limited: Limited) -> None:
    parts = limited(engine_max_active_runs=4)
    await parked(runs, parts, 6)
    parts.storage.set_aside(UUID(await runs.submit(chain(1))))
    await parts.orchestrator.wake_due_steps()
    assert await active(runs) == 4


async def test_an_active_run_needs_no_place_for_its_retry(runs: Runs, limited: Limited) -> None:
    """Not even behind more parked ones than are looked at together."""
    parts = limited(engine_max_active_runs=1)
    await parked(runs, parts, 150)
    await runs.rows("UPDATE steps SET retry_at = now() - interval '1 h' WHERE state = 'waiting'")
    run_id = await active_and_due(runs, parts)
    assert await active(runs) == 1
    more = await parts.orchestrator.wake_due_steps()
    assert not more, "nothing can be done before a run has ended"
    assert (await runs.steps(run_id))["call"] == ("ready", 1)
    assert await active(runs) == 1


async def test_what_happens_to_a_run_without_a_place(runs: Runs, limited: Limited) -> None:
    """It can be cancelled, and its deadline ends it."""
    parts = limited(engine_max_active_runs=1)
    await parked(runs, parts, 3)
    await parts.orchestrator.wake_due_steps()
    await cancel_one(runs, "parked")
    await runs.rows("UPDATE runs SET deadline_at = now() WHERE parked AND state = 'running'")
    assert await parts.orchestrator.expire_next_run()
    ended = await runs.rows("SELECT id, state FROM runs WHERE finished_at IS NOT NULL")
    assert {state for _, state in ended} == {"cancelled", "failed"}
    for run_id, _ in ended:
        await runs.check(str(run_id))


async def beside(runs: Runs, parts: Parts, retries: int, others: int) -> set[UUID]:
    """Ready retries of runs that have waited long, and ready steps of runs that just had a turn."""
    await parked(runs, parts, retries)
    await runs.rows("UPDATE runs SET claimed_at = now() - interval '1 h'")
    await parts.orchestrator.wake_due_steps()
    woken = {run_id for (run_id,) in await runs.rows("SELECT id FROM runs")}
    if others:
        new = await runs.submit(chain(1))
        assert await parts.orchestrator.start_next_run()
        message = StepMessage(run_id=UUID(new), node_id="start", attempt=1)
        claim = await parts.worker.claim(message)
        assert claim
        await parts.worker._handle(claim)
        await copy_run(runs, new, others - 1)
    return woken


@pytest.mark.parametrize("places", [1, 2, 3, 20])
async def test_retries_and_other_steps_take_turns(
    runs: Runs, limited: Limited, places: int
) -> None:
    """Also over several passes, and with only one free place in each."""
    parts = limited(engine_dispatch_batch=places, engine_dispatch_backlog=1000)
    woken = await beside(runs, parts, 30, 30)
    kinds: list[bool] = []
    seen = set()
    while len(kinds) < 24:
        found = [waiting.message for waiting in await parts.dispatcher.find()]
        assert len(found) == places
        await parts.dispatcher.record(found)
        kinds += [message.run_id in woken for message in found]
        seen |= {message.run_id for message in found}
    assert len(seen) == len(kinds), "each run has one step to send"
    assert all(before != after for before, after in pairwise(kinds))


@pytest.mark.parametrize(("retries", "others"), [(8, 0), (1, 8), (8, 1)])
async def test_no_turn_is_wasted(runs: Runs, limited: Limited, retries: int, others: int) -> None:
    parts = limited(engine_dispatch_batch=20, engine_dispatch_backlog=20)
    await beside(runs, parts, retries, others)
    assert len(await parts.dispatcher.find()) == retries + others


async def test_a_run_with_both_kinds_of_steps(runs: Runs, limited: Limited) -> None:
    parts = limited()
    body = workflow(
        *(call(f"a{number}", "service_failed", max_retries=1) for number in range(3)),
        *(node(f"b{number}") for number in range(3)),
        edges=[f"start {kind}{number}" for kind in "ab" for number in range(3)],
    )
    run_id = await runs.submit(body)
    assert await parts.orchestrator.start_next_run()
    await parts.complete("start", "a0", "a1", "a2")
    await runs.rows(ALL_DUE)
    await parts.orchestrator.wake_due_steps()
    found = [waiting.message.node_id for waiting in await parts.dispatcher.find()]
    assert found == ["a0", "a1", "a2", "b0", "b1", "b2"], "each once, in the order of the run"
    assert parts.storage.has_retries, "its next step is tried again"
    assert await play(runs, parts, run_id) == "succeeded"


async def test_nobody_looks_for_retries_among_all_ready_steps(runs: Runs, limited: Limited) -> None:
    """With 40 runs of 1,000 ready steps, that took 83 milliseconds in each pass instead of 5."""
    parts = limited()
    run_id = await runs.submit(fan_out(400))
    assert await parts.orchestrator.start_next_run()
    await parts.complete("start")
    await copy_run(runs, run_id, 19)
    await runs.rows("ANALYZE runs, steps")

    def read(plan: dict[str, Any]) -> float:
        rows: float = plan["Actual Rows"] + plan.get("Rows Removed by Filter", 0)
        here = rows * plan["Actual Loops"] if plan.get("Relation Name") == "steps" else 0
        return here + sum(read(part) for part in plan.get("Plans", []))

    explain = text(f"EXPLAIN (ANALYZE, FORMAT JSON) {WAITING_IN_TURN.text}")
    values = {"interval": 30, "aside": [], "batch": 20, "places": 20}
    values |= {"last_was_retry": False}
    async with runs.database.connect() as connection:
        ((plan,),) = (await connection.execute(explain, values)).all()
    assert read(plan[0]["Plan"]) < 1000, "there are 8,000 ready steps"


async def test_retries_are_looked_for_only_while_there_are_some(
    runs: Runs, limited: Limited
) -> None:
    """If there is none, each pass would look for one in all active runs, to no purpose."""
    parts = limited(engine_dispatch_batch=1, engine_dispatch_backlog=1000)
    storage = parts.storage
    assert storage.has_retries, "a new orchestrator doesn't know"
    woken = await beside(runs, parts, 3, 9)
    assert storage.has_retries
    kinds: list[bool] = []
    for _ in range(9):
        (found,) = await parts.dispatcher.find()
        kinds.append(found.message.run_id in woken)
        await parts.dispatcher.record([found.message])
    assert not storage.has_retries
    assert sorted(kinds[:6]) == [False] * 3 + [True] * 3
    assert kinds[6:] == [False] * 3


async def test_a_search_that_fails_forgets_nothing(
    runs: Runs, limited: Limited, monkeypatch: pytest.MonkeyPatch
) -> None:
    parts = limited()
    await beside(runs, parts, 2, 0)
    with monkeypatch.context() as broken:
        broken.setattr("flowforge_engine.dispatcher.WAITING_IN_TURN", text("SELECT 1 / 0"))
        with pytest.raises(DBAPIError):
            await parts.dispatcher.find()
    assert parts.storage.has_retries


async def test_steps_woken_during_a_search_are_not_forgotten(
    runs: Runs, limited: Limited, monkeypatch: pytest.MonkeyPatch
) -> None:
    parts = limited()
    await beside(runs, parts, 1, 2)
    await runs.rows("UPDATE steps SET retries = 0")
    seen = parts.storage.transaction

    @asynccontextmanager
    async def slow(operation: str) -> AsyncIterator[AsyncSession]:
        async with seen(operation) as session:
            yield session
        parts.storage.has_retries = True  # What the orchestrator does at this moment.

    monkeypatch.setattr(parts.storage, "transaction", slow)
    assert await parts.dispatcher.find()
    assert parts.storage.has_retries
