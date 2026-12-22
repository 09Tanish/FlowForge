"""Creating and inspecting runs. Nothing executes them yet. docs/api/runs.md has examples."""

import asyncio
from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Header, Request, Response
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import func, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from flowforge_api.database import transaction
from flowforge_api.errors import ApiError
from flowforge_api.requests import (
    Cursor,
    Limit,
    Moment,
    Number,
    decode_cursor,
    encode_cursor,
    json_body,
    read_json_object,
)
from flowforge_api.workflows import check_not_archived, find_workflow
from flowforge_core.builtin import BUILTIN_TYPES
from flowforge_core.definition import Identifier, WorkflowDefinition
from flowforge_core.issues import InvalidWorkflowError
from flowforge_core.json_values import JsonObject, parse_strictly, thaw
from flowforge_core.planning import ExecutionPlan, plan_execution
from flowforge_core.serialization import canonical_json
from flowforge_core.states import RunState, StepState
from flowforge_shared.runs import create_run
from flowforge_shared.tables import Run, RunEvent, Step, WorkflowVersion

MAX_RUN_BYTES = 1024 * 1024

router = APIRouter(tags=["runs"])

IdempotencyKey = Annotated[
    str,
    Header(
        pattern=r"^[\x21-\x7e]{1,200}$",
        description="Any unique text, such as a UUID. Repeat it when repeating a request.",
    ),
]


class RunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True, hide_input_in_errors=True)

    version: int | None = Field(
        default=None, ge=1, le=2**31 - 1, description="The latest version if missing"
    )
    input: JsonObject = Field(
        default_factory=dict,
        validate_default=True,
        description="Given to the nodes that start the workflow. Don't put passwords in it.",
    )


class RunSummary(BaseModel):
    id: UUID
    workflow_id: UUID
    workflow_version: int
    state: RunState
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class RunResponse(RunSummary):
    input: dict[str, Any]


class RunPage(BaseModel):
    items: list[RunSummary]
    next_cursor: str | None


class StepResponse(BaseModel):
    node_id: str
    state: StepState
    attempt: int


class StepPage(BaseModel):
    items: list[StepResponse]
    next_cursor: str | None


class EventResponse(BaseModel):
    sequence: int
    type: str
    node_id: str | None
    attempt: int | None
    occurred_at: datetime


class EventPage(BaseModel):
    items: list[EventResponse]
    next_cursor: str | None


SUMMARY = tuple(getattr(Run, name) for name in RunSummary.model_fields)


@router.post(
    "/workflows/{workflow_id}/runs",
    status_code=201,
    summary="Create a run of a published version",
    responses={200: {"model": RunResponse, "description": "The run existed already"}},
    openapi_extra=json_body(RunRequest, required=[]),
)
async def submit_run(
    request: Request, response: Response, workflow_id: UUID, idempotency_key: IdempotencyKey
) -> RunResponse:
    """The run stays pending: the engine that executes it doesn't exist yet."""
    document = await read_json_object(request, max_bytes=MAX_RUN_BYTES)
    try:
        wanted = parse_strictly(RunRequest, document)
    except ValidationError as error:
        problems = [
            {**problem, "loc": ("body", *problem["loc"])}
            for problem in error.errors(include_url=False, include_context=False)
        ]
        raise RequestValidationError(problems) from None

    async with transaction(request) as session:
        # The lock keeps the workflow from being archived until the run is saved.
        workflow = await find_workflow(session, workflow_id, lock="share")
        run = await _find_by_key(session, workflow_id, idempotency_key)
        if run is None:
            check_not_archived(workflow)
            plan = await _plan(session, workflow_id, wanted.version)
            created = await create_run(
                session, plan, run_input=thaw(wanted.input), key=idempotency_key
            )
            run = await _find_by_key(session, workflow_id, idempotency_key)
        else:
            created = None
    assert run  # noqa: S101 - it was found, or created just now by this or another request
    if created is None:
        same_version = wanted.version in (None, run.workflow_version)
        same_input = canonical_json(run.input) == canonical_json(thaw(wanted.input))
        if not (same_version and same_input):
            message = "This Idempotency-Key was used for a different run."
            raise ApiError(409, "idempotency_key_reused", message)
        response.status_code = 200
    prefix = request.url.path.partition("/workflows/")[0]
    response.headers["Location"] = f"{prefix}/runs/{run.id}"
    return RunResponse.model_validate(run, from_attributes=True)


@router.get("/runs", summary="List runs, newest first")
async def list_runs(
    request: Request,
    limit: Limit = 50,
    cursor: Cursor = None,
    workflow_id: UUID | None = None,
    state: RunState | None = None,
) -> RunPage:
    order = (Run.created_at, Run.id)
    query = select(*SUMMARY).order_by(*(column.desc() for column in order))
    if workflow_id:
        query = query.where(Run.workflow_id == workflow_id)
    if state:
        query = query.where(Run.state == state)
    if after := decode_cursor(cursor, tuple[Moment, UUID]):
        query = query.where(tuple_(*order) < after)
    async with transaction(request) as session:
        rows = (await session.execute(query.limit(limit + 1))).all()
    items = [RunSummary(**row._mapping) for row in rows[:limit]]
    more = len(rows) > limit
    return RunPage(
        items=items,
        next_cursor=encode_cursor(items[-1].created_at, items[-1].id) if more else None,
    )


@router.get("/runs/{run_id}", summary="Read a run")
async def read_run(request: Request, run_id: UUID) -> RunResponse:
    async with transaction(request) as session:
        run = await session.get(Run, run_id)
    if run is None:
        raise _run_not_found()
    return RunResponse.model_validate(run, from_attributes=True)


@router.get("/runs/{run_id}/steps", summary="List the steps of a run by node ID")
async def list_steps(
    request: Request, run_id: UUID, limit: Limit = 50, cursor: Cursor = None
) -> StepPage:
    query = select(Step.node_id, Step.state, Step.attempt).where(Step.run_id == run_id)
    if after := decode_cursor(cursor, tuple[Identifier]):
        query = query.where(Step.node_id > after[0])
    async with transaction(request) as session:
        await _check_run_exists(session, run_id)
        rows = (await session.execute(query.order_by(Step.node_id).limit(limit + 1))).all()
    items = [StepResponse(**row._mapping) for row in rows[:limit]]
    more = len(rows) > limit
    return StepPage(items=items, next_cursor=encode_cursor(items[-1].node_id) if more else None)


@router.get("/runs/{run_id}/events", summary="List what happened in a run, oldest first")
async def list_events(
    request: Request, run_id: UUID, limit: Limit = 50, cursor: Cursor = None
) -> EventPage:
    columns = (getattr(RunEvent, name) for name in EventResponse.model_fields)
    query = select(*columns).where(RunEvent.run_id == run_id)
    if after := decode_cursor(cursor, tuple[Number]):
        query = query.where(RunEvent.sequence > after[0])
    async with transaction(request) as session:
        await _check_run_exists(session, run_id)
        rows = (await session.execute(query.order_by(RunEvent.sequence).limit(limit + 1))).all()
    items = [EventResponse(**row._mapping) for row in rows[:limit]]
    more = len(rows) > limit
    return EventPage(items=items, next_cursor=encode_cursor(items[-1].sequence) if more else None)


async def _plan(session: AsyncSession, workflow_id: UUID, version: int | None) -> ExecutionPlan:
    query = select(WorkflowVersion.definition).where(WorkflowVersion.workflow_id == workflow_id)
    if version is None:
        query = query.order_by(WorkflowVersion.version.desc()).limit(1)
    else:
        query = query.where(WorkflowVersion.version == version)
    document = await session.scalar(query)
    if document is None and version is None:
        raise ApiError(409, "workflow_not_published", "Publish the workflow before running it.")
    if document is None:
        raise ApiError(404, "version_not_found", "This version doesn't exist.")

    def prepare() -> ExecutionPlan:
        return plan_execution(parse_strictly(WorkflowDefinition, document), BUILTIN_TYPES)

    try:
        return await asyncio.to_thread(prepare)
    except InvalidWorkflowError as error:
        message = "This version can't run with this release of FlowForge."
        raise ApiError(409, "version_not_runnable", message, issues=error.result.issues) from None


async def _find_by_key(session: AsyncSession, workflow_id: UUID, key: str) -> Run | None:
    query = select(Run).where(Run.workflow_id == workflow_id, Run.idempotency_key == key)
    return (await session.scalars(query)).one_or_none()


async def _check_run_exists(session: AsyncSession, run_id: UUID) -> None:
    if not await session.scalar(select(func.count()).where(Run.id == run_id)):
        raise _run_not_found()


def _run_not_found() -> ApiError:
    return ApiError(404, "run_not_found", "This run doesn't exist.")
