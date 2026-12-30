"""Starts runs, gives up attempts whose worker disappeared, and does what is due at a certain time.

It never executes a step, never sends one and never talks to the worker. They all act on what is in
PostgreSQL.
"""

import logging
from collections.abc import Sequence
from datetime import UTC, datetime
from time import monotonic
from uuid import UUID

from sqlalchemy import exists, extract, func, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from flowforge_core.failures import FailureCode
from flowforge_core.planning import (
    Execution,
    ExecutionPlan,
    StartRun,
    StepFailed,
    StepLost,
    StepRetryDue,
    decide_loss,
)
from flowforge_core.retries import FinalReason
from flowforge_core.states import RunState
from flowforge_engine import registry
from flowforge_engine.handlers import Handlers
from flowforge_engine.monitoring import Happened
from flowforge_engine.storage import Storage, UnusableRunError, blaming
from flowforge_shared.database import is_locked, is_unavailable
from flowforge_shared.runs import (
    Failure,
    correct_parked,
    expire_run,
    load_locked_run,
    lock_run,
    node_type,
    recover_run,
    save_event,
    wake_runs,
)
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
# In one transaction, from up to as many runs. About 20 milliseconds.
MAX_WOKEN_TOGETHER = 100

# With now(), which stays the same during the query, PostgreSQL can use the index. A run whose
# deadline has come is left out, because it is about to end.
DUE = text("""
    SELECT run_id, (SELECT parked FROM runs WHERE id = run_id) AS parked FROM steps
    WHERE state = 'waiting' AND retry_at <= now() AND run_id <> ALL(CAST(:others AS uuid[]))
        AND (SELECT deadline_at IS NULL OR deadline_at > now() FROM runs WHERE id = run_id)
    ORDER BY retry_at LIMIT :limit
""")
# The same, only in runs that are active anyway. There are few of them, so PostgreSQL compares all
# that is due with a list of these.
DUE_IN_ACTIVE = text("""
    WITH active AS MATERIALIZED (
        SELECT id FROM runs WHERE state = 'running' AND NOT parked
            AND (deadline_at IS NULL OR deadline_at > now())
    )
    SELECT run_id FROM steps
    WHERE state = 'waiting' AND retry_at <= now() AND run_id <> ALL(CAST(:others AS uuid[]))
        AND run_id IN (SELECT id FROM active)
    ORDER BY retry_at LIMIT :limit
""")
# Runs with the wrong flag. Only steps that wait, are ready or are in progress matter, and each of
# these has a small index of its own. The open attempts are the steps in progress.
WRONGLY_PARKED = text("""
    SELECT id FROM runs WHERE state = 'running' AND parked AND (
        id NOT IN (SELECT run_id FROM steps WHERE state = 'waiting')
        OR id IN (SELECT run_id FROM steps WHERE state = 'ready')
        OR id IN (SELECT run_id FROM step_attempts WHERE outcome IS NULL)
    )
""")
WRONGLY_ACTIVE = text("""
    SELECT id FROM runs WHERE state = 'running' AND NOT parked
        AND id IN (SELECT run_id FROM steps WHERE state = 'waiting')
        AND id NOT IN (SELECT run_id FROM steps WHERE state = 'ready')
        AND id NOT IN (SELECT run_id FROM step_attempts WHERE outcome IS NULL)
""")


GivenUp = tuple[Failure, FinalReason]


class Orchestrator:
    def __init__(self, storage: Storage, handlers: Handlers) -> None:
        self.storage = storage
        self.handlers = handlers
        self._checked_until: UUID | None = UUID(int=0)
        self._parked_checked = False
        self._tidy_at = 0.0
        self._is_short = False  # Of connections to PostgreSQL.
        # Runs that had their turn without success, and since when there are any.
        self._had_turn: set[UUID] = set()
        self._first_turn_at = datetime.min.replace(tzinfo=UTC)
        # Those that somebody else used for longer than the recovery waited.
        self._in_use: set[UUID] = set()
        # Runs with something due that somebody else was using, in the order of their turns. The
        # value: whether it has had a turn already, which wasn't long enough.
        self._overdue: dict[UUID, bool] = {}
        self._cannot_expire: set[UUID] = set()
        # How many more places parked runs got than new ones, since both have been waiting for some.
        self._parked_ahead = 0
        self._look_in_active_at = 0.0

    async def work(self) -> bool:
        """Do one piece of each kind, so that none of them has to wait for the others."""
        expired = await self.expire_next_run()
        woken = await self.wake_due_steps()
        checked = await self.check_next_run()
        started = await self.start_next_run()
        if monotonic() >= self._tidy_at:
            self._tidy_at = monotonic() + self.storage.settings.engine_heartbeat_seconds
            await self._tidy_registry()
        return expired or woken or checked or started

    async def recover(self) -> bool:
        """What may have to queue for a run. In a loop of its own, so that nothing else waits."""
        ended = await self.end_next_lost_attempt()
        continued = await self.continue_next_overdue_run()
        return ended or continued

    async def _tidy_registry(self) -> None:
        """Only people need it, so a problem with it must not keep the runs waiting."""
        try:
            await registry.tidy(self.storage)
            self._is_short = await registry.check_connections(
                self.storage, was_short=self._is_short
            )
        except Exception as error:
            if is_unavailable(error):
                raise
            logger.exception("The registry could not be tidied")

    async def check_next_run(self) -> bool:
        """After a start: let the core check every unfinished run once, and complete it."""
        if self._checked_until is None:
            return False
        if not self._parked_checked:
            await self._check_parked()
        async with self.storage.transaction("recover") as session:
            run = (
                await session.execute(
                    select(Run.id, Run.workflow_id, Run.workflow_version)
                    .where(Run.state == RunState.RUNNING, ~Run.parked)
                    .where(Run.id > self._checked_until)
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

    async def _check_parked(self) -> None:
        """After a start: compare the flag of all runs with their steps, because it hides runs.

        Every event saves it together with the steps, so that normally nothing is found.
        """
        async with self.storage.transaction("recover") as session:
            wrong = [
                *await session.scalars(WRONGLY_PARKED),
                *await session.scalars(WRONGLY_ACTIVE),
            ]
        for run_id in wrong:
            async with self.storage.transaction("recover") as session:
                with blaming(run_id):
                    corrected = await correct_parked(session, run_id)
            if corrected:
                logger.error("The run was wrongly parked or active", extra={"run_id": run_id})
        self._parked_checked = True

    async def expire_next_run(self) -> bool:
        """End the run whose deadline has passed first, unless somebody uses it at the moment."""
        is_overdue = (
            Run.state == RunState.RUNNING,
            Run.deadline_at <= func.now(),
            Run.id.not_in([*self._overdue, *self._cannot_expire]),
        )
        search = select(Run.id).where(*is_overdue).order_by(Run.deadline_at).limit(1)
        async with self.storage.transaction("expire") as session:
            run_id = await session.scalar(search)
            if run_id is None:
                return False
            lock = select(Run.id).where(Run.id == run_id).with_for_update(skip_locked=True)
            if await session.scalar(lock) is None:
                self._overdue[run_id] = False
                return True
            expired = await self._expire(session, run_id)
        self._report_expired(run_id, expired=expired)
        return True

    async def _expire(self, session: AsyncSession, run_id: UUID) -> bool:
        try:
            with blaming(run_id):
                return await expire_run(session, run_id)
        except UnusableRunError:
            # It doesn't need the definition, so a run that was set aside for that reason ends too.
            # A run that can't even be ended must not keep the others from it.
            self._cannot_expire.add(run_id)
            raise

    def _report_expired(self, run_id: UUID, *, expired: bool) -> None:
        if expired:
            self.storage.states.remove(run_id)
            self.storage.monitor.report(Happened.RUN_EXPIRED, about={"run_id": run_id})

    async def wake_due_steps(self) -> bool:
        """Make the steps ready whose next attempt is due, in all runs that nobody uses now.

        A parked run becomes active by this, so it needs a place like a new one.
        """
        others = [*self._overdue, *self.storage.aside]
        async with self.storage.transaction("wake") as session:
            values = {"others": others, "limit": MAX_WOKEN_TOGETHER}
            due = (await session.execute(DUE, values)).all()
            if not due:
                self._parked_ahead = 0
                return False
            found = {run_id for run_id, parked in due if not parked}
            parked = list(dict.fromkeys(run_id for run_id, parked in due if parked))
            places, is_shared = await self._places_for_parked(session) if parked else (0, False)
            if not is_shared:
                self._parked_ahead = 0
            found.update(parked[:places])
            if len(parked) > places and monotonic() >= self._look_in_active_at:
                # Behind those that have to wait may be some that don't.
                self._look_in_active_at = monotonic() + self.storage.settings.engine_poll_seconds
                found.update(await session.scalars(DUE_IN_ACTIVE, values))
            if not found:
                return False
            # Several runs, but it never waits for one. So nobody can wait for it in a circle.
            lock = select(Run.id).where(Run.id.in_(found)).with_for_update(skip_locked=True)
            free = (await session.scalars(lock)).all()
            woken = await wake_runs(session, free, MAX_WOKEN_TOGETHER)
        if is_shared:
            self._parked_ahead += len({run_id for run_id, _ in woken}.intersection(parked))
        for run_id in found:
            if run_id not in free:
                self._overdue.setdefault(run_id, False)
        self._report_woken(woken)
        return len(due) == MAX_WOKEN_TOGETHER and len(parked) <= places

    async def _places_for_parked(self, session: AsyncSession) -> tuple[int, bool]:
        """How many parked runs may become active now. While new ones wait, each kind gets half.

        New runs start one at a time, so what they haven't used yet is left for them.
        """
        most = self.storage.settings.engine_max_active_runs
        active = select(Run.id).where(Run.state == RunState.RUNNING, ~Run.parked).limit(most)
        is_new = (Run.state == RunState.PENDING, Run.id.not_in(self.storage.aside))
        number = select(func.count()).select_from(active.subquery()).scalar_subquery()
        used, is_shared = (await session.execute(select(number, exists().where(*is_new)))).one()
        places = most - used
        if is_shared:
            places = max(0, min(places, (places - self._parked_ahead) // 2))
        return places, is_shared

    def _report_woken(self, woken: Sequence[tuple[UUID, StepRetryDue]]) -> None:
        if woken:
            self.storage.has_retries = True
            self.storage.dispatch.set()
        for run_id, step in woken:
            about = {"run_id": run_id, "node_id": step.node, "attempt": step.attempt}
            self.storage.monitor.report(Happened.RETRY_DUE, about=about)

    async def continue_next_overdue_run(self) -> bool:
        """Queue for a run in which something is due, but which others use without a pause.

        The same rules as for lost attempts: one run, a limit, and nothing else is held.
        """
        if not self._overdue:
            return False
        run_id = next(iter(self._overdue))
        in_vain = self._overdue.pop(run_id)
        try:
            async with self.storage.transaction("wake") as session:
                await self._limit_waiting(session, again=in_vain)
                with self.storage.monitor.locking():
                    await session.execute(select(Run.id).where(Run.id == run_id).with_for_update())
                expired = await self._expire(session, run_id)
                woken = [] if expired else await wake_runs(session, [run_id], MAX_WOKEN_TOGETHER)
        except DBAPIError as error:
            if not is_locked(error):
                raise
            self._overdue[run_id] = True
            self.storage.monitor.report(Happened.DUE_POSTPONED, about={"run_id": run_id})
            return True
        if len(woken) == MAX_WOKEN_TOGETHER:
            self._overdue[run_id] = False  # There may be more, after the other runs.
        self._report_expired(run_id, expired=expired)
        self._report_woken(woken)
        return True

    async def start_next_run(self) -> bool:
        # A place in the order of the runs that is only reached when there are too many. Those that
        # only wait for a retry don't count, because nobody has to do anything for them.
        running = select(Run.id).where(Run.state == RunState.RUNNING, ~Run.parked).order_by(Run.id)
        one_too_many = running.offset(self.storage.settings.engine_max_active_runs - 1).limit(1)
        async with self.storage.transaction("start") as session:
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
        self._parked_ahead -= 1
        self.storage.dispatch.set()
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
        ended: list[tuple[str, int, GivenUp | None]] = []
        try:
            async with self.storage.transaction("recover") as session:
                run = (await session.execute(next_run)).one_or_none()
                if run is None or (self._had_turn and run.lost_at > self._first_turn_at):
                    self._in_use &= self._had_turn
                    self._had_turn.clear()
                    return run is not None
                if not self._had_turn:
                    self._first_turn_at = run.now
                await self._limit_waiting(session, again=run.id in self._in_use)
                with self.storage.monitor.locking():
                    await session.execute(select(Run.id).where(Run.id == run.id).with_for_update())
                self._in_use.discard(run.id)
                # Only what is seen now counts. During the wait, an attempt may have ended or been
                # renewed. The run is locked first, as everywhere, so that nothing can deadlock.
                late = func.clock_timestamp() - StepAttempt.lease_expires_at
                attempts = (
                    await session.execute(
                        select(StepAttempt.node_id, StepAttempt.attempt, extract("epoch", late))
                        .where(StepAttempt.run_id == run.id, *is_lost)
                        .order_by(StepAttempt.node_id)
                        .limit(MAX_ENDED_TOGETHER)
                        .with_for_update()
                    )
                ).all()
                seen_at = monotonic()
                if not attempts:
                    self._had_turn.add(run.id)
                    return True
                with blaming(run.id):
                    plan = await self.storage.plan(session, run.workflow_id, run.workflow_version)
                    saved = await load_locked_run(session, run.id, self.storage.states.get, plan)
                    for node, attempt, *_ in attempts:
                        given_up = self._why_not_again(plan, saved.execution, node)
                        if given_up:
                            failed = StepFailed(node, attempt)
                            failure, reason = given_up
                            _, saved = await save_event(
                                session, plan, saved, failed, failure=failure, follows=reason
                            )
                        else:
                            _, saved = await save_event(
                                session, plan, saved, StepLost(node, attempt)
                            )
                        ended.append((node, attempt, given_up))
                self.storage.keep_when_committed(session, saved)
        except DBAPIError as error:
            if run is None or not is_locked(error):
                raise
            self._had_turn.add(run.id)
            self._in_use.add(run.id)
            self.storage.monitor.report(Happened.RECOVERY_POSTPONED, about={"run_id": run.id})
            return True
        self.storage.dispatch.set()
        until_saved = monotonic() - seen_at
        overdue = {node: float(late_by) + until_saved for node, _, late_by in attempts}
        for seconds in overdue.values():
            self.storage.monitor.observe("flowforge_loss_detection_seconds", seconds)
        for node, attempt, given_up in ended:
            kind = node_type(plan, node)
            self.storage.monitor.count("flowforge_attempts_lost_total", node_type=kind)
            self.storage.monitor.report(
                Happened.ATTEMPT_LOST,
                given_up[0].code if given_up else "repeated",
                {
                    "run_id": run.id,
                    "node_id": node,
                    "attempt": attempt,
                    "overdue_ms": round(overdue[node] * 1000),
                },
            )
        return True

    async def _limit_waiting(self, session: AsyncSession, *, again: bool) -> None:
        """Longer than the usual queue for a run, but short for the other runs, which wait too.

        If that wasn't enough, it may take longer the next time. With always the same limit, a
        queue that is a little longer would keep the run from its recovery forever.
        """
        share = 4 if again else 10
        milliseconds = int(self.storage.settings.database_timeout_seconds * 1000 / share)
        limit = str(max(milliseconds, 1))  # 0 would mean no limit at all.
        await session.execute(select(func.set_config("lock_timeout", limit, True)))

    def _why_not_again(
        self, plan: ExecutionPlan, execution: Execution, node: str
    ) -> GivenUp | None:
        contract = plan.contracts[node]
        if (contract.name, contract.version) in self.handlers:
            most = self.storage.settings.engine_max_attempts
            reason = decide_loss(plan, execution, node, max_losses=most)
        else:  # This release can't execute it, so it doesn't repeat it either.
            reason = FinalReason.OUTCOME_UNKNOWN
        if reason is None:
            return None
        unknown = reason is FinalReason.OUTCOME_UNKNOWN
        return OUTCOME_UNKNOWN if unknown else RECOVERY_LIMIT, reason
