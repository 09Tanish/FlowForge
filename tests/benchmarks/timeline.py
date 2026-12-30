"""Measures GET /runs/{id}/timeline for runs with 100, 1,000 and 10,000 steps.

    uv run python tests/benchmarks/timeline.py

Every request goes through the API in this process, to a real PostgreSQL. Each step has one ended
attempt, except in the last case with ten for each. docs/benchmarks/phase-2d2.md has the results.
"""

import asyncio
import os
import sys
from pathlib import Path
from uuid import UUID, uuid4

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "tests" / "integration"), str(ROOT / "tests" / "benchmarks")]

import load  # noqa: E402
from conftest import ENVIRONMENT, Stack  # noqa: E402
from engines import Runs, chain  # noqa: E402
from failed_runs import asking, measure  # noqa: E402
from retries import parts_of_engine, tidy  # noqa: E402

FINISH = """
    WITH done AS (
        UPDATE steps SET state = 'succeeded', attempt = :tries, dispatched_at = now(),
            ready_at = now() + interval '10 ms' * substr(node_id, 2)::int
        WHERE run_id = :id AND node_id LIKE 's0%' RETURNING node_id, ready_at
    )
    INSERT INTO step_attempts (run_id, node_id, attempt, outcome, started_at, finished_at,
        lease_owner, lease_expires_at, error_code, error_message, error_reference)
    SELECT :id, node_id, n, CASE WHEN n = :tries THEN 'succeeded' ELSE 'lost' END,
        ready_at + interval '1 s' * n, ready_at + interval '1 s' * n + interval '900 ms',
        :owner, now(), CASE WHEN n < :tries THEN 'lease_lost' END,
        CASE WHEN n < :tries THEN 'Lost.' END, CASE WHEN n < :tries THEN gen_random_uuid() END
    FROM done, generate_series(1, :tries) n
"""


async def timeline(runs: Runs) -> None:
    for steps, tries in ((100, 1), (1_000, 1), (1_000, 10), (9_999, 1)):
        async with parts_of_engine() as parts:
            run_id = await runs.submit(chain(steps))
            await parts.orchestrator.start_next_run()
            await parts.complete("start")
        await runs.rows(FINISH, id=UUID(run_id), owner=uuid4(), tries=tries)
        await tidy(runs)
        ask = asking(runs, f"/runs/{run_id}/timeline")
        assert (await ask())["attempts"] == steps * tries + 1
        await measure(f"{steps:,} steps with {tries} attempts each", ask, 50)
        await runs.api.post(f"/runs/{run_id}/cancel")


if __name__ == "__main__":
    os.environ.update(ENVIRONMENT | {"LOG_LEVEL": "ERROR", "OUTSIDE_FILE": os.devnull})
    load.SCENARIOS["timeline"] = timeline
    stack = Stack()
    stack.compose("down", "--volumes")
    try:
        stack.compose("up", "--build", "--wait", "api")
        stack.compose("stop", "api")  # Only its migrations were needed.
        asyncio.run(load.run(["timeline"]))
    finally:
        stack.compose("down", "--volumes")
