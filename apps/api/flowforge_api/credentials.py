"""Credentials for services outside. docs/api/credentials.md has examples.

A secret goes in and never comes out: no answer, log or error of the API has it.
"""

from datetime import datetime
from typing import Annotated, Any, Self
from uuid import UUID, uuid4

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field, model_validator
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
from flowforge_core.connectors import CONNECTION_HEADERS, HEADER_NAME
from flowforge_shared.tables import Credential, CredentialKind
from flowforge_shared.vault import Vault, vault_of

MAX_CREDENTIAL_BYTES = 64 * 1024

router = APIRouter(prefix="/credentials", tags=["credentials"])

SecretText = Annotated[str, Field(min_length=1, max_length=4000, pattern=r"^[\x20-\x7e]+$")]
# A host as it stands in a URL, in lower case: without scheme, port or brackets.
Host = Annotated[str, Field(pattern=r"^[a-z0-9._:-]{1,253}$")]
Hosts = Annotated[list[Host], Field(min_length=1, max_length=50)]
Username = Annotated[str, Field(min_length=1, max_length=200, pattern=r"^[\x20-\x39\x3b-\x7e]+$")]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True, hide_input_in_errors=True)


class CredentialRequest(_Body):
    name: str = Field(min_length=1, max_length=200)
    kind: str = Field(pattern="^(bearer|basic|api_key)$")
    secret: SecretText = Field(description="The token, password or key. Write only")
    username: Username | None = Field(default=None, description="Only for `basic`. Write only")
    header: str | None = Field(default=None, description="Only for `api_key`: where the key goes")
    allowed_hosts: Hosts = Field(description="The only hosts that the secret is ever sent to")

    @model_validator(mode="after")
    def fit_the_kind(self) -> Self:
        if (self.username is not None) != (self.kind == CredentialKind.BASIC):
            raise ValueError("'basic' needs a username, and no other kind has one")
        if (self.header is not None) != (self.kind == CredentialKind.API_KEY):
            raise ValueError("'api_key' needs a header, and no other kind has one")
        if self.header is not None and (
            not HEADER_NAME.fullmatch(self.header) or self.header.lower() in CONNECTION_HEADERS
        ):
            raise ValueError("This header can't carry a key")
        return self


class SecretRequest(_Body):
    secret: SecretText
    username: Username | None = None
    allowed_hosts: Hosts | None = Field(
        default=None, description="Only together with a secret, so no stored one can be redirected"
    )


class CredentialResponse(BaseModel):
    id: UUID
    name: str
    kind: CredentialKind
    header: str | None
    allowed_hosts: list[str]
    created_at: datetime
    updated_at: datetime
    disabled_at: datetime | None


class CredentialPage(BaseModel):
    items: list[CredentialResponse]
    next_cursor: str | None


def require_vault(request: Request) -> Vault:
    if vault := vault_of(request.app.state.settings):
        return vault
    message = "Credentials and webhooks are off, because CREDENTIALS_KEY isn't set."
    raise ApiError(503, "credentials_not_configured", message)


@router.post(
    "",
    status_code=201,
    summary="Store a secret",
    openapi_extra=json_body(CredentialRequest, required=["name", "kind", "secret"]),
)
async def create_credential(request: Request) -> CredentialResponse:
    vault = require_vault(request)
    wanted = parse_body(CredentialRequest, await _read(request))
    credential = Credential(
        id=uuid4(),
        name=wanted.name,
        kind=wanted.kind,
        header=wanted.header,
        secret=vault.seal(_values(wanted.secret, wanted.username)),
        allowed_hosts=wanted.allowed_hosts,
    )
    async with transaction(request) as session:
        session.add(credential)
        request.state.target = credential.id
        await session.flush()
        await session.refresh(credential)
    return _describe(credential)


@router.get("", summary="List credentials, newest first")
async def list_credentials(
    request: Request, limit: Limit = 50, cursor: Cursor = None
) -> CredentialPage:
    order = (Credential.created_at, Credential.id)
    query = select(Credential).order_by(*(column.desc() for column in order))
    if after := decode_cursor(cursor, tuple[Moment, UUID]):
        query = query.where(tuple_(*order) < after)
    async with transaction(request) as session:
        found = (await session.scalars(query.limit(limit + 1))).all()
    items = [_describe(one) for one in found[:limit]]
    more = len(found) > limit
    return CredentialPage(
        items=items,
        next_cursor=encode_cursor(items[-1].created_at, items[-1].id) if more else None,
    )


@router.get("/{credential_id}", summary="Read a credential, without its secret")
async def read_credential(request: Request, credential_id: UUID) -> CredentialResponse:
    async with transaction(request) as session:
        return _describe(await _find(session, credential_id))


@router.put(
    "/{credential_id}/secret",
    summary="Replace the secret",
    openapi_extra=json_body(SecretRequest, required=["secret"]),
)
async def replace_secret(request: Request, credential_id: UUID) -> CredentialResponse:
    vault = require_vault(request)
    wanted = parse_body(SecretRequest, await _read(request))
    async with transaction(request) as session:
        credential = await _find(session, credential_id, lock=True)
        if credential.disabled_at:
            raise ApiError(409, "credential_disabled", "This credential is disabled.")
        if (wanted.username is not None) != (credential.kind == CredentialKind.BASIC):
            raise ApiError(422, "invalid_format", "Only 'basic' has a username, and needs it.")
        credential.secret = vault.seal(_values(wanted.secret, wanted.username))
        if wanted.allowed_hosts:
            credential.allowed_hosts = wanted.allowed_hosts
        credential.updated_at = func.now()
        await session.flush()
        await session.refresh(credential)
    return _describe(credential)


@router.delete("/{credential_id}", status_code=204, summary="Disable it and erase its secret")
async def disable_credential(request: Request, credential_id: UUID) -> None:
    """For good. Workflows that use it keep its ID, and their steps fail from now on."""
    async with transaction(request) as session:
        credential = await _find(session, credential_id, lock=True)
        if not credential.disabled_at:
            credential.secret = None
            credential.disabled_at = func.now()
            credential.updated_at = func.now()


def _values(secret: str, username: str | None) -> dict[str, str]:
    return {"secret": secret} | ({"username": username} if username else {})


async def _read(request: Request) -> dict[str, Any]:
    return await read_json_object(request, max_bytes=MAX_CREDENTIAL_BYTES)


async def _find(session: AsyncSession, credential_id: UUID, *, lock: bool = False) -> Credential:
    if credential := await session.get(Credential, credential_id, with_for_update=lock or None):
        return credential
    raise ApiError(404, "credential_not_found", "This credential doesn't exist.")


def _describe(credential: Credential) -> CredentialResponse:
    return CredentialResponse.model_validate(credential, from_attributes=True)
