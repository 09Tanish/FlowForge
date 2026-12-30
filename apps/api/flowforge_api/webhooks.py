"""Webhooks: signed requests from outside that start runs. docs/api/webhooks.md has examples."""

import asyncio
import hmac
import secrets
from datetime import datetime
from hashlib import sha256
from typing import Annotated, Any
from uuid import UUID, uuid4

from fastapi import APIRouter, Header, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select, tuple_, update
from sqlalchemy.ext.asyncio import AsyncSession

from flowforge_api.credentials import require_vault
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
from flowforge_api.runs import HOOK_KEY_PREFIX, MAX_RUN_BYTES, plan_version
from flowforge_api.workflows import check_not_archived, find_workflow
from flowforge_core.json_values import check_json_value
from flowforge_core.serialization import InvalidJsonError, canonical_json, parse_json
from flowforge_core.states import RunState
from flowforge_shared.runs import create_run
from flowforge_shared.tables import Run, Webhook
from flowforge_shared.vault import UnreadableSecretError, Vault

DEFAULT_BODY_BYTES = 256 * 1024
MAX_DELIVERY = 100
TOLERANCE_SECONDS = 300

router = APIRouter(tags=["webhooks"])


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True, hide_input_in_errors=True)


Name = Annotated[str, Field(min_length=1, max_length=200)]
BodyLimit = Annotated[int, Field(ge=1, le=MAX_RUN_BYTES)]


class WebhookRequest(_Body):
    name: Name
    max_body_bytes: BodyLimit = DEFAULT_BODY_BYTES


class WebhookChange(_Body):
    name: Name | None = None
    enabled: bool | None = None
    max_body_bytes: BodyLimit | None = None


class WebhookResponse(BaseModel):
    id: UUID
    workflow_id: UUID
    name: str
    path: str = Field(description="Where to send the requests")
    enabled: bool
    max_body_bytes: int
    created_at: datetime
    updated_at: datetime
    last_received_at: datetime | None


class WebhookSecretResponse(WebhookResponse):
    secret: str = Field(description="Shown only here. Sign each request with it")


class WebhookPage(BaseModel):
    items: list[WebhookResponse]
    next_cursor: str | None


class DeliveryResponse(BaseModel):
    delivery_id: str
    run_id: UUID
    state: RunState
    created_at: datetime


class DeliveryPage(BaseModel):
    items: list[DeliveryResponse]
    next_cursor: str | None


class AcceptedResponse(BaseModel):
    run_id: UUID


@router.post(
    "/workflows/{workflow_id}/webhooks",
    status_code=201,
    summary="Create a webhook for a workflow",
    openapi_extra=json_body(WebhookRequest, required=["name"]),
)
async def create_webhook(
    request: Request, response: Response, workflow_id: UUID
) -> WebhookSecretResponse:
    vault = require_vault(request)
    wanted = parse_body(WebhookRequest, await _read(request))
    secret = secrets.token_urlsafe(32)
    async with transaction(request) as session:
        check_not_archived(await find_workflow(session, workflow_id, lock="share"))
        webhook = Webhook(
            id=uuid4(),
            workflow_id=workflow_id,
            name=wanted.name,
            secret=vault.seal({"secret": secret}),
            enabled=True,
            max_body_bytes=wanted.max_body_bytes,
        )
        session.add(webhook)
        request.state.target = webhook.id
        await session.flush()
        await session.refresh(webhook)
    response.headers["Cache-Control"] = "no-store"
    return WebhookSecretResponse(**_describe(request, webhook), secret=secret)


@router.get("/webhooks", summary="List webhooks, newest first")
async def list_webhooks(
    request: Request, limit: Limit = 50, cursor: Cursor = None, workflow_id: UUID | None = None
) -> WebhookPage:
    order = (Webhook.created_at, Webhook.id)
    query = select(Webhook).order_by(*(column.desc() for column in order))
    if workflow_id:
        query = query.where(Webhook.workflow_id == workflow_id)
    if after := decode_cursor(cursor, tuple[Moment, UUID]):
        query = query.where(tuple_(*order) < after)
    async with transaction(request) as session:
        found = (await session.scalars(query.limit(limit + 1))).all()
    items = [WebhookResponse(**_describe(request, one)) for one in found[:limit]]
    more = len(found) > limit
    return WebhookPage(
        items=items,
        next_cursor=encode_cursor(items[-1].created_at, items[-1].id) if more else None,
    )


@router.get("/webhooks/{webhook_id}", summary="Read a webhook, without its secret")
async def read_webhook(request: Request, webhook_id: UUID) -> WebhookResponse:
    async with transaction(request) as session:
        return WebhookResponse(**_describe(request, await _find(session, webhook_id)))


@router.patch(
    "/webhooks/{webhook_id}",
    summary="Rename, disable or enable a webhook",
    openapi_extra=json_body(WebhookChange, required=[]),
)
async def update_webhook(request: Request, webhook_id: UUID) -> WebhookResponse:
    changes = parse_body(WebhookChange, await _read(request))
    async with transaction(request) as session:
        webhook = await _find(session, webhook_id, lock=True)
        for name, value in changes.model_dump(exclude_none=True).items():
            setattr(webhook, name, value)
        webhook.updated_at = func.now()
        await session.flush()
        await session.refresh(webhook)
    return WebhookResponse(**_describe(request, webhook))


@router.post("/webhooks/{webhook_id}/rotate", summary="Replace the signing secret")
async def rotate_secret(
    request: Request, response: Response, webhook_id: UUID
) -> WebhookSecretResponse:
    """The old one stops working at once."""
    vault = require_vault(request)
    secret = secrets.token_urlsafe(32)
    async with transaction(request) as session:
        webhook = await _find(session, webhook_id, lock=True)
        webhook.secret = vault.seal({"secret": secret})
        webhook.updated_at = func.now()
        await session.flush()
        await session.refresh(webhook)
    response.headers["Cache-Control"] = "no-store"
    return WebhookSecretResponse(**_describe(request, webhook), secret=secret)


@router.get("/webhooks/{webhook_id}/deliveries", summary="List the runs that it started")
async def list_deliveries(
    request: Request, webhook_id: UUID, limit: Limit = 50, cursor: Cursor = None
) -> DeliveryPage:
    prefix = f"{HOOK_KEY_PREFIX}{webhook_id}:"
    order = (Run.created_at, Run.id)
    async with transaction(request) as session:
        webhook = await _find(session, webhook_id)
        query = (
            select(Run.id, Run.idempotency_key, Run.state, Run.created_at)
            .where(Run.workflow_id == webhook.workflow_id)
            .where(Run.idempotency_key.startswith(prefix, autoescape=True))
            .order_by(*(column.desc() for column in order))
        )
        if after := decode_cursor(cursor, tuple[Moment, UUID]):
            query = query.where(tuple_(*order) < after)
        rows = (await session.execute(query.limit(limit + 1))).all()
    items = [
        DeliveryResponse(
            delivery_id=row.idempotency_key.removeprefix(prefix),
            run_id=row.id,
            state=row.state,
            created_at=row.created_at,
        )
        for row in rows[:limit]
    ]
    more = len(rows) > limit
    return DeliveryPage(
        items=items,
        next_cursor=encode_cursor(items[-1].created_at, items[-1].run_id) if more else None,
    )


@router.post("/hooks/{webhook_id}", status_code=202, summary="Deliver a signed request")
async def receive(
    request: Request,
    webhook_id: UUID,
    x_flowforge_timestamp: Annotated[str, Header()] = "",
    x_flowforge_delivery: Annotated[str, Header()] = "",
    x_flowforge_signature: Annotated[str, Header()] = "",
) -> AcceptedResponse:
    """The body is a JSON object, and becomes the input of a run of the newest version.

    Signature: `v1=` and the HMAC-SHA256, in hex, of timestamp, ".", delivery ID, "." and the body.
    A repeated delivery ID gives the same run.
    """
    vault = require_vault(request)
    body = await _raw(request, MAX_RUN_BYTES)
    delivery = x_flowforge_delivery
    async with transaction(request) as session:
        webhook = await session.get(Webhook, webhook_id)
        now = await session.scalar(select(func.extract("epoch", func.clock_timestamp())))
    # One answer for every reason, and the same work, so that nothing can be found out.
    signed = is_signed(
        _secret_of(vault, webhook),
        x_flowforge_timestamp,
        delivery,
        body,
        x_flowforge_signature,
        now=float(now or 0),
    )
    is_name = 0 < len(delivery) <= MAX_DELIVERY and all("!" <= c <= "~" for c in delivery)
    if not (signed and is_name and webhook and webhook.enabled):
        message = "The request isn't signed correctly for an active webhook."
        raise ApiError(401, "invalid_signature", message)
    if len(body) > webhook.max_body_bytes:
        raise _too_large(webhook.max_body_bytes)
    run_input, stored = await _input(body)
    run_id = await _start(request, webhook, f"{HOOK_KEY_PREFIX}{webhook.id}:{delivery}", run_input)
    async with transaction(request) as session:
        run = (
            await session.execute(select(Run.input, Run.emptied_at).where(Run.id == run_id))
        ).one_or_none()
        await session.execute(
            update(Webhook).where(Webhook.id == webhook.id).values(last_received_at=func.now())
        )
    # Nobody can compare it any more if an administrator removed it.
    if run and not run.emptied_at and canonical_json(run.input) != stored:
        message = "This delivery ID was used for another body."
        raise ApiError(409, "idempotency_key_reused", message)
    return AcceptedResponse(run_id=run_id)


def signature(secret: str, timestamp: str, delivery: str, body: bytes) -> str:
    signed = f"{timestamp}.{delivery}.".encode() + body
    return "v1=" + hmac.new(secret.encode(), signed, sha256).hexdigest()


def is_signed(  # noqa: PLR0913 - the parts of the request
    secret: str, timestamp: str, delivery: str, body: bytes, given: str, *, now: float
) -> bool:
    expected = signature(secret, timestamp, delivery, body)
    matches = hmac.compare_digest(expected.encode(), given.encode())
    in_time = timestamp.isdecimal() and len(timestamp) <= 12  # noqa: PLR2004 - digits
    return matches and in_time and abs(now - int(timestamp)) <= TOLERANCE_SECONDS


async def _start(request: Request, webhook: Webhook, key: str, run_input: Any) -> UUID:
    query = select(Run.id).where(Run.workflow_id == webhook.workflow_id, Run.idempotency_key == key)
    async with transaction(request) as session:
        # The lock keeps the workflow from being archived until the run is saved.
        workflow = await find_workflow(session, webhook.workflow_id, lock="share")
        if run_id := await session.scalar(query):
            return run_id
        check_not_archived(workflow)
        plan = await plan_version(request, session, webhook.workflow_id, None)
        created = await create_run(session, plan, run_input=run_input, key=key)
        # None: the same delivery came twice at once, and the other one was first.
        run_id = created or await session.scalar(query)
    assert run_id  # noqa: S101 - created by one of the two
    return run_id


def _secret_of(vault: Vault, webhook: Webhook | None) -> str:
    if webhook:
        try:
            return vault.open(webhook.secret)["secret"]
        except UnreadableSecretError:
            pass
    return secrets.token_urlsafe(32)  # Nothing is signed with it.


async def _input(body: bytes) -> tuple[Any, str]:
    def read() -> tuple[Any, str]:
        document = parse_json(body)
        if not isinstance(document, dict):
            raise InvalidJsonError("it isn't an object")
        check_json_value(document)
        return document, canonical_json(document)

    try:
        document, stored = await asyncio.to_thread(read)
    except ValueError:
        message = "The body has to be a JSON object that can be stored."
        raise ApiError(400, "invalid_json", message) from None
    if len(stored.encode()) > MAX_RUN_BYTES:
        raise _too_large(MAX_RUN_BYTES)
    return document, stored


async def _raw(request: Request, limit: int) -> bytes:
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > limit:
            raise _too_large(limit)
    return bytes(body)


def _too_large(limit: int) -> ApiError:
    return ApiError(413, "content_too_large", f"The body is larger than {limit} bytes.")


async def _read(request: Request) -> dict[str, Any]:
    return await read_json_object(request, max_bytes=64 * 1024)


async def _find(session: AsyncSession, webhook_id: UUID, *, lock: bool = False) -> Webhook:
    if webhook := await session.get(Webhook, webhook_id, with_for_update=lock or None):
        return webhook
    raise ApiError(404, "webhook_not_found", "This webhook doesn't exist.")


def _describe(request: Request, webhook: Webhook) -> dict[str, Any]:
    names = set(WebhookResponse.model_fields) - {"path"}
    prefix = request.app.url_path_for("receive", webhook_id=str(webhook.id))
    return {name: getattr(webhook, name) for name in names} | {"path": str(prefix)}
