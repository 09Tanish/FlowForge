"""Schedules of workflows. docs/api/schedules.md has examples.

The API only saves them. The scheduler creates their runs.
"""

import asyncio
from datetime import datetime
from functools import cache
from typing import Annotated, Any, Literal
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo, available_timezones

from fastapi import APIRouter, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from flowforge_api.database import transaction
from flowforge_api.errors import ApiError
from flowforge_api.requests import (
    Cursor,
    Limit,
    Moment,
    decode_cursor,
    encode_cursor,
    json_body,
    parse_body,
    read_json_object,
)
from flowforge_api.runs import MAX_RUN_BYTES, plan_version
from flowforge_api.workflows import IfMatch, check_not_archived, etag, find_workflow
from flowforge_core.json_values import JsonObject, thaw
from flowforge_core.schedules import (
    MAX_CRON_CHARACTERS,
    MAX_INTERVAL_SECONDS,
    MIN_INTERVAL_SECONDS,
    TOLERANCE,
    Cadence,
    ScheduleError,
    cadence_of,
    next_after,
    upcoming,
)
from flowforge_core.serialization import canonical_json
from flowforge_shared.tables import (
    Missed,
    Outcome,
    Overlap,
    PausedReason,
    Refusal,
    Schedule,
    ScheduleOccurrence,
    WorkflowVersion,
)

SHOWN_OCCURRENCES = 5

router = APIRouter(tags=["schedules"])


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True, hide_input_in_errors=True)


class CadenceRequest(_Body):
    cron: str | None = Field(
        default=None,
        max_length=MAX_CRON_CHARACTERS,
        description="Minute, hour, day of month, month, weekday. Or give `interval_seconds`",
    )
    interval_seconds: int | None = Field(
        default=None, ge=MIN_INTERVAL_SECONDS, le=MAX_INTERVAL_SECONDS
    )
    time_zone: str = Field(default="UTC", max_length=100, description="An IANA name")


class ScheduleRequest(CadenceRequest):
    version: int | None = Field(
        default=None, ge=1, le=2**31 - 1, description="The latest version if missing"
    )
    input: JsonObject = Field(
        default_factory=dict,
        validate_default=True,
        description="The input of every run. Don't put passwords in it.",
    )
    missed: Literal["skip", "latest"] = "skip"
    overlap: Literal["allow", "skip"] = "allow"


class ScheduleSummary(BaseModel):
    id: UUID
    workflow_id: UUID
    workflow_version: int
    latest_version: int = Field(description="Higher than `workflow_version`: a newer one exists")
    cron: str | None
    interval_seconds: int | None
    time_zone: str
    missed: Missed
    overlap: Overlap
    enabled: bool
    paused_reason: PausedReason | None
    next_at: datetime | None = Field(description="Null while it is paused")
    overdue: bool = Field(description="Due for more than a minute: no scheduler seems to work")
    revision: int
    created_at: datetime
    updated_at: datetime


class ScheduleResponse(ScheduleSummary):
    input: dict[str, Any]
    next_occurrences: list[datetime]


class SchedulePage(BaseModel):
    items: list[ScheduleSummary]
    next_cursor: str | None


class PreviewResponse(BaseModel):
    occurrences: list[datetime]


class OccurrenceResponse(BaseModel):
    due_at: datetime
    outcome: Outcome
    run_id: UUID | None
    reason: Refusal | None = Field(description="Why it was refused")
    missed: int = Field(description="Occurrences that were left out and never ran")
    missed_at_least: bool = Field(description="There were more than were counted")
    created_at: datetime


class OccurrencePage(BaseModel):
    items: list[OccurrenceResponse]
    next_cursor: str | None


_LATEST = (
    select(func.max(WorkflowVersion.version))
    .where(WorkflowVersion.workflow_id == Schedule.workflow_id)
    .correlate(Schedule)
    .scalar_subquery()
)
_OVERDUE = func.coalesce(Schedule.enabled & (Schedule.next_at < func.now() - TOLERANCE), False)
_SHOWN = select(Schedule, _LATEST.label("latest"), _OVERDUE.label("overdue")).where(
    Schedule.deleted_at.is_(None)
)


@router.post(
    "/workflows/{workflow_id}/schedules",
    status_code=201,
    summary="Schedule a published version",
    openapi_extra=json_body(ScheduleRequest, required=[]),
)
async def create_schedule(
    request: Request, response: Response, workflow_id: UUID
) -> ScheduleResponse:
    wanted, stored_input = await _read_schedule(await _read(request))
    async with transaction(request) as session:
        # The lock keeps the workflow from being archived until the schedule is saved.
        check_not_archived(await find_workflow(session, workflow_id, lock="share"))
        plan = await plan_version(request, session, workflow_id, wanted.version)
        now = await _now(session)
        cadence, zone = _cadence(wanted, now)
        schedule = Schedule(
            id=uuid4(),
            workflow_id=workflow_id,
            workflow_version=plan.definition.version,
            cron=wanted.cron,
            interval_seconds=wanted.interval_seconds,
            anchor_at=now,
            time_zone=wanted.time_zone,
            input=stored_input,
            missed=wanted.missed,
            overlap=wanted.overlap,
            enabled=True,
            next_at=next_after(cadence, now, zone),
        )
        session.add(schedule)
        request.state.target = schedule.id
        await session.flush()
        described = await _describe(session, schedule.id)
    prefix = request.url.path.partition("/workflows/")[0]
    response.headers["Location"] = f"{prefix}/schedules/{described.id}"
    response.headers["ETag"] = etag(described.revision)
    return described


@router.post(
    "/schedules/preview",
    summary="Show the next occurrences without saving anything",
    openapi_extra=json_body(CadenceRequest, required=[]),
)
async def preview(request: Request) -> PreviewResponse:
    wanted = parse_body(CadenceRequest, await _read(request))
    async with transaction(request) as session:
        now = await _now(session)
    cadence, zone = _cadence(wanted, now)
    return PreviewResponse(occurrences=upcoming(cadence, now, zone, SHOWN_OCCURRENCES))


@router.get("/schedules", summary="List schedules, newest first")
async def list_schedules(
    request: Request,
    limit: Limit = 50,
    cursor: Cursor = None,
    workflow_id: UUID | None = None,
    enabled: Annotated[bool | None, Query(description="False: only paused ones")] = None,
) -> SchedulePage:
    order = (Schedule.created_at, Schedule.id)
    query = _SHOWN.order_by(*(column.desc() for column in order))
    if workflow_id:
        query = query.where(Schedule.workflow_id == workflow_id)
    if enabled is not None:
        query = query.where(Schedule.enabled == enabled)
    if after := decode_cursor(cursor, tuple[Moment, UUID]):
        query = query.where(tuple_(*order) < after)
    async with transaction(request) as session:
        rows = (await session.execute(query.limit(limit + 1))).all()
    items = [ScheduleSummary(**_summary(*row)) for row in rows[:limit]]
    more = len(rows) > limit
    return SchedulePage(
        items=items,
        next_cursor=encode_cursor(items[-1].created_at, items[-1].id) if more else None,
    )


@router.get("/schedules/{schedule_id}", summary="Read a schedule")
async def read_schedule(
    request: Request, response: Response, schedule_id: UUID
) -> ScheduleResponse:
    async with transaction(request) as session:
        described = await _describe(session, schedule_id)
    response.headers["ETag"] = etag(described.revision)
    return described


@router.patch(
    "/schedules/{schedule_id}",
    summary="Change the given fields of a schedule",
    openapi_extra=json_body(ScheduleRequest, required=[]),
)
async def update_schedule(
    request: Request, response: Response, schedule_id: UUID, if_match: IfMatch = None
) -> ScheduleResponse:
    """A new cron expression, interval or time zone counts from now on."""
    changes = await _read(request)
    if if_match is None:
        message = "Send the ETag of the schedule in If-Match, so that no other change is lost."
        raise ApiError(428, "revision_required", message)
    async with transaction(request) as session:
        schedule = await _lock(session, schedule_id)
        if if_match != etag(schedule.revision):
            message = "The schedule has changed in the meantime. Read it again."
            raise ApiError(412, "revision_outdated", message)
        check_not_archived(await find_workflow(session, schedule.workflow_id, lock="share"))
        current = {
            "version": schedule.workflow_version,
            "cron": schedule.cron,
            "interval_seconds": schedule.interval_seconds,
            "time_zone": schedule.time_zone,
            "input": schedule.input,
            "missed": schedule.missed,
            "overlap": schedule.overlap,
        }
        # One cadence replaces the other one.
        for given, other in (("cron", "interval_seconds"), ("interval_seconds", "cron")):
            if changes.get(given) is not None:
                current[other] = None
        wanted, stored_input = await _read_schedule(current | changes)
        plan = await plan_version(request, session, schedule.workflow_id, wanted.version)
        now = await _now(session)
        cadence_changed = (wanted.cron, wanted.interval_seconds) != (
            schedule.cron,
            schedule.interval_seconds,
        )
        anchor = now if cadence_changed else schedule.anchor_at
        cadence, zone = _cadence(wanted, anchor)
        values: dict[str, Any] = {
            "workflow_version": plan.definition.version,
            "cron": wanted.cron,
            "interval_seconds": wanted.interval_seconds,
            "anchor_at": anchor,
            "time_zone": wanted.time_zone,
            "missed": wanted.missed,
            "overlap": wanted.overlap,
        }
        moved = cadence_changed or wanted.time_zone != schedule.time_zone
        if moved and schedule.enabled:
            values["next_at"] = next_after(cadence, now, zone)
        changed = {k: v for k, v in values.items() if getattr(schedule, k) != v}
        # As text, because Python considers 1, 1.0 and true equal.
        if canonical_json(stored_input) != canonical_json(schedule.input):
            changed["input"] = stored_input
        if changed:
            await _save(session, schedule, **changed)
        described = await _describe(session, schedule_id)
    response.headers["ETag"] = etag(described.revision)
    return described


@router.post("/schedules/{schedule_id}/pause", summary="Stop creating runs")
async def pause(request: Request, response: Response, schedule_id: UUID) -> ScheduleResponse:
    """Runs that exist already go on. Repeating it is harmless."""
    async with transaction(request) as session:
        schedule = await _lock(session, schedule_id)
        if schedule.enabled:
            await _save(
                session, schedule, enabled=False, next_at=None, paused_reason=PausedReason.BY_PERSON
            )
        described = await _describe(session, schedule_id)
    response.headers["ETag"] = etag(described.revision)
    return described


@router.post("/schedules/{schedule_id}/resume", summary="Go on from now")
async def resume(request: Request, response: Response, schedule_id: UUID) -> ScheduleResponse:
    """What would have happened during the pause is never made up for."""
    async with transaction(request) as session:
        schedule = await _lock(session, schedule_id)
        if not schedule.enabled:
            check_not_archived(await find_workflow(session, schedule.workflow_id, lock="share"))
            await plan_version(request, session, schedule.workflow_id, schedule.workflow_version)
            cadence = cadence_of(schedule.cron, schedule.interval_seconds, schedule.anchor_at)
            now = await _now(session)
            next_at = next_after(cadence, now, ZoneInfo(schedule.time_zone))
            await _save(session, schedule, enabled=True, next_at=next_at, paused_reason=None)
        described = await _describe(session, schedule_id)
    response.headers["ETag"] = etag(described.revision)
    return described


@router.delete("/schedules/{schedule_id}", status_code=204, summary="Delete a schedule")
async def delete_schedule(request: Request, schedule_id: UUID) -> None:
    """Its history and its runs stay in the database, but the API doesn't show it any more."""
    async with transaction(request) as session:
        schedule = await _lock(session, schedule_id)
        await _save(
            session,
            schedule,
            enabled=False,
            next_at=None,
            paused_reason=schedule.paused_reason or PausedReason.BY_PERSON,
            deleted_at=func.now(),
        )


@router.get("/schedules/{schedule_id}/occurrences", summary="List what happened, newest first")
async def list_occurrences(
    request: Request, schedule_id: UUID, limit: Limit = 50, cursor: Cursor = None
) -> OccurrencePage:
    query = select(ScheduleOccurrence).where(ScheduleOccurrence.schedule_id == schedule_id)
    if before := decode_cursor(cursor, tuple[Moment]):
        query = query.where(ScheduleOccurrence.due_at < before[0])
    async with transaction(request) as session:
        await _describe(session, schedule_id)
        latest_first = query.order_by(ScheduleOccurrence.due_at.desc()).limit(limit + 1)
        found = (await session.scalars(latest_first)).all()
    items = [OccurrenceResponse.model_validate(one, from_attributes=True) for one in found[:limit]]
    more = len(found) > limit
    return OccurrencePage(
        items=items, next_cursor=encode_cursor(items[-1].due_at) if more else None
    )


async def _read(request: Request) -> dict[str, Any]:
    return await read_json_object(request, max_bytes=MAX_RUN_BYTES)


async def _read_schedule(document: dict[str, Any]) -> tuple[ScheduleRequest, dict[str, Any]]:
    """Check everything that can be checked without PostgreSQL."""
    wanted = parse_body(ScheduleRequest, document)
    _cadence(wanted, datetime.min.replace(tzinfo=ZoneInfo("UTC")))
    # The same limit as for the input of a run, and as it is stored.
    stored = await asyncio.to_thread(lambda: canonical_json(thaw(wanted.input)))
    if len(stored.encode()) > MAX_RUN_BYTES:
        message = f"The input is larger than {MAX_RUN_BYTES // 1024} KiB when it is stored."
        raise ApiError(413, "content_too_large", message)
    return wanted, thaw(wanted.input)


def _cadence(wanted: CadenceRequest, anchor: datetime) -> tuple[Cadence, ZoneInfo]:
    def problem(field: str, message: str) -> RequestValidationError:
        return RequestValidationError([{"loc": ("body", field), "msg": message}])

    if (wanted.cron is None) == (wanted.interval_seconds is None):
        raise problem("cron", "Give either cron or interval_seconds")
    if wanted.time_zone not in _time_zones():
        raise problem("time_zone", "This isn't a known IANA time zone")
    try:
        cadence = cadence_of(wanted.cron, wanted.interval_seconds, anchor)
    except ScheduleError as error:
        raise problem("cron", str(error)) from None
    return cadence, ZoneInfo(wanted.time_zone)


@cache
def _time_zones() -> frozenset[str]:
    return frozenset(available_timezones() - {"localtime"})  # That one is the server's own.


async def _now(session: AsyncSession) -> datetime:
    now: datetime = await session.scalar(select(func.clock_timestamp()))
    return now


async def _lock(session: AsyncSession, schedule_id: UUID) -> Schedule:
    query = select(Schedule).where(Schedule.id == schedule_id, Schedule.deleted_at.is_(None))
    if schedule := (await session.scalars(query.with_for_update())).one_or_none():
        return schedule
    raise _not_found()


async def _save(session: AsyncSession, schedule: Schedule, **values: Any) -> None:
    for name, value in values.items():
        setattr(schedule, name, value)
    schedule.revision += 1
    schedule.updated_at = func.now()
    await session.flush()


async def _describe(session: AsyncSession, schedule_id: UUID) -> ScheduleResponse:
    query = _SHOWN.where(Schedule.id == schedule_id).execution_options(populate_existing=True)
    row = (await session.execute(query)).one_or_none()
    if row is None:
        raise _not_found()
    schedule: Schedule = row[0]
    occurrences = []
    if schedule.next_at:
        cadence = cadence_of(schedule.cron, schedule.interval_seconds, schedule.anchor_at)
        zone = ZoneInfo(schedule.time_zone)
        following = upcoming(cadence, schedule.next_at, zone, SHOWN_OCCURRENCES - 1)
        occurrences = [schedule.next_at, *following]
    return ScheduleResponse(**_summary(*row), input=schedule.input, next_occurrences=occurrences)


def _summary(schedule: Schedule, latest: int, overdue: bool) -> dict[str, Any]:
    stored = {
        name: getattr(schedule, name)
        for name in ScheduleSummary.model_fields
        if name not in ("latest_version", "overdue")
    }
    return stored | {"latest_version": latest, "overdue": overdue}


def _not_found() -> ApiError:
    return ApiError(404, "schedule_not_found", "This schedule doesn't exist.")
