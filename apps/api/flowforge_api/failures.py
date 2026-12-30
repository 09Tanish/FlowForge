"""Failed runs, and what people found out about them. docs/api/failures.md has examples.

Nothing is saved when a run fails: the list comes from the runs and their attempts. Only the reviews
have a table, and a review never changes a run.
"""

from collections import defaultdict
from collections.abc import Sequence
from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import ColumnElement, Row, delete, exists, func, select, text, tuple_
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from flowforge_api.database import transaction
from flowforge_api.errors import ApiError
from flowforge_api.recovery import RecoveryPreview, describe_recovery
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
from flowforge_api.runs import RECOVERED_BY, VERSION_OF_RUN, FailureDetail
from flowforge_core.failures import FailureCode, RunFailureCode
from flowforge_core.json_values import StorableText
from flowforge_core.retries import FinalReason
from flowforge_core.states import RunState
from flowforge_shared.tables import (
    MAX_NOTE_CHARACTERS,
    ReviewStatus,
    Run,
    RunReview,
    StepAttempt,
    WorkflowVersion,
)

MAX_STEPS_SHOWN = 20
# Enough for a note in which every character is written as an escape sequence.
MAX_REVIEW_BYTES = 32 * 1024

router = APIRouter(prefix="/failures", tags=["failures"])


class FailedStep(BaseModel):
    node_id: str
    name: str
    type: str
    attempts: int
    retries: int = Field(description="Attempts that failed and were followed by a retry")
    lost_attempts: int = Field(description="Attempts before the last one whose worker disappeared")
    reason: FinalReason | None = Field(
        description="Why there was no other attempt. Null for older failures"
    )
    error: FailureDetail


class ReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True, hide_input_in_errors=True)

    status: ReviewStatus = Field(description="`open` removes the review with its note")
    note: Annotated[StorableText, Field(max_length=MAX_NOTE_CHARACTERS)] = Field(
        default="", description="Readable for everybody. Don't put passwords in it."
    )


class ReviewResponse(BaseModel):
    status: ReviewStatus
    note: str
    updated_at: datetime | None = Field(description="Null while nobody has reviewed it")


class FailureResponse(BaseModel):
    run_id: UUID
    workflow_id: UUID
    workflow_version: int
    workflow_name: str = Field(description="The name in the version that ran")
    failed_at: datetime
    error_code: RunFailureCode | None = Field(
        description="Why it failed, if that wasn't because of a step"
    )
    failed_step_count: int = Field(description="May be larger than the number of steps shown")
    failed_steps: list[FailedStep] = Field(
        description=f"At most {MAX_STEPS_SHOWN}, those that failed first"
    )
    review: ReviewResponse
    recovers_run_id: UUID | None = Field(description="The run that this one continues")
    recovered_by_run_id: UUID | None = Field(description="The run that continues this one")


class FailureWithRecovery(FailureResponse):
    recovery: RecoveryPreview = Field(description="What continuing it would do")


class FailurePage(BaseModel):
    items: list[FailureResponse]
    next_cursor: str | None


ORDER = (Run.finished_at, Run.id)
FAILURES = (
    select(
        Run.id.label("run_id"),
        Run.workflow_id,
        Run.workflow_version,
        WorkflowVersion.name.label("workflow_name"),
        Run.finished_at.label("failed_at"),
        Run.error_code,
        RunReview.status,
        RunReview.note,
        RunReview.updated_at,
        Run.recovers_run_id,
        RECOVERED_BY,
    )
    .join(WorkflowVersion, VERSION_OF_RUN)
    .outerjoin(RunReview, RunReview.run_id == Run.id)
    .where(Run.state == RunState.FAILED)
)
# A failed step has exactly one failed attempt, its last one.
FAILED_STEPS = text(f"""
    SELECT * FROM (
        SELECT run_id, node_id, a.attempt, retries, final_reason, error_code, error_message,
            error_reference, count(*) OVER (PARTITION BY run_id) AS total,
            row_number() OVER (PARTITION BY run_id ORDER BY finished_at, node_id) AS place
        FROM step_attempts a JOIN steps USING (run_id, node_id)
        WHERE run_id = ANY(:run_ids) AND outcome = 'failed'
    ) AS failed
    WHERE place <= {MAX_STEPS_SHOWN} ORDER BY run_id, place
""")  # noqa: S608 - only a constant of this module
# Reads each version once, however many of its runs have failed.
NODES = text("""
    SELECT workflow_id, version, node ->> 'id' AS id, node ->> 'name' AS name,
        node ->> 'type' AS type
    FROM workflow_versions, json_array_elements(definition -> 'nodes') AS node
    WHERE (workflow_id, version) IN (
        SELECT workflow_id, workflow_version FROM runs WHERE id = ANY(:run_ids)
    ) AND node ->> 'id' = ANY(:node_ids)
""")


@router.get("", summary="List failed runs, the latest first")
async def list_failures(  # noqa: PLR0913 - the parameters of the request
    request: Request,
    *,
    limit: Limit = 50,
    cursor: Cursor = None,
    workflow_id: UUID | None = None,
    reason: Annotated[
        FinalReason | RunFailureCode | None,
        Query(description="Why a step wasn't tried again, or `deadline_exceeded`"),
    ] = None,
    code: Annotated[FailureCode | None, Query(description="What went wrong in a step")] = None,
    review: ReviewStatus | None = None,
    recovered: Annotated[
        bool | None, Query(description="Whether another run continues it already")
    ] = None,
) -> FailurePage:
    """With a reason and a code, one step has to have both."""
    query = FAILURES.where(*_conditions(workflow_id, reason, code, review, recovered))
    if after := decode_cursor(cursor, tuple[Moment, UUID]):
        query = query.where(tuple_(*ORDER) < after)
    query = query.order_by(*(column.desc() for column in ORDER))
    async with transaction(request) as session:
        rows = (await session.execute(query.limit(limit + 1))).all()
        items = await _describe(session, rows[:limit])
    more = len(rows) > limit
    return FailurePage(
        items=items,
        next_cursor=encode_cursor(items[-1].failed_at, items[-1].run_id) if more else None,
    )


@router.get("/{run_id}", summary="Read a failed run")
async def read_failure(request: Request, run_id: UUID) -> FailureWithRecovery:
    async with transaction(request) as session:
        rows = (await session.execute(FAILURES.where(Run.id == run_id))).all()
        if not rows:
            raise _failure_not_found()
        failure = (await _describe(session, rows))[0]
        recovery = await describe_recovery(request, session, run_id)
    return FailureWithRecovery(**failure.model_dump(), recovery=recovery.model_dump())


@router.put(
    "/{run_id}/review",
    summary="Save what people found out about a failed run",
    openapi_extra=json_body(ReviewRequest, required=["status"]),
)
async def save_review(request: Request, run_id: UUID) -> ReviewResponse:
    """Replace the review. The last change wins, and nothing happens to the run."""
    document = await read_json_object(request, max_bytes=MAX_REVIEW_BYTES)
    wanted = parse_body(ReviewRequest, document)
    is_open = wanted.status is ReviewStatus.OPEN
    if is_open and wanted.note:
        message = "An open failure has no note. Choose another status, or send it without the note."
        raise ApiError(422, "note_not_allowed", message)
    async with transaction(request) as session:
        # A failed run never changes again, but it may be deleted in this moment.
        failed = select(Run.id).where(Run.id == run_id, Run.state == "failed")
        if not await session.scalar(failed.with_for_update(read=True, key_share=True)):
            raise _failure_not_found()
        updated_at = None
        if is_open:
            await session.execute(delete(RunReview).where(RunReview.run_id == run_id))
        else:
            values = {"status": wanted.status, "note": wanted.note, "updated_at": func.now()}
            statement = insert(RunReview).values(run_id=run_id, **values)
            updated_at = await session.scalar(
                statement.on_conflict_do_update(
                    index_elements=[RunReview.run_id], set_=values
                ).returning(RunReview.updated_at)
            )
    return ReviewResponse(status=wanted.status, note=wanted.note, updated_at=updated_at)


def _conditions(
    workflow_id: UUID | None,
    reason: FinalReason | RunFailureCode | None,
    code: FailureCode | None,
    review: ReviewStatus | None,
    recovered: bool | None,
) -> list[ColumnElement[bool]]:
    conditions: list[ColumnElement[bool]] = []
    if workflow_id:
        conditions.append(Run.workflow_id == workflow_id)
    if review is ReviewStatus.OPEN:
        conditions.append(RunReview.run_id.is_(None))
    elif review:
        conditions.append(RunReview.status == review)
    if recovered is not None:
        following = aliased(Run)
        is_recovered = exists().where(following.recovers_run_id == Run.id)
        conditions.append(is_recovered if recovered else ~is_recovered)
    of_step = []
    if isinstance(reason, RunFailureCode):
        conditions.append(Run.error_code == reason)
    elif reason:
        of_step.append(StepAttempt.final_reason == reason)
    if code:
        of_step.append(StepAttempt.error_code == code)
    if of_step:
        failed = select(StepAttempt.run_id).where(StepAttempt.outcome == "failed", *of_step)
        conditions.append(Run.id.in_(failed))
    return conditions


async def _describe(
    session: AsyncSession, rows: Sequence[Row[*tuple[Any, ...]]]
) -> list[FailureResponse]:
    run_ids = [row.run_id for row in rows]
    steps = defaultdict(list)
    for step in await session.execute(FAILED_STEPS, {"run_ids": run_ids}):
        steps[step.run_id].append(step)
    node_ids = list({step.node_id for found in steps.values() for step in found})
    nodes = {
        (node.workflow_id, node.version, node.id): node
        for node in await session.execute(NODES, {"run_ids": run_ids, "node_ids": node_ids})
    }
    return [
        FailureResponse(
            run_id=row.run_id,
            workflow_id=row.workflow_id,
            workflow_version=row.workflow_version,
            workflow_name=row.workflow_name,
            failed_at=row.failed_at,
            error_code=row.error_code,
            failed_step_count=steps[row.run_id][0].total if steps[row.run_id] else 0,
            failed_steps=[
                _describe_step(step, nodes[row.workflow_id, row.workflow_version, step.node_id])
                for step in steps[row.run_id]
            ],
            review=ReviewResponse(
                status=row.status or ReviewStatus.OPEN,
                note=row.note or "",
                updated_at=row.updated_at,
            ),
            recovers_run_id=row.recovers_run_id,
            recovered_by_run_id=row.recovered_by_run_id,
        )
        for row in rows
    ]


def _describe_step(step: Row[Any], node: Row[Any]) -> FailedStep:
    return FailedStep(
        node_id=step.node_id,
        name=node.name,
        type=node.type,
        attempts=step.attempt,
        retries=step.retries,
        # Each attempt before the last one was followed by a retry, or got lost.
        lost_attempts=step.attempt - 1 - step.retries,
        reason=step.final_reason,
        error=FailureDetail(
            code=step.error_code, message=step.error_message, reference=step.error_reference
        ),
    )


def _failure_not_found() -> ApiError:
    return ApiError(404, "failure_not_found", "There is no failed run with this ID.")
