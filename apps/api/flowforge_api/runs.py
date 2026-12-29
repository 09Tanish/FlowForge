"""Creating, cancelling and inspecting runs. docs/api/runs.md has examples.

The API never executes anything: the engine finds new runs in PostgreSQL.
"""

import asyncio
from datetime import datetime
from enum import StrEnum
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Header, Path, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Row, Select, Text, case, cast, func, or_, select, text, tuple_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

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
    parse_body,
    read_json_object,
)
from flowforge_api.workflows import check_format_allowed, check_not_archived, find_workflow
from flowforge_core.builtin import BUILTIN_TYPES
from flowforge_core.definition import Identifier, read_definition
from flowforge_core.failures import FailureCode, RunFailureCode
from flowforge_core.issues import InvalidWorkflowError
from flowforge_core.json_values import JsonObject, thaw
from flowforge_core.planning import ExecutionPlan, Ignored, plan_execution
from flowforge_core.retries import FinalReason
from flowforge_core.serialization import canonical_json
from flowforge_core.states import RunState, StepState
from flowforge_shared.retention import ChainInUseError, ChainNotEndedError, empty_chain
from flowforge_shared.runs import RunNotFoundError, create_run
from flowforge_shared.runs import cancel_run as cancel_saved_run
from flowforge_shared.tables import Run, RunEvent, Step, StepAttempt, StepOutput, WorkflowVersion

MAX_RUN_BYTES = 1024 * 1024
# How much of the data of a step is shown. Each text is cut in PostgreSQL.
PREVIEW_CHARACTERS = 16 * 1024
MAX_INPUTS_SHOWN = 20
MAX_ATTEMPTS_SHOWN = 20
# The keys of runs that webhooks and schedules started. Nobody else may use them.
HOOK_KEY_PREFIX, SCHEDULE_KEY_PREFIX = "hook:", "schedule:"

router = APIRouter(tags=["runs"])

IdempotencyKey = Annotated[
    str,
    Header(
        pattern=r"^[\x21-\x7e]{1,200}$",
        description="Any unique text, such as a UUID. Repeat it when repeating a request.",
    ),
]


NodeId = Annotated[Identifier, Path()]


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


class Trigger(StrEnum):
    MANUAL = "manual"  # By a request to the API, whoever sent it.
    SCHEDULE = "schedule"
    WEBHOOK = "webhook"
    RECOVERY = "recovery"


class RunSummary(BaseModel):
    id: UUID
    workflow_id: UUID
    workflow_version: int
    workflow_name: str = Field(description="The name in the version that runs")
    state: RunState
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    deadline_at: datetime | None = Field(
        description="When it is ended, if its workflow has a deadline"
    )
    error_code: RunFailureCode | None = Field(
        description="Why it failed, if that wasn't because of a step"
    )
    trigger: Trigger = Field(description="What created it")
    recovers_run_id: UUID | None = Field(description="The run that this one continues")
    recovered_by_run_id: UUID | None = Field(description="The run that continues this one")
    origin_run_id: UUID | None = Field(
        description="The first run of the chain, if this one continues another"
    )
    emptied_at: datetime | None = Field(
        description="When an administrator removed its input and outputs"
    )
    step_counts: dict[StepState, int] = Field(description="Steps in each state that occurs")


class RunResponse(RunSummary):
    input: dict[str, Any]


class RunPage(BaseModel):
    items: list[RunSummary]
    next_cursor: str | None


class FailureDetail(BaseModel):
    code: FailureCode
    message: str
    reference: UUID | None = Field(description="Find it in the log of the worker")


class AttemptResponse(BaseModel):
    attempt: int
    outcome: Literal["succeeded", "failed", "retry_scheduled", "lost", "cancelled"] | None = Field(
        description="Null while it is running"
    )
    started_at: datetime
    finished_at: datetime | None
    error: FailureDetail | None
    reason: FinalReason | None = Field(
        description="Why there was no other attempt after a failure. Null for older failures"
    )


class AttemptPage(BaseModel):
    items: list[AttemptResponse]
    next_cursor: str | None


class StepResponse(BaseModel):
    node_id: str
    name: str
    type: str
    state: StepState
    attempt: int
    retries: int = Field(description="Failures that were followed by another attempt")
    retry_at: datetime | None = Field(description="When the next attempt is due, while it waits")
    reused_from_run_id: UUID | None = Field(
        description="The run that executed it, if this one only uses its result"
    )
    last_attempt: AttemptResponse | None


class DataPreview(BaseModel):
    port: str
    size_bytes: int
    text: str = Field(description="The data as JSON text, or its beginning if it is long")
    is_complete: bool


class InputPreview(DataPreview):
    source: str
    source_port: str


class StepDetail(StepResponse):
    attempts: list[AttemptResponse] = Field(description="The latest ones, newest first")
    inputs: list[InputPreview] = Field(description="What arrived, in the order of the connections")
    input_count: int = Field(description="May be larger than the number of inputs shown")
    outputs: list[DataPreview]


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


_Following = aliased(Run)
RECOVERED_BY = (
    select(_Following.id)
    .where(_Following.recovers_run_id == Run.id)
    .correlate(Run)
    .scalar_subquery()
    .label("recovered_by_run_id")
)
TRIGGER = case(
    (Run.recovers_run_id.is_not(None), Trigger.RECOVERY),
    (Run.idempotency_key.startswith(SCHEDULE_KEY_PREFIX), Trigger.SCHEDULE),
    (Run.idempotency_key.startswith(HOOK_KEY_PREFIX), Trigger.WEBHOOK),
    else_=Trigger.MANUAL,
).label("trigger")
_ELSEWHERE: dict[str, Any] = {
    "trigger": TRIGGER,
    "workflow_name": WorkflowVersion.name.label("workflow_name"),
    "recovered_by_run_id": RECOVERED_BY,
}
SUMMARY = tuple(
    _ELSEWHERE[name] if name in _ELSEWHERE else getattr(Run, name)
    for name in RunSummary.model_fields
    if name != "step_counts"
)
VERSION_OF_RUN = (WorkflowVersion.workflow_id == Run.workflow_id) & (
    WorkflowVersion.version == Run.workflow_version
)

_TEXT = cast(StepOutput.data, Text)
PREVIEW = (
    func.octet_length(_TEXT).label("size_bytes"),
    func.left(_TEXT, PREVIEW_CHARACTERS).label("text"),
    (func.length(_TEXT) <= PREVIEW_CHARACTERS).label("is_complete"),
)
NODES = text("""
    SELECT node ->> 'id', node ->> 'name', node ->> 'type'
    FROM runs
    JOIN workflow_versions v ON v.workflow_id = runs.workflow_id AND v.version = workflow_version,
        json_array_elements(v.definition -> 'nodes') node
    WHERE runs.id = :run_id AND node ->> 'id' = ANY(:node_ids)
""")
# A connection was active if there is an output at its source. A reused step has it in another run.
ARRIVED = text(f"""
    SELECT edge ->> 'target_port' AS port, edge ->> 'source' AS source,
        edge ->> 'source_port' AS source_port, octet_length(data::text) AS size_bytes,
        left(data::text, {PREVIEW_CHARACTERS}) AS text,
        length(data::text) <= {PREVIEW_CHARACTERS} AS is_complete, count(*) OVER () AS total
    FROM runs
    JOIN workflow_versions v ON v.workflow_id = runs.workflow_id AND v.version = workflow_version
    CROSS JOIN json_array_elements(v.definition -> 'edges') WITH ORDINALITY AS edges (edge, place)
    JOIN steps source ON source.run_id = runs.id AND source.node_id = edge ->> 'source'
    JOIN step_outputs o ON o.run_id = coalesce(source.reused_from_run_id, runs.id)
        AND o.node_id = source.node_id AND o.port = edge ->> 'source_port'
    WHERE runs.id = :run_id AND edge ->> 'target' = :node_id
    ORDER BY place LIMIT {MAX_INPUTS_SHOWN}
""")  # noqa: S608 - only constants of this module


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
    """The run is pending until the engine starts it, usually within a second."""
    if idempotency_key.startswith((HOOK_KEY_PREFIX, SCHEDULE_KEY_PREFIX)):
        message = "Keys that start with 'hook:' or 'schedule:' belong to webhooks and schedules."
        raise ApiError(422, "reserved_idempotency_key", message)
    document = await read_json_object(request, max_bytes=MAX_RUN_BYTES)
    wanted = parse_body(RunRequest, document)
    # Again as it is stored, because 1e15 becomes 1000000000000000.0. The engine has the same limit.
    stored = await asyncio.to_thread(lambda: canonical_json(thaw(wanted.input)))
    if len(stored.encode()) > MAX_RUN_BYTES:
        message = f"The input is larger than {MAX_RUN_BYTES // 1024} KiB when it is stored."
        raise ApiError(413, "content_too_large", message)

    async with transaction(request) as session:
        # The lock keeps the workflow from being archived until the run is saved.
        workflow = await find_workflow(session, workflow_id, lock="share")
        run = await _find_by_key(session, workflow_id, idempotency_key)
        if run is None:
            check_not_archived(workflow)
            plan = await plan_version(request, session, workflow_id, wanted.version)
            created = await create_run(
                session, plan, run_input=thaw(wanted.input), key=idempotency_key
            )
            run = await _find_by_key(session, workflow_id, idempotency_key)
        else:
            created = None
        request.state.target = run.id if run else None
        described = await describe_run(session, run.id) if run else None
    assert run and described  # noqa: S101 - it was found, or created just now by this or another request
    if created is None:
        same_version = wanted.version in (None, run.workflow_version)
        # Nobody can compare it any more if it was removed.
        same_input = run.emptied_at is not None or canonical_json(run.input) == stored
        if not (same_version and same_input):
            message = "This Idempotency-Key was used for a different run."
            raise ApiError(409, "idempotency_key_reused", message)
        response.status_code = 200
    prefix = request.url.path.partition("/workflows/")[0]
    response.headers["Location"] = f"{prefix}/runs/{run.id}"
    return described


@router.get("/runs", summary="List runs, newest first")
async def list_runs(  # noqa: PLR0913 - the parameters of the request
    request: Request,
    *,
    limit: Limit = 50,
    cursor: Cursor = None,
    workflow_id: UUID | None = None,
    state: RunState | None = None,
    chain_of: Annotated[
        UUID | None, Query(description="Only this run and those that continue each other with it")
    ] = None,
) -> RunPage:
    order = (Run.created_at, Run.id)
    query = (
        select(*SUMMARY)
        .join(WorkflowVersion, VERSION_OF_RUN)
        .order_by(*(column.desc() for column in order))
    )
    if workflow_id:
        query = query.where(Run.workflow_id == workflow_id)
    if state:
        query = query.where(Run.state == state)
    if after := decode_cursor(cursor, tuple[Moment, UUID]):
        query = query.where(tuple_(*order) < after)
    if chain_of:
        one = aliased(Run)
        first = select(func.coalesce(one.origin_run_id, one.id)).where(one.id == chain_of)
        origin = first.scalar_subquery()
        query = query.where(or_(Run.id == origin, Run.origin_run_id == origin))
    async with transaction(request) as session:
        rows = (await session.execute(query.limit(limit + 1))).all()
        counts = await _count_steps(session, [row.id for row in rows[:limit]])
    items = [RunSummary(**row._mapping, step_counts=counts[row.id]) for row in rows[:limit]]
    more = len(rows) > limit
    return RunPage(
        items=items,
        next_cursor=encode_cursor(items[-1].created_at, items[-1].id) if more else None,
    )


@router.get("/runs/{run_id}", summary="Read a run")
async def read_run(request: Request, run_id: UUID) -> RunResponse:
    async with transaction(request) as session:
        return await describe_run(session, run_id)


@router.post("/runs/{run_id}/cancel", summary="Cancel a run")
async def cancel_run(request: Request, run_id: UUID) -> RunResponse:
    """Nothing new is started, and results that arrive later are ignored.

    Repeating the request is harmless. It works without the engine, and also if this release lacks
    a node type of the workflow. What a step has already done outside FlowForge isn't undone.
    """
    async with transaction(request) as session:
        try:
            decision = await cancel_saved_run(session, run_id)
        except RunNotFoundError:
            raise run_not_found() from None
        if decision.ignored is Ignored.LATE:
            message = f"This run has already {decision.execution.run}."
            raise ApiError(409, "run_finished", message)
        return await describe_run(session, run_id)


@router.post("/runs/{run_id}/empty", summary="Remove the inputs and outputs of a run")
async def empty_run(request: Request, run_id: UUID) -> RunResponse:
    """This can't be undone. It includes all runs that continue each other with this one.

    States, times, events and reviews stay. None of these runs can be continued afterwards.
    """
    async with transaction(request) as session:
        try:
            emptied = await empty_chain(session, run_id)
        except ChainInUseError:
            message = "Something else is using this run or one of its chain. Try again."
            raise ApiError(409, "run_in_use", message) from None
        except ChainNotEndedError:
            message = "This run, or one that continues it, hasn't ended."
            raise ApiError(409, "run_not_finished", message) from None
        request.state.about = {"runs": len(emptied)}
        return await describe_run(session, run_id)


@router.get("/runs/{run_id}/steps", summary="List the steps of a run by node ID")
async def list_steps(
    request: Request, run_id: UUID, limit: Limit = 50, cursor: Cursor = None
) -> StepPage:
    query = _steps(run_id)
    if after := decode_cursor(cursor, tuple[Identifier]):
        query = query.where(Step.node_id > after[0])
    async with transaction(request) as session:
        await _check_run_exists(session, run_id)
        rows = (await session.execute(query.order_by(Step.node_id).limit(limit + 1))).all()
        nodes = await find_nodes(session, run_id, [row.Step.node_id for row in rows[:limit]])
    items = [StepResponse(**_describe_step(row, nodes)) for row in rows[:limit]]
    more = len(rows) > limit
    return StepPage(items=items, next_cursor=encode_cursor(items[-1].node_id) if more else None)


@router.get("/runs/{run_id}/steps/{node_id}", summary="Read a step with its attempts and data")
async def read_step(request: Request, run_id: UUID, node_id: NodeId) -> StepDetail:
    attempts = (
        select(StepAttempt)
        .where(StepAttempt.run_id == run_id, StepAttempt.node_id == node_id)
        .order_by(StepAttempt.attempt.desc())
        .limit(MAX_ATTEMPTS_SHOWN)
    )
    has_result = func.coalesce(Step.reused_from_run_id, Step.run_id)
    outputs = (
        select(StepOutput.port, *PREVIEW)
        .join(Step, (StepOutput.run_id == has_result) & (StepOutput.node_id == Step.node_id))
        .where(Step.run_id == run_id, Step.node_id == node_id)
        .order_by(StepOutput.port)
    )
    async with transaction(request) as session:
        step = (await session.execute(_steps(run_id).where(Step.node_id == node_id))).one_or_none()
        if step is None:
            raise await _step_not_found(session, run_id)
        nodes = await find_nodes(session, run_id, [node_id])
        described = _describe_step(step, nodes)
        history = [_describe_attempt(a) for a in await session.scalars(attempts)]
        sent = [DataPreview(**row._mapping) for row in await session.execute(outputs)]
        arrived = (await session.execute(ARRIVED, {"run_id": run_id, "node_id": node_id})).all()
    return StepDetail(
        **described,
        attempts=history,
        inputs=[
            InputPreview(**{k: v for k, v in row._mapping.items() if k != "total"})
            for row in arrived
        ],
        input_count=arrived[0].total if arrived else 0,
        outputs=sent,
    )


@router.get(
    "/runs/{run_id}/steps/{node_id}/attempts", summary="List all attempts of a step, newest first"
)
async def list_attempts(
    request: Request, run_id: UUID, node_id: NodeId, limit: Limit = 50, cursor: Cursor = None
) -> AttemptPage:
    query = select(StepAttempt).where(StepAttempt.run_id == run_id, StepAttempt.node_id == node_id)
    if after := decode_cursor(cursor, tuple[Number]):
        query = query.where(StepAttempt.attempt < after[0])
    async with transaction(request) as session:
        if await session.get(Step, (run_id, node_id)) is None:
            raise await _step_not_found(session, run_id)
        latest_first = query.order_by(StepAttempt.attempt.desc()).limit(limit + 1)
        items = [_describe_attempt(attempt) for attempt in await session.scalars(latest_first)]
    more = len(items) > limit
    items = items[:limit]
    return AttemptPage(items=items, next_cursor=encode_cursor(items[-1].attempt) if more else None)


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


async def describe_run(session: AsyncSession, run_id: UUID) -> RunResponse:
    query = select(*SUMMARY, Run.input).join(WorkflowVersion, VERSION_OF_RUN)
    row = (await session.execute(query.where(Run.id == run_id))).one_or_none()
    if row is None:
        raise run_not_found()
    counts = await _count_steps(session, [run_id])
    return RunResponse(**row._mapping, step_counts=counts[run_id])


async def keep_run(session: AsyncSession, run_id: UUID) -> None:
    """Nobody deletes or empties it until the transaction ends."""
    query = select(Run.id).where(Run.id == run_id).with_for_update(read=True, key_share=True)
    if await session.scalar(query) is None:
        raise run_not_found()


async def _count_steps(session: AsyncSession, run_ids: list[UUID]) -> dict[UUID, dict[str, int]]:
    query = (
        select(Step.run_id, Step.state, func.count())
        .where(Step.run_id.in_(run_ids))
        .group_by(Step.run_id, Step.state)
        .order_by(Step.state)
    )
    counts: dict[UUID, dict[str, int]] = {run_id: {} for run_id in run_ids}
    for run_id, state, count in await session.execute(query):
        counts[run_id][state] = count
    return counts


def _steps(run_id: UUID) -> Select[Step, StepAttempt]:
    # The attempt with the number of the step is the latest one.
    is_latest = (
        (StepAttempt.run_id == Step.run_id)
        & (StepAttempt.node_id == Step.node_id)
        & (StepAttempt.attempt == Step.attempt)
    )
    return select(Step, StepAttempt).outerjoin(StepAttempt, is_latest).where(Step.run_id == run_id)


async def find_nodes(
    session: AsyncSession, run_id: UUID, node_ids: list[str]
) -> dict[str, dict[str, str]]:
    """Read names and types from the version, without sending all of it to the API."""
    found = await session.execute(NODES, {"run_id": run_id, "node_ids": node_ids})
    return {node: {"name": name, "type": kind} for node, name, kind in found}


def _describe_step(row: Row[Step, StepAttempt], nodes: dict[str, dict[str, str]]) -> dict[str, Any]:
    step: Step = row.Step
    latest: StepAttempt | None = row.StepAttempt  # None before the first one.
    return {
        "node_id": step.node_id,
        "state": step.state,
        "attempt": step.attempt,
        "retries": step.retries,
        "retry_at": step.retry_at,
        "reused_from_run_id": step.reused_from_run_id,
        "last_attempt": _describe_attempt(latest) if latest else None,
        **nodes[step.node_id],
    }


def _describe_attempt(attempt: StepAttempt) -> AttemptResponse:
    error = None
    if attempt.error_code and attempt.error_message:
        error = FailureDetail(
            code=FailureCode(attempt.error_code),
            message=attempt.error_message,
            reference=attempt.error_reference,
        )
    return AttemptResponse.model_validate(
        {
            "attempt": attempt.attempt,
            "outcome": attempt.outcome,
            "started_at": attempt.started_at,
            "finished_at": attempt.finished_at,
            "error": error,
            "reason": attempt.final_reason,
        }
    )


async def plan_version(
    request: Request, session: AsyncSession, workflow_id: UUID, version: int | None
) -> ExecutionPlan:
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

    await check_format_allowed(request, session, document)
    return await prepare_plan(document)


async def prepare_plan(document: dict[str, Any]) -> ExecutionPlan:
    def prepare() -> ExecutionPlan:
        return plan_execution(read_definition(document), BUILTIN_TYPES)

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
        raise run_not_found()


async def _step_not_found(session: AsyncSession, run_id: UUID) -> ApiError:
    await _check_run_exists(session, run_id)
    return ApiError(404, "step_not_found", "This run has no such step.")


def run_not_found() -> ApiError:
    return ApiError(404, "run_not_found", "This run doesn't exist.")
