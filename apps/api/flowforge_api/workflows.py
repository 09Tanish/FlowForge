"""Workflows, their drafts and their published versions. docs/api/workflows.md has examples."""

import asyncio
from contextlib import suppress
from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Header, Path, Request, Response
from pydantic import BaseModel, ValidationError
from sqlalchemy import func, insert, select, tuple_, update
from sqlalchemy.ext.asyncio import AsyncSession

from flowforge_api.database import transaction
from flowforge_api.errors import ApiError, IssueDetail
from flowforge_api.requests import (
    Cursor,
    Limit,
    Moment,
    Number,
    decode_cursor,
    encode_cursor,
    read_json_object,
    workflow_body,
)
from flowforge_core.builtin import BUILTIN_TYPES
from flowforge_core.definition import (
    SCHEMA_VERSION,
    SCHEMA_VERSIONS,
    AnyDefinition,
    is_format_2,
    read_definition,
)
from flowforge_core.issues import Issue, IssueCode, ValidationResult
from flowforge_core.serialization import canonical_json, to_document
from flowforge_core.validation import validate_document, validate_workflow
from flowforge_shared import metrics
from flowforge_shared.database import log_when_committed
from flowforge_shared.rollout import format_refusal, switch_refusal
from flowforge_shared.tables import Credential, Worker, Workflow, WorkflowVersion

# Enough for a workflow with 10,000 nodes. The core limits the number of nodes and edges.
MAX_WORKFLOW_BYTES = 10 * 1024 * 1024

router = APIRouter(prefix="/workflows", tags=["workflows"])

VersionNumber = Annotated[int, Path(ge=1, le=2**31 - 1)]
IfMatch = Annotated[
    str | None,
    Header(description='Required. The `ETag` of the workflow that the change is based on: `"3"`.'),
]


class WorkflowSummary(BaseModel):
    id: UUID
    name: str
    revision: int
    latest_version: int | None
    created_at: datetime
    updated_at: datetime
    archived_at: datetime | None


class WorkflowResponse(WorkflowSummary):
    draft: AnyDefinition


class WorkflowPage(BaseModel):
    items: list[WorkflowSummary]
    next_cursor: str | None


class ValidationResponse(BaseModel):
    is_valid: bool
    issues: list[IssueDetail]


class VersionSummary(BaseModel):
    workflow_id: UUID
    version: int
    published_at: datetime


class VersionResponse(VersionSummary):
    definition: AnyDefinition


class PublishResponse(VersionResponse):
    revision: int
    warnings: list[IssueDetail]


class VersionPage(BaseModel):
    items: list[VersionSummary]
    next_cursor: str | None


LATEST_VERSION = (
    select(func.max(WorkflowVersion.version))
    .where(WorkflowVersion.workflow_id == Workflow.id)
    .correlate(Workflow)
    .scalar_subquery()
)


@router.post(
    "",
    status_code=201,
    summary="Create a workflow with a draft",
    openapi_extra=workflow_body(required=["name"]),
)
async def create_workflow(request: Request, response: Response) -> WorkflowResponse:
    document = await read_json_object(request, max_bytes=MAX_WORKFLOW_BYTES)
    workflow_id = uuid4()
    document = {"schema_version": SCHEMA_VERSION} | document
    draft = await _read_draft(request, document, workflow_id, version=1)
    async with transaction(request) as session:
        workflow = Workflow(id=workflow_id, draft=to_document(draft))
        session.add(workflow)
        request.state.target = workflow_id
        await session.flush()
        await session.refresh(workflow)
    response.headers["Location"] = f"{request.url.path}/{workflow_id}"
    return _describe(response, workflow, draft, latest_version=None)


@router.get("", summary="List workflows, newest first")
async def list_workflows(
    request: Request, limit: Limit = 50, cursor: Cursor = None, include_archived: bool = False
) -> WorkflowPage:
    order = (Workflow.created_at, Workflow.id)
    query = select(
        Workflow.id,
        Workflow.name,
        Workflow.revision,
        LATEST_VERSION.label("latest_version"),
        Workflow.created_at,
        Workflow.updated_at,
        Workflow.archived_at,
    ).order_by(*(column.desc() for column in order))
    if not include_archived:
        query = query.where(Workflow.archived_at.is_(None))
    if after := decode_cursor(cursor, tuple[Moment, UUID]):
        query = query.where(tuple_(*order) < after)
    async with transaction(request) as session:
        rows = (await session.execute(query.limit(limit + 1))).all()
    items = [WorkflowSummary(**row._mapping) for row in rows[:limit]]
    more = len(rows) > limit
    return WorkflowPage(
        items=items,
        next_cursor=encode_cursor(items[-1].created_at, items[-1].id) if more else None,
    )


@router.get("/{workflow_id}", summary="Read a workflow and its draft")
async def read_workflow(
    request: Request, response: Response, workflow_id: UUID
) -> WorkflowResponse:
    async with transaction(request) as session:
        workflow = await find_workflow(session, workflow_id)
        latest = await _latest_version(session, workflow_id)
    return _describe(response, workflow, await _load(workflow.draft), latest)


@router.patch(
    "/{workflow_id}",
    summary="Replace the given fields of the draft",
    openapi_extra=workflow_body(required=[]),
)
async def update_draft(
    request: Request, response: Response, workflow_id: UUID, if_match: IfMatch = None
) -> WorkflowResponse:
    changes = await read_json_object(request, max_bytes=MAX_WORKFLOW_BYTES)
    async with transaction(request) as session:
        workflow = await _lock_for_change(session, workflow_id, if_match)
        version = workflow.draft["version"]
        draft = await _read_draft(request, workflow.draft | changes, workflow_id, version)
        document = to_document(draft)
        # As text, because Python considers 1, 1.0 and true equal.
        if canonical_json(document) != canonical_json(workflow.draft):
            await _save(session, workflow, draft=document, updated_at=func.now())
        latest = await _latest_version(session, workflow_id)
    return _describe(response, workflow, draft, latest)


@router.post("/{workflow_id}/validate", summary="Check whether the draft can be published")
async def validate_draft(request: Request, workflow_id: UUID) -> ValidationResponse:
    async with transaction(request) as session:
        workflow = await find_workflow(session, workflow_id)
        definition = await _load(workflow.draft)
        result = await _check(session, definition)
    issues = [IssueDetail.of(issue) for issue in result.issues]
    return ValidationResponse(is_valid=result.is_valid, issues=issues)


@router.post("/{workflow_id}/publish", status_code=201, summary="Publish the draft as a version")
async def publish(
    request: Request, response: Response, workflow_id: UUID, if_match: IfMatch = None
) -> PublishResponse:
    async with transaction(request) as session:
        workflow = await _lock_for_change(session, workflow_id, if_match)
        await check_format_allowed(request, session, workflow.draft)
        definition = await _load(workflow.draft)
        result = await _check(session, definition)
        if not result.is_valid:
            message = "The draft has errors, so it can't be published."
            raise ApiError(422, "invalid_workflow", message, issues=result.issues)
        published_at = await session.scalar(
            insert(WorkflowVersion)
            .values(workflow_id=workflow_id, version=definition.version, definition=workflow.draft)
            .returning(WorkflowVersion.published_at)
        )
        assert published_at  # noqa: S101 - RETURNING always gives the new row
        # The draft goes on as the next version.
        next_draft = workflow.draft | {"version": definition.version + 1}
        await _save(session, workflow, draft=next_draft, updated_at=func.now())
        metrics.when_committed(lambda: metrics.count("flowforge_workflow_versions_published_total"))
        log_when_committed(
            session,
            "Workflow published",
            event="workflow_published",
            workflow_id=workflow_id,
            version=definition.version,
            steps=len(definition.nodes),
        )
    response.headers["ETag"] = etag(workflow.revision)
    response.headers["Location"] = (
        f"{request.url.path.removesuffix('/publish')}/versions/{definition.version}"
    )
    return PublishResponse(
        workflow_id=workflow_id,
        version=definition.version,
        published_at=published_at,
        definition=definition,
        revision=workflow.revision,
        warnings=[IssueDetail.of(issue) for issue in result.issues],
    )


@router.get("/{workflow_id}/versions", summary="List published versions, newest first")
async def list_versions(
    request: Request, workflow_id: UUID, limit: Limit = 50, cursor: Cursor = None
) -> VersionPage:
    query = (
        select(WorkflowVersion.workflow_id, WorkflowVersion.version, WorkflowVersion.published_at)
        .where(WorkflowVersion.workflow_id == workflow_id)
        .order_by(WorkflowVersion.version.desc())
    )
    if before := decode_cursor(cursor, tuple[Number]):
        query = query.where(WorkflowVersion.version < before[0])
    async with transaction(request) as session:
        await find_workflow(session, workflow_id)
        rows = (await session.execute(query.limit(limit + 1))).all()
    items = [VersionSummary(**row._mapping) for row in rows[:limit]]
    more = len(rows) > limit
    return VersionPage(items=items, next_cursor=encode_cursor(items[-1].version) if more else None)


@router.get("/{workflow_id}/versions/{version}", summary="Read a published version")
async def read_version(
    request: Request, workflow_id: UUID, version: VersionNumber
) -> VersionResponse:
    async with transaction(request) as session:
        found = await session.get(WorkflowVersion, (workflow_id, version))
    if found is None:
        raise ApiError(404, "version_not_found", "This version doesn't exist.")
    return VersionResponse(
        workflow_id=workflow_id,
        version=version,
        published_at=found.published_at,
        definition=await _load(found.definition),
    )


@router.post("/{workflow_id}/archive", summary="Archive a workflow and keep its history")
async def archive(
    request: Request, response: Response, workflow_id: UUID, if_match: IfMatch = None
) -> WorkflowResponse:
    async with transaction(request) as session:
        workflow = await _lock_for_change(session, workflow_id, if_match)
        await _save(session, workflow, archived_at=func.now())
        latest = await _latest_version(session, workflow_id)
    return _describe(response, workflow, await _load(workflow.draft), latest)


async def find_workflow(
    session: AsyncSession, workflow_id: UUID, *, lock: Literal["share", "change"] | None = None
) -> Workflow:
    """Find a workflow. With a lock, nobody else can change it until the transaction ends."""
    for_update = {"read": lock == "share"} if lock else None
    workflow = await session.get(Workflow, workflow_id, with_for_update=for_update)
    if workflow is None:
        raise ApiError(404, "workflow_not_found", "This workflow doesn't exist.")
    return workflow


async def check_format_allowed(
    request: Request, session: AsyncSession, document: dict[str, Any]
) -> None:
    """Refuse to publish or start what uses retries, unless every process can execute it."""
    enabled = request.app.state.settings.api_retries_enabled
    if refused := await format_refusal(session, document, enabled=enabled):
        raise ApiError(409, *refused)


async def check_recovery_allowed(request: Request, session: AsyncSession) -> None:
    """Refuse to continue a run, also one of format 1, unless every process can execute it."""
    enabled = request.app.state.settings.api_retries_enabled
    what, does = "Recovery runs", "execute recovery runs"
    unable = ~Worker.recovers_runs
    if refused := await switch_refusal(session, unable, what, does, enabled=enabled):
        raise ApiError(409, *refused)


def check_not_archived(workflow: Workflow) -> None:
    if workflow.archived_at:
        raise ApiError(409, "workflow_archived", "This workflow is archived.")


async def _lock_for_change(
    session: AsyncSession, workflow_id: UUID, if_match: str | None
) -> Workflow:
    """Wait for other changes of this workflow, then refuse if the caller hasn't seen them."""
    if if_match is None:
        message = "Send the ETag of the workflow in If-Match, so that no other change is lost."
        raise ApiError(428, "revision_required", message)
    workflow = await find_workflow(session, workflow_id, lock="change")
    check_not_archived(workflow)
    if if_match != etag(workflow.revision):
        message = "The workflow has changed in the meantime. Read it again."
        raise ApiError(412, "revision_outdated", message)
    return workflow


async def _save(session: AsyncSession, workflow: Workflow, **values: Any) -> None:
    """Change a locked workflow and give it the next revision."""
    # Not by assignment: SQLAlchemy would skip a change from 1 to true, which are equal in Python.
    await session.execute(
        update(Workflow)
        .where(Workflow.id == workflow.id)
        .values(revision=Workflow.revision + 1, **values)
        .execution_options(synchronize_session=False)
    )
    await session.refresh(workflow)


async def _latest_version(session: AsyncSession, workflow_id: UUID) -> int | None:
    query = select(func.max(WorkflowVersion.version))
    return await session.scalar(query.where(WorkflowVersion.workflow_id == workflow_id))


async def _read_draft(
    request: Request, document: dict[str, Any], workflow_id: UUID, version: int
) -> AnyDefinition:
    """Accept a draft that is well formed, even if it can't run yet. The server numbers it."""
    document = document | {"id": str(workflow_id), "version": version}
    enabled = request.app.state.settings.api_retries_enabled
    formats = SCHEMA_VERSIONS if enabled else (SCHEMA_VERSION,)
    with suppress(ValidationError):
        if enabled or not is_format_2(document):
            return await _load(document)
    result = await asyncio.to_thread(validate_document, document, BUILTIN_TYPES, formats=formats)
    format_codes = (IssueCode.INVALID_FORMAT, IssueCode.UNSUPPORTED_SCHEMA_VERSION)
    issues = [issue for issue in result.issues if issue.code in format_codes]
    raise ApiError(422, "invalid_format", "The workflow isn't well formed.", issues=issues)


# In threads, because a large workflow takes long enough to delay other requests.
async def _load(document: dict[str, Any]) -> AnyDefinition:
    return await asyncio.to_thread(read_definition, document)


async def _validate(definition: AnyDefinition) -> ValidationResult:
    return await asyncio.to_thread(validate_workflow, definition, BUILTIN_TYPES)


async def _check(session: AsyncSession, definition: AnyDefinition) -> ValidationResult:
    """Validate, and then what only the server knows: whether the credentials exist."""
    result = await _validate(definition)
    if not result.is_valid:
        return result
    used = [
        (index, node.id, UUID(node.settings["credential"]))
        for index, node in enumerate(definition.nodes)
        if node.type.startswith("http.") and node.settings.get("credential")
    ]
    if not used:
        return result
    usable = select(Credential.id).where(
        Credential.id.in_([credential for *_, credential in used]), Credential.disabled_at.is_(None)
    )
    known = set(await session.scalars(usable))
    missing = [
        Issue(
            IssueCode.UNKNOWN_CREDENTIAL,
            "The credential doesn't exist or is disabled.",
            ("nodes", index, "settings", "credential"),
            (node,),
        )
        for index, node, credential in used
        if credential not in known
    ]
    return ValidationResult.of([*result.issues, *missing])


def etag(revision: int) -> str:
    return f'"{revision}"'


def _describe(
    response: Response, workflow: Workflow, draft: AnyDefinition, latest_version: int | None
) -> WorkflowResponse:
    response.headers["ETag"] = etag(workflow.revision)
    return WorkflowResponse(
        id=workflow.id,
        name=workflow.name,
        revision=workflow.revision,
        latest_version=latest_version,
        created_at=workflow.created_at,
        updated_at=workflow.updated_at,
        archived_at=workflow.archived_at,
        draft=draft,
    )
