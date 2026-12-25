"""Recovery runs with processes that crash, compete and lose Redis.

What the nodes did is counted in a file outside FlowForge. Runs.finish() checks after every run that
the events, the attempts and the saved state agree.
"""

import asyncio
import signal
from itertools import pairwise
from typing import Any
from uuid import UUID

import pytest
from engines import Runs, workflow
from nodes import Outside, call
from outages import OwnRedis
from processes import Cluster

pytestmark = pytest.mark.usefixtures("nothing_remains", "retries_enabled")

BAD = "authentication_failed"


def body(*after: dict[str, Any], names: str = "abc") -> dict[str, Any]:
    """Steps with effects that succeed, one that fails once, and then what the test is about."""
    done = [call(name, kind="charge") for name in names]
    nodes = [*done, call("bad", BAD), *after]
    ids = ["start", *(node["id"] for node in nodes)]
    edges = [f"{a} {b}" for a, b in pairwise(ids)]
    return workflow(*nodes, edges=edges)


async def recover(runs: Runs, run_id: str, *confirm: str) -> str:
    response = await runs.api.post(f"/runs/{run_id}/recovery", json={"confirm": list(confirm)})
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


async def test_a_worker_crashes_during_a_recovery_run(
    cluster: Cluster, runs: Runs, outside: Outside
) -> None:
    """The step in progress is repeated, and nothing that was reused."""
    await cluster.orchestrator()
    victim = await cluster.worker("victim")
    first = await runs.submit(body(call("slow", "die")))
    assert await runs.finish(first) == "failed"
    second = await recover(runs, first)
    assert await asyncio.wait_for(victim.process.wait(), 20) == -signal.SIGKILL
    await cluster.worker("other")
    assert await runs.finish(second) == "succeeded"
    assert outside.starts == {
        **{f"{first}/{name}": 1 for name in "abc"},
        f"{first}/bad": 2,
        f"{first}/slow": 2,
    }


async def test_an_effect_that_was_confirmed_is_not_repeated_by_itself(
    cluster: Cluster, runs: Runs, outside: Outside
) -> None:
    """A confirmation is for one start. If the worker dies again, a person has to decide again."""
    await cluster.orchestrator()
    chain = [
        await runs.submit(workflow(call("pay", *["die"] * 2, kind="charge"), edges=["start pay"]))
    ]
    for number in range(3):
        worker = await cluster.worker(f"worker-{number}")
        expected = "failed" if number < 2 else "succeeded"
        assert await runs.finish(chain[-1]) == expected
        assert outside.of(chain[0], "pay") == number + 1
        if number == 2:
            break
        assert worker.process.returncode == -signal.SIGKILL
        refused = await runs.api.post(f"/runs/{chain[-1]}/recovery", json={"confirm": []})
        assert refused.json()["error"]["nodes"] == ["pay"]
        chain.append(await recover(runs, chain[-1], "pay"))


async def test_redis_and_a_worker_disappear(
    cluster: Cluster, runs: Runs, own_redis: OwnRedis, outside: Outside
) -> None:
    """Redis loses everything while recovery runs are in progress, and a worker dies as well."""
    shared = {"REDIS_PORT": str(own_redis.port)}
    await cluster.orchestrator(**shared)
    victim = await cluster.worker("victim", **shared)
    after = [call(f"after{number}", seconds=0.1) for number in range(4)]
    firsts = await asyncio.gather(*(runs.submit(body(*after)) for _ in range(4)))
    for run_id in firsts:
        assert await runs.finish(run_id) == "failed"
    seconds = [await recover(runs, run_id) for run_id in firsts]

    async def has_begun() -> bool:
        return outside.of(firsts[0], "after0") > 0

    await runs.wait(has_begun)
    await asyncio.to_thread(own_redis.stop)
    await victim.kill()
    await asyncio.sleep(1)
    await asyncio.to_thread(own_redis.start)
    await cluster.worker("other", **shared)
    for first, second in zip(firsts, seconds, strict=True):
        assert await runs.finish(second) == "succeeded"
        assert [outside.of(first, name) for name in (*"abc", "bad")] == [1, 1, 1, 2]
        # At most the steps that were in progress when the worker died.
        assert all(outside.of(first, step["id"]) in (1, 2) for step in after)


async def test_several_orchestrators_and_workers(
    cluster: Cluster, runs: Runs, outside: Outside
) -> None:
    """The leading orchestrator dies as well. Every recovery run is asked for several times."""
    leader = await cluster.orchestrator("first")
    await cluster.orchestrator("second")
    await cluster.workers(3)
    firsts = await asyncio.gather(*(runs.submit(body(call("after"))) for _ in range(20)))
    for run_id in firsts:
        assert await runs.finish(run_id) == "failed"

    async def ask(run_id: str) -> str:
        response = await runs.api.post(f"/runs/{run_id}/recovery", json={})
        assert response.status_code in (200, 201)
        return str(response.json()["id"])

    asking = asyncio.gather(*(ask(run_id) for run_id in firsts for _ in range(5)))
    await leader.kill()
    assert len(set(await asking)) == len(firsts)
    linked = await runs.rows("SELECT recovers_run_id, id::text FROM runs WHERE origin_run_id <> id")
    assert {source for source, _ in linked} == {UUID(run_id) for run_id in firsts}
    for _, second in linked:
        assert await runs.finish(second) == "succeeded"
    expected = {"a": 1, "b": 1, "c": 1, "bad": 2, "after": 1}
    assert outside.starts == {
        f"{first}/{name}": times for first in firsts for name, times in expected.items()
    }
