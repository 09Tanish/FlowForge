"""Handles one due schedule in one transaction: docs/architecture/scheduling.md

The occurrence, its run and the next time are saved together or not at all. Whoever has locked a
schedule is the only one who deals with it, and the others take another one. So any number of
schedulers may run.
"""

import asyncio
import logging
from collections.abc import Collection
from datetime import datetime
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from flowforge_core.builtin import BUILTIN_TYPES
from flowforge_core.definition import read_definition
from flowforge_core.issues import InvalidWorkflowError
from flowforge_core.planning import ExecutionPlan, plan_execution
from flowforge_core.schedules import cadence_of, plan_due
from flowforge_core.states import RunState
from flowforge_scheduler.config import SchedulerSettings
from flowforge_shared.database import transaction
from flowforge_shared.rollout import format_refusal
from flowforge_shared.runs import create_run
from flowforge_shared.tables import (
    Missed,
    Outcome,
    Overlap,
    PausedReason,
    Refusal,
    Run,
    Schedule,
    ScheduleOccurrence,
    Workflow,
    WorkflowVersion,
)

logger = logging.getLogger(__name__)

_ENDED = (RunState.SUCCEEDED, RunState.FAILED, RunState.CANCELLED)


class UnhandledScheduleError(Exception):
    """One schedule can't be handled. The others have to go on."""

    def __init__(self, schedule_id: UUID) -> None:
        super().__init__(schedule_id)
        self.schedule_id = schedule_id


async def handle_next(
    database: AsyncEngine, settings: SchedulerSettings, aside: Collection[UUID] = ()
) -> bool:
    """Handle the schedule that is due longest. False: nothing is due."""
    query = (
        select(Schedule)
        .where(Schedule.enabled, Schedule.next_at <= func.now(), Schedule.id.not_in(aside))
        .order_by(Schedule.next_at)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    async with transaction(database, settings.database_timeout_seconds) as session:
        schedule = (await session.scalars(query)).one_or_none()
        if schedule is None:
            return False
        schedule_id = schedule.id
        try:
            event, about = await _handle(session, settings, schedule)
        except Exception as error:
            raise UnhandledScheduleError(schedule_id) from error
    # Only now, because before the commit nothing has happened.
    if event:
        logger.info(event, extra={"event": event, "schedule_id": schedule_id} | about)
    return True


async def seconds_until_next(
    database: AsyncEngine, settings: SchedulerSettings, aside: Collection[UUID] = ()
) -> float:
    """How long nothing is due, at most the poll time. By the clock of PostgreSQL."""
    query = select(func.extract("epoch", func.min(Schedule.next_at) - func.clock_timestamp()))
    async with transaction(database, settings.database_timeout_seconds) as session:
        seconds = await session.scalar(query.where(Schedule.enabled, Schedule.id.not_in(aside)))
    if seconds is None:
        return settings.scheduler_poll_seconds
    # Never zero: what is due now is locked by another scheduler.
    return max(min(float(seconds), settings.scheduler_poll_seconds), 0.05)


async def _handle(
    session: AsyncSession, settings: SchedulerSettings, schedule: Schedule
) -> tuple[str | None, dict[str, Any]]:
    """Returns the event to log, and what belongs to it. Never the input."""
    now: datetime = await session.scalar(select(func.clock_timestamp()))
    due_at = schedule.next_at
    assert due_at  # noqa: S101 - it is enabled
    cadence = cadence_of(schedule.cron, schedule.interval_seconds, schedule.anchor_at)
    latest = schedule.missed == Missed.LATEST
    due = plan_due(cadence, ZoneInfo(schedule.time_zone), due_at, now, latest=latest)

    # Shared, so that the workflow can't be archived before the run is saved.
    workflow = await session.get(Workflow, schedule.workflow_id, with_for_update={"read": True})
    assert workflow  # noqa: S101 - the schedule refers to one of its versions

    occurrence = ScheduleOccurrence(
        schedule_id=schedule.id,
        due_at=due.at,
        missed=due.missed,
        missed_at_least=due.missed_at_least,
    )
    # Handled before, if the clock went back. Then only the next time moves.
    known = await session.get(ScheduleOccurrence, (schedule.id, due.at))
    pause: PausedReason | None = None
    about: dict[str, Any] = {"due_at": due.at.isoformat()}

    if workflow.archived_at:
        occurrence.outcome = Outcome.WORKFLOW_ARCHIVED
        pause = PausedReason.WORKFLOW_ARCHIVED
    elif known:
        pass
    elif not due.run:
        occurrence.outcome = Outcome.SKIPPED_MISSED
    elif schedule.overlap == Overlap.SKIP and await _is_running(session, schedule.id):
        occurrence.outcome = Outcome.SKIPPED_OVERLAP
    else:
        plan, refusal = await _plan(session, settings, schedule)
        if plan:
            key = f"schedule:{schedule.id}:{due.at.isoformat()}"
            occurrence.run_id = await create_run(session, plan, run_input=schedule.input, key=key)
            # None: somebody else has used this key for a run of their own.
            refusal = None if occurrence.run_id else Refusal.KEY_TAKEN
        occurrence.outcome = Outcome.REFUSED if refusal else Outcome.RUN_CREATED
        occurrence.reason = refusal
        # What only a change of the schedule or the installation can mend.
        if refusal in (Refusal.RETRIES_NOT_ENABLED, Refusal.VERSION_NOT_RUNNABLE):
            pause = PausedReason.INVALID_VERSION

    if not known:
        session.add(occurrence)
    if pause:
        schedule.enabled, schedule.next_at, schedule.paused_reason = False, None, pause
        schedule.revision += 1
        schedule.updated_at = now
        return "schedule.paused", about | {"reason": pause}
    schedule.next_at = due.next_at
    if known:
        return None, about
    if occurrence.outcome == Outcome.RUN_CREATED:
        return "schedule.run_created", about | {
            "run_id": occurrence.run_id,
            "missed": due.missed,
        }
    reason = occurrence.reason or occurrence.outcome
    return "schedule.skipped", about | {"reason": reason, "missed": due.missed}


async def _is_running(session: AsyncSession, schedule_id: UUID) -> bool:
    query = (
        select(Run.id)
        .join(ScheduleOccurrence, ScheduleOccurrence.run_id == Run.id)
        .where(ScheduleOccurrence.schedule_id == schedule_id, Run.state.not_in(_ENDED))
        .limit(1)
    )
    return await session.scalar(query) is not None


async def _plan(
    session: AsyncSession, settings: SchedulerSettings, schedule: Schedule
) -> tuple[ExecutionPlan | None, Refusal | None]:
    """The plan of the pinned version, or why no run of it may be created now."""
    version = await session.get(WorkflowVersion, (schedule.workflow_id, schedule.workflow_version))
    assert version  # noqa: S101 - a foreign key
    document = version.definition
    enabled = settings.api_retries_enabled
    if refused := await format_refusal(session, document, enabled=enabled):
        return None, Refusal(refused[0])
    try:
        plan = await asyncio.to_thread(
            lambda: plan_execution(read_definition(document), BUILTIN_TYPES)
        )
    except InvalidWorkflowError:
        return None, Refusal.VERSION_NOT_RUNNABLE
    return plan, None
