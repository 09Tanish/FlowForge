"""Continuing a run that has failed or was cancelled. docs/api/recovery.md has examples.

The run that has ended never changes. A new one takes over what succeeded, and executes the rest.
The core decides about each step, and what needs a confirmation.
"""

import logging
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Request, Response
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Row, select
from sqlalchemy.ext.asyncio import AsyncSession

from flowforge_api.database import transaction
from flowforge_api.errors import ApiError
from flowforge_api.requests import json_body, parse_body, read_json_object
from flowforge_api.runs import (
    RECOVERED_BY,
    VERSION_OF_RUN,
    RunResponse,
    describe_run,
    keep_run,
    prepare_plan,
    run_not_found,
)
from flowforge_api.workflows import (
    check_not_archived,
    check_recovery_allowed,
    find_workflow,
)
from flowforge_core.definition import Identifier
from flowforge_core.planning import ExecutionPlan
from flowforge_core.recovery import RecoveryError, RecoveryErrorCode, continue_run
from flowforge_core.states import ExecutionError, RunState, StepState
from flowforge_shared.runs import EndedRun, create_recovery_run, load_ended_run
from flowforge_shared.tables import Run, WorkflowVersion

logger = logging.getLogger(__name__)

# Enough to confirm every step of the largest workflow.
MAX_RECOVERY_BYTES = 1024 * 1024
MAX_STEPS_SHOWN = 50
RECOVERABLE = (RunState.FAILED, RunState.CANCELLED)

router = APIRouter(prefix="/runs", tags=["recovery"])


class RecoveryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True, hide_input_in_errors=True)

    confirm: list[Identifier] = Field(
        default_factory=list,
        description="Steps to execute again although nobody knows whether they had their effect",
    )


class RecoveryPreview(BaseModel):
    """What continuing a run would do. The numbers are null if they can't be worked out."""

    possible: bool = Field(description="Whether a request would create a run, once it confirms")
    obstacle: str | None = Field(description="The error code that a request would get")
    reused_step_count: int | None
    skipped_step_count: int | None
    repeated_step_count: int | None = Field(description="Steps that would be executed")
    needs_confirmation: list[str] = Field(description="Steps to be named in `confirm`")


class PlannedStep(BaseModel):
    node_id: str
    name: str
    type: str


class DoubtfulStep(PlannedStep):
    cause: Literal["failed", "interrupted"] = Field(
        description="It failed without saying whether it had its effect, or the run ended meanwhile"
    )


class RecoveryDetail(RecoveryPreview):
    run_id: UUID
    state: RunState
    started_at: datetime | None
    finished_at: datetime | None
    recovered_by_run_id: UUID | None = Field(description="The run that continues this one already")
    doubtful_steps: list[DoubtfulStep] = Field(description="Those that need a confirmation")
    reused_steps: list[PlannedStep] = Field(description=f"At most {MAX_STEPS_SHOWN}")
    skipped_steps: list[PlannedStep] = Field(description=f"At most {MAX_STEPS_SHOWN}")
    repeated_steps: list[PlannedStep] = Field(description=f"At most {MAX_STEPS_SHOWN}")


@router.get("/{run_id}/recovery", summary="Show what continuing a run would do")
async def preview_recovery(request: Request, run_id: UUID) -> RecoveryDetail:
    """Nothing is created. Every other request may change the answer."""
    async with transaction(request) as session:
        return await describe_recovery(request, session, run_id)


@router.post(
    "/{run_id}/recovery",
    status_code=201,
    summary="Continue a run that has failed or was cancelled in a new one",
    responses={200: {"model": RunResponse, "description": "It is being continued already"}},
    openapi_extra=json_body(RecoveryRequest, required=[]),
)
async def recover_run(request: Request, response: Response, run_id: UUID) -> RunResponse:
    """The new run takes over what succeeded, and executes the rest.

    Each run is continued once. Another request gets the same run, whatever it confirms.
    """
    document = await read_json_object(request, max_bytes=MAX_RECOVERY_BYTES)
    wanted = parse_body(RecoveryRequest, document)
    async with transaction(request) as session:
        ended = await _find_run(session, run_id)
        # Before anything else is locked. It keeps the workflow from being archived meanwhile. The
        # run is only kept from being deleted or emptied: it has ended, or it is refused.
        workflow = await find_workflow(session, ended.workflow_id, lock="share")
        run = await _find_run(session, run_id)
        created = False
        if run.recovered_by_run_id is None:
            _check_recoverable(run)
            await keep_run(session, run_id)
            run = await _find_run(session, run_id)
            _check_recoverable(run)
            check_not_archived(workflow)
            await check_recovery_allowed(request, session)
            plan = await prepare_plan(run.definition)
            try:
                saved = await load_ended_run(session, plan, run_id)
                created = await create_recovery_run(session, plan, saved, wanted.confirm)
            except RecoveryError as error:
                raise _refused(error, wanted.confirm) from None
            except ExecutionError as error:
                raise _inconsistent(run_id, error) from error
            run = await _find_run(session, run_id)
        # What somebody vouched for, because they looked into the other system.
        request.state.about = {"new_run": str(run.recovered_by_run_id), "confirmed": wanted.confirm}
        described = await describe_run(session, run.recovered_by_run_id)
    if not created:
        response.status_code = 200
    prefix = request.url.path.partition("/runs/")[0]
    response.headers["Location"] = f"{prefix}/runs/{described.id}"
    return described


async def describe_recovery(
    request: Request, session: AsyncSession, run_id: UUID
) -> RecoveryDetail:
    """Ask the same questions as a request, but without a lock and without saving anything."""
    run = await _find_run(session, run_id)
    obstacle = None
    if not run.recovered_by_run_id:
        try:
            _check_recoverable(run)
            check_not_archived(await find_workflow(session, run.workflow_id))
            await check_recovery_allowed(request, session)
        except ApiError as error:
            obstacle = error.code
    planned: dict[str, Any] = {
        "reused_step_count": None,
        "skipped_step_count": None,
        "repeated_step_count": None,
        "needs_confirmation": [],
        "doubtful_steps": [],
        "reused_steps": [],
        "skipped_steps": [],
        "repeated_steps": [],
    }
    if run.state in RECOVERABLE and not run.emptied_at:
        try:
            plan = await prepare_plan(run.definition)
            planned = _describe_steps(plan, await load_ended_run(session, plan, run_id))
        except ExecutionError as error:
            obstacle = obstacle or _inconsistent(run_id, error).code
        except ApiError as error:
            obstacle = obstacle or error.code
    return RecoveryDetail(
        run_id=run_id,
        state=run.state,
        started_at=run.started_at,
        finished_at=run.finished_at,
        recovered_by_run_id=run.recovered_by_run_id,
        possible=obstacle is None and run.recovered_by_run_id is None,
        obstacle=obstacle,
        **planned,
    )


def _describe_steps(plan: ExecutionPlan, ended: EndedRun) -> dict[str, Any]:
    """What a request would save if it confirms everything that is in doubt."""
    following = continue_run(
        plan,
        ended.record,
        failures=ended.failures,
        interrupted=ended.interrupted,
        confirmed=frozenset(ended.in_doubt),
    )
    nodes = {
        node.id: PlannedStep(node_id=node.id, name=node.name, type=node.type)
        for node in plan.definition.nodes
    }
    planned: dict[str, Any] = {
        "needs_confirmation": list(ended.in_doubt),
        "doubtful_steps": [
            DoubtfulStep(
                **nodes[node].model_dump(),
                cause="interrupted" if node in ended.interrupted else "failed",
            )
            for node in ended.in_doubt
        ],
    }
    for name, state in (
        ("reused", StepState.REUSED),
        ("skipped", StepState.SKIPPED),
        ("repeated", StepState.PENDING),
    ):
        steps = [node for node in plan.order if following.execution.steps[node].state is state]
        planned[f"{name}_step_count"] = len(steps)
        planned[f"{name}_steps"] = [nodes[node] for node in steps[:MAX_STEPS_SHOWN]]
    return planned


async def _find_run(session: AsyncSession, run_id: UUID) -> Row[*tuple[Any, ...]]:
    query = select(
        Run.workflow_id,
        Run.state,
        Run.started_at,
        Run.finished_at,
        Run.emptied_at,
        RECOVERED_BY,
        WorkflowVersion.definition,
    ).join(WorkflowVersion, VERSION_OF_RUN)
    run = (await session.execute(query.where(Run.id == run_id))).one_or_none()
    if run is None:
        raise run_not_found()
    return run


def _check_recoverable(run: Row[*tuple[Any, ...]]) -> None:
    if run.state not in RECOVERABLE:
        message = f"This run is {run.state}. Only one that has failed or was cancelled can go on."
        raise ApiError(409, "run_not_recoverable", message)
    if run.emptied_at:
        message = "An administrator removed the data of this run, so nothing can go on with it."
        raise ApiError(409, "run_emptied", message)


def _refused(error: RecoveryError, confirm: list[str]) -> Exception:
    if error.code is RecoveryErrorCode.CONFIRMATION_REQUIRED:
        message = (
            "Nobody knows whether these steps had their effect. "
            'Name them in "confirm" to execute them again.'
        )
        return ApiError(409, "confirmation_required", message, nodes=error.nodes)
    if error.code is RecoveryErrorCode.CONFIRMATION_NOT_NEEDED:
        message = "This step doesn't exist, or needs no confirmation"
        return RequestValidationError(
            [
                {"loc": ("body", "confirm", place), "msg": message}
                for place, node in enumerate(confirm)
                if node in error.nodes
            ]
        )
    return error


def _inconsistent(run_id: UUID, error: ExecutionError) -> ApiError:
    logger.error("This run can't be continued", exc_info=error, extra={"run_id": run_id})
    message = "What is saved of this run is incomplete or contradicts its workflow."
    return ApiError(409, "run_not_recoverable", message)
