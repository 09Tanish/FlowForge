"""Starts runs, and gives up attempts whose worker disappeared.

It never executes a step, never sends one and never talks to the worker. They all act on what is in
PostgreSQL.
"""

import logging
from datetime import UTC, datetime
from time import monotonic
from uuid import UUID

from sqlalchemy import exists, func, select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from flowforge_core.failures import FailureCode
from flowforge_core.planning import (
    Execution,
    ExecutionPlan,
    StartRun,
    StepFailed,
    StepLost,
    decide_loss,
)
from flowforge_core.retries import FinalReason
from flowforge_core.states import RunState
from flowforge_engine import registry
from flowforge_engine.handlers import Handlers
from flowforge_engine.monitoring import Happened
from flowforge_engine.storage import Storage, blaming
from flowforge_shared.database import is_locked, is_unavailable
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

# Each one takes a few milliseconds, during which nobody else can use the run.
MAX_ENDED_TOGETHER = 100


class Orchestrator:
    def __init__(self, storage: Storage, handlers: Handlers) -> None:
        self.storage = storage
        self.handlers = handlers
        self._checked_until: UUID | None = UUID(int=0)
        self._tidy_at = 0.0
        # Runs that had their turn without success, and since when there are any.
        self._had_turn: set[UUID] = set()
        self._first_turn_at = datetime.min.replace(tzinfo=UTC)
        # Those that somebody else used for longer than the recovery waited.
        self._in_use: set[UUID] = set()

    async def work(self) -> bool:
        """Do one piece of each kind, so that none of them has to wait for the others."""
        checked = await self.check_next_run()
        started = await self.start_next_run()
        if monotonic() >= self._tidy_at:
            self._tidy_at = monotonic() + self.storage.settings.engine_heartbeat_seconds
            await self._tidy_registry()
        return checked or started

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
        """End the lost attempts of one run: of the one that has waited longest.

        Workers queue for a busy run, so it is never free for somebody who only looks. That is why
        this queues too, with a limit, and without holding anything that others may need. A run
        without success gets its next turn after all those that were waiting at that moment.
        """
        is_lost = (
            StepAttempt.outcome.is_(None),
            StepAttempt.lease_expires_at < func.clock_timestamp(),
        )
        next_run = (
            select(
                Run.id,
                Run.workflow_id,
                Run.workflow_version,
                StepAttempt.lease_expires_at.label("lost_at"),
                func.clock_timestamp().label("now"),
            )
            .join(StepAttempt, StepAttempt.run_id == Run.id)
            .where(*is_lost, Run.id.not_in([*self.storage.aside, *self._had_turn]))
            .order_by(StepAttempt.lease_expires_at, Run.id)
            .limit(1)
        )
        run = None
        ended: list[tuple[str, int, Failure | None]] = []
        try:
            async with self.storage.transaction() as session:
                run = (await session.execute(next_run)).one_or_none()
                if run is None or (self._had_turn and run.lost_at > self._first_turn_at):
                    self._in_use &= self._had_turn
                    self._had_turn.clear()
                    return run is not None
                if not self._had_turn:
                    self._first_turn_at = run.now
                await self._limit_waiting(session, run.id)
                await session.execute(select(Run.id).where(Run.id == run.id).with_for_update())
                self._in_use.discard(run.id)
                # Only what is seen now counts. During the wait, an attempt may have ended or been
                # renewed. The run is locked first, as everywhere, so that nothing can deadlock.
                attempts = (
                    await session.execute(
                        select(StepAttempt.node_id, StepAttempt.attempt)
                        .where(StepAttempt.run_id == run.id, *is_lost)
                        .order_by(StepAttempt.node_id)
                        .limit(MAX_ENDED_TOGETHER)
                        .with_for_update()
                    )
                ).all()
                if not attempts:
                    self._had_turn.add(run.id)
                    return True
                with blaming(run.id):
                    plan = await self.storage.plan(session, run.workflow_id, run.workflow_version)
                    saved = await load_locked_run(session, run.id, self.storage.states.get, plan)
                    for node, attempt in attempts:
                        failure = self._why_not_again(plan, saved.execution, node)
                        event = (StepFailed if failure else StepLost)(node, attempt)
                        _, saved = await save_event(session, plan, saved, event, failure=failure)
                        ended.append((node, attempt, failure))
                self.storage.keep_when_committed(session, saved)
        except DBAPIError as error:
            if run is None or not is_locked(error):
                raise
            self._had_turn.add(run.id)
            self._in_use.add(run.id)
            self.storage.monitor.report(Happened.RECOVERY_POSTPONED, about={"run_id": run.id})
            return True
        self.storage.dispatch.set()
        for node, attempt, failure in ended:
            self.storage.monitor.report(
                Happened.ATTEMPT_LOST,
                failure.code if failure else "repeated",
                {"run_id": run.id, "node_id": node, "attempt": attempt},
            )
        return True

    async def _limit_waiting(self, session: AsyncSession, run_id: UUID) -> None:
        """Longer than the usual queue for a run, but short for the other runs, which wait too.

        If that wasn't enough, it may take longer the next time. With always the same limit, a
        queue that is a little longer would keep the run from its recovery forever.
        """
        share = 4 if run_id in self._in_use else 10
        milliseconds = int(self.storage.settings.database_timeout_seconds * 1000 / share)
        limit = str(max(milliseconds, 1))  # 0 would mean no limit at all.
        await session.execute(select(func.set_config("lock_timeout", limit, True)))

    def _why_not_again(
        self, plan: ExecutionPlan, execution: Execution, node: str
    ) -> Failure | None:
        contract = plan.contracts[node]
        if (contract.name, contract.version) not in self.handlers:
            return OUTCOME_UNKNOWN  # This release can't execute it, so it doesn't repeat it either.
        most = self.storage.settings.engine_max_attempts
        reason = decide_loss(plan, execution, node, max_losses=most)
        if reason is None:
            return None
        return OUTCOME_UNKNOWN if reason is FinalReason.OUTCOME_UNKNOWN else RECOVERY_LIMIT
