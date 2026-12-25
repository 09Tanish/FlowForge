"""Attempts whose worker doesn't exist: what a worker leaves behind that dies after its claim."""

from uuid import UUID, uuid4

from engines import Runs
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from flowforge_core.builtin import BUILTIN_TYPES
from flowforge_core.definition import WorkflowDefinition
from flowforge_core.json_values import parse_strictly
from flowforge_core.planning import ExecutionPlan, StepStarted, plan_execution
from flowforge_shared.runs import Lease, lock_run, save_event

# Never sent, so that no worker is about to claim it. The first ones come next anyway.
NEXT = """
    SELECT node_id, attempt FROM steps
    WHERE run_id = :id AND state = 'ready' AND dispatched_at IS NULL AND attempt = 0
    ORDER BY node_id LIMIT 1
"""


class Losses:
    """Claims steps with the functions of the product, and never executes them."""

    def __init__(self, runs: Runs, lease: float) -> None:
        self._runs = runs
        self._lease = lease
        self._plans: dict[UUID, ExecutionPlan] = {}
        self.owner = uuid4()
        self.number = 0

    async def plan(self, run_id: UUID) -> ExecutionPlan:
        if run_id not in self._plans:
            ((document,),) = await self._runs.rows(
                "SELECT definition FROM workflow_versions v JOIN runs "
                "ON (v.workflow_id, version) = (runs.workflow_id, workflow_version) "
                "WHERE runs.id = :id",
                id=run_id,
            )
            definition = parse_strictly(WorkflowDefinition, document)
            self._plans[run_id] = plan_execution(definition, BUILTIN_TYPES)
        return self._plans[run_id]

    async def lose(self, run_id: UUID, number: int = 1) -> int:
        """Claim the next steps of a run. Return how many there were."""
        plan = await self.plan(run_id)
        async with AsyncSession(self._runs.database) as session, session.begin():
            saved = await lock_run(session, run_id)
            for done in range(number):
                found = (await session.execute(text(NEXT), {"id": run_id})).one_or_none()
                if found is None:
                    return done
                event = StepStarted(found.node_id, found.attempt + 1)
                lease = Lease(self.owner, self._lease)
                _, saved = await save_event(session, plan, saved, event, lease=lease)
                self.number += 1
        return number
