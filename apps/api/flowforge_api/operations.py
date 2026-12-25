"""How the workers and the queue are doing, for the people who run FlowForge. Read-only.

Phase 2D adds metrics over time and a dashboard. This only shows the present, without any data of
workflows. docs/api/operations.md has an example.
"""

from collections import Counter
from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field
from sqlalchemy import text

from flowforge_api.database import transaction
from flowforge_shared.database import LEADER_LOCK
from flowforge_shared.tables import WorkerEnd, WorkerState

MAX_WORKERS_SHOWN = 100

router = APIRouter(tags=["operations"])


class RunNumbers(BaseModel):
    pending: int
    running: int
    parked: int = Field(description="Of the running ones: those that only wait for a retry")


class StepNumbers(BaseModel):
    waiting: int = Field(description="Ready, but no worker has claimed them yet")
    oldest_waiting_seconds: float | None
    waiting_for_retry: int = Field(description="Failed, and tried again at a certain time")
    active_leases: int = Field(description="Attempts that a worker is executing")
    expired_leases: int = Field(description="Attempts whose worker is gone, before the recovery")
    recovered_last_day: int = Field(description="Attempts that were lost and started again")


class WorkerNumbers(BaseModel):
    starting: int
    healthy: int
    draining: int
    offline: int = Field(description="Gone for at most a day")
    capacity: int = Field(description="Steps that all workers together execute at the same time")
    busy: int


class ClaimNumbers(BaseModel):
    """Counted by the workers that are listed, since each of them started."""

    accepted: int
    refused: int = Field(description="All messages that were out of date, also the duplicates")
    duplicates: int
    declined: int = Field(description="Left for a worker that knows the type of node")


class WorkerDetail(BaseModel):
    id: UUID = Field(description="Of the process. A restarted worker has another one")
    name: str
    version: str
    state: WorkerState
    ended: WorkerEnd | None = Field(description="How it went offline")
    node_types: list[str]
    capacity: int
    busy: int
    active_leases: int
    started_at: datetime
    last_heartbeat_at: datetime


class OperationsResponse(BaseModel):
    orchestrator_active: bool
    runs: RunNumbers
    steps: StepNumbers
    workers: WorkerNumbers
    claims: ClaimNumbers
    worker_list: list[WorkerDetail] = Field(
        description=f"At most {MAX_WORKERS_SHOWN}, those that reported last first"
    )


NUMBERS = text("""
    SELECT
        EXISTS (
            SELECT 1 FROM pg_locks JOIN pg_database d ON d.oid = pg_locks.database
            WHERE d.datname = current_database() AND locktype = 'advisory' AND granted
            AND (classid::bigint << 32) + objid::bigint = :leader AND objsubid = 1
        ) AS orchestrator_active,
        (SELECT count(*) FROM runs WHERE state = 'pending') AS pending,
        running.runs AS running,
        running.parked AS parked,
        waiting.steps AS waiting,
        extract(epoch FROM now() - waiting.since)::float AS oldest_waiting_seconds,
        (SELECT count(*) FROM steps WHERE state = 'waiting') AS waiting_for_retry,
        leases.active AS active_leases,
        leases.expired AS expired_leases,
        (
            SELECT count(*) FROM step_attempts
            WHERE outcome = 'lost' AND finished_at > now() - interval '1 day'
        ) AS recovered_last_day
    FROM
        (
            SELECT count(*) AS runs, count(*) FILTER (WHERE parked) AS parked
            FROM runs WHERE state = 'running'
        ) AS running,
        (SELECT count(*) AS steps, min(ready_at) AS since FROM steps WHERE state = 'ready')
            AS waiting,
        (
            SELECT count(*) FILTER (WHERE lease_expires_at >= now()) AS active,
                count(*) FILTER (WHERE lease_expires_at < now()) AS expired
            FROM step_attempts WHERE outcome IS NULL
        ) AS leases
""")
# A worker that was killed can't say so. What counts is when its last report expires.
WORKERS = text("""
    SELECT id, name, version, node_types, capacity, busy, counts, started_at,
        heartbeat_at AS last_heartbeat_at, coalesce(leases.steps, 0) AS active_leases,
        CASE WHEN expires_at < now() THEN 'offline' ELSE state END AS state,
        CASE WHEN expires_at < now() THEN coalesce(ended, 'silent') ELSE ended END AS ended
    FROM workers
    LEFT JOIN (
        SELECT lease_owner, count(*) AS steps FROM step_attempts
        WHERE outcome IS NULL AND lease_expires_at >= now() GROUP BY lease_owner
    ) AS leases ON lease_owner = id
    ORDER BY heartbeat_at DESC, id
""")


@router.get("/operations", summary="Read the state of the workers and the queue")
async def read_operations(request: Request) -> OperationsResponse:
    """Workers report every few seconds, so a worker that was killed is shown for a while.

    Nothing depends on these numbers. In particular, only leases decide which steps are recovered.
    """
    async with transaction(request) as session:
        numbers = (await session.execute(NUMBERS, {"leader": LEADER_LOCK})).one()._mapping
        workers = [row._mapping for row in await session.execute(WORKERS)]
    states = Counter(worker["state"] for worker in workers)
    online = [worker for worker in workers if worker["state"] != WorkerState.OFFLINE]
    counts: Counter[str] = Counter()
    for worker in workers:
        counts.update(worker["counts"])
    return OperationsResponse(
        orchestrator_active=numbers["orchestrator_active"],
        runs=RunNumbers.model_validate(dict(numbers)),
        steps=StepNumbers.model_validate(dict(numbers)),
        workers=WorkerNumbers(
            **{state.value: states[state] for state in WorkerState},
            capacity=sum(worker["capacity"] for worker in online),
            busy=sum(worker["busy"] for worker in online),
        ),
        claims=ClaimNumbers(
            accepted=counts["claim_accepted"],
            refused=sum(n for name, n in counts.items() if name.startswith("claim_refused")),
            duplicates=counts["claim_refused.duplicate"],
            declined=sum(n for name, n in counts.items() if name.startswith("claim_declined")),
        ),
        worker_list=[
            WorkerDetail.model_validate(dict(worker)) for worker in workers[:MAX_WORKERS_SHOWN]
        ],
    )
