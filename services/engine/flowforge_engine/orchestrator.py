"""Starts runs, and gives up attempts whose worker disappeared.

It never executes a step, never sends one and never talks to the worker. They all act on what is in
PostgreSQL.
"""

import logging
from time import monotonic
from uuid import UUID

from sqlalchemy import exists, func, select

from flowforge_core.failures import FailureCode
from flowforge_core.planning import ExecutionPlan, StartRun, StepFailed, StepLost
from flowforge_core.states import RunState
from flowforge_engine import registry
from flowforge_engine.handlers import Handlers
from flowforge_engine.monitoring import Happened
from flowforge_engine.storage import Storage, blaming
from flowforge_shared.database import is_unavailable
from flowforge_shared.runs import Failure, load_locked_run, lock_run, recover_run, save_event
from flowforge_shared.tables import Run, StepAttempt

logger = logging.getLogger(__name__)

RECOVERY_LIMIT = Failure(
    FailureCode.RECOVERY_LIMIT_EXCEEDED, "The worker was lost during every attempt."
)
OUTCOME_UNKNOWN = Failure(
    FailureCode.OUTCOME_UNKNOWN,
    "The worker was lost during this step. It may have had effects, so it isn't repeated.",
)


class Orchestrator:
    def __init__(self, storage: Storage, handlers: Handlers) -> None:
        self.storage = storage
        self.handlers = handlers
        self._checked_until: UUID | None = UUID(int=0)
        self._tidy_at = 0.0

    async def work(self) -> bool:
        """Do one piece of each kind, so that none of them has to wait for the others."""
        checked = await self.check_next_run()
        started = await self.start_next_run()
        ended = await self.end_next_lost_attempt()
        if monotonic() >= self._tidy_at:
            self._tidy_at = monotonic() + self.storage.settings.engine_heartbeat_seconds
            await self._tidy_registry()
        return checked or started or ended

    async def _tidy_registry(self) -> None:
        """Only people need it, so a problem with it must not keep the runs waiting."""
        try:
            await registry.tidy(self.storage)
        except Exception as error:
            if is_unavailable(error):
                raise
            logger.exception("The registry could not be tidied")

    async def check_next_run(self) -> bool:
        """After a start: let the core check every unfinished run once, and complete it."""
        if self._checked_until is None:
            return False
        async with self.storage.transaction() as session:
            run = (
                await session.execute(
                    select(Run.id, Run.workflow_id, Run.workflow_version)
                    .where(Run.state == RunState.RUNNING, Run.id > self._checked_until)
                    .where(Run.id.not_in(self.storage.aside))
                    .order_by(Run.id)
                    .limit(1)
                )
            ).one_or_none()
            if run is None:
                self._checked_until = None
                logger.info("Unfinished runs checked")
                return False
            with blaming(run.id):
                plan = await self.storage.plan(session, run.workflow_id, run.workflow_version)
                saved = await lock_run(session, run.id)
                decision, saved = await recover_run(session, plan, saved)
            self.storage.keep_when_committed(session, saved)
        self._checked_until = run.id
        self.storage.dispatch.set()
        extra = {"run_id": run.id, "completed_steps": len(decision.transitions)}
        logger.info("Continuing an unfinished run", extra=extra)
        return True

    async def start_next_run(self) -> bool:
        # A place in the order of the runs that is only reached when there are too many.
        running = select(Run.id).where(Run.state == RunState.RUNNING).order_by(Run.id)
        one_too_many = running.offset(self.storage.settings.engine_max_active_runs - 1).limit(1)
        async with self.storage.transaction() as session:
            run = (
                await session.execute(
                    select(Run.id, Run.workflow_id, Run.workflow_version)
                    .where(Run.state == RunState.PENDING, Run.id.not_in(self.storage.aside))
                    .where(~exists(one_too_many))
                    .order_by(Run.created_at, Run.id)
                    .limit(1)
                    .with_for_update(skip_locked=True)
                )
            ).one_or_none()
            if run is None:
                return False
            with blaming(run.id):
                plan = await self.storage.plan(session, run.workflow_id, run.workflow_version)
                saved = await load_locked_run(session, run.id)
                _, saved = await save_event(session, plan, saved, StartRun())
            self.storage.keep_when_committed(session, saved)
        self.storage.dispatch.set()
        logger.info("Run started", extra={"run_id": run.id})
        return True

    async def end_next_lost_attempt(self) -> bool:
        expired = (
            StepAttempt.outcome.is_(None),
            StepAttempt.lease_expires_at < func.clock_timestamp(),
        )
        async with self.storage.transaction() as session:
            # The run is locked before the attempt, as everywhere, so that nothing can deadlock.
            run = (
                await session.execute(
                    select(Run.id, Run.workflow_id, Run.workflow_version)
                    .join(StepAttempt, StepAttempt.run_id == Run.id)
                    .where(*expired, Run.id.not_in(self.storage.aside))
                    .order_by(StepAttempt.lease_expires_at, Run.id)
                    .limit(1)
                    .with_for_update(skip_locked=True, of=Run)
                )
            ).one_or_none()
            if run is None:
                return False
            # Once more with the lock: it may have ended or been renewed in the meantime.
            attempt = (
                await session.execute(
                    select(StepAttempt.node_id, StepAttempt.attempt)
                    .where(StepAttempt.run_id == run.id, *expired)
                    .order_by(StepAttempt.node_id)
                    .limit(1)
                    .with_for_update()
                )
            ).one_or_none()
            if attempt is None:
                return True
            with blaming(run.id):
                plan = await self.storage.plan(session, run.workflow_id, run.workflow_version)
                saved = await load_locked_run(session, run.id, self.storage.states.get, plan)
                failure = self._why_not_again(plan, attempt.node_id, attempt.attempt)
                event = (StepFailed if failure else StepLost)(attempt.node_id, attempt.attempt)
                _, saved = await save_event(session, plan, saved, event, failure=failure)
            self.storage.keep_when_committed(session, saved)
        self.storage.dispatch.set()
        self.storage.monitor.report(
            Happened.ATTEMPT_LOST,
            failure.code if failure else "repeated",
            {"run_id": run.id, "node_id": attempt.node_id, "attempt": attempt.attempt},
        )
        return True

    def _why_not_again(self, plan: ExecutionPlan, node: str, attempt: int) -> Failure | None:
        contract = plan.contracts[node]
        handler = self.handlers.get((contract.name, contract.version))
        if handler is None or not handler.repeatable:  # Without a handler, nobody knows.
            return OUTCOME_UNKNOWN
        return RECOVERY_LIMIT if attempt >= self.storage.settings.engine_max_attempts else None
