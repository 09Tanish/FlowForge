"""Users, and the log of what they changed: docs/api/users.md. For administrators."""

from datetime import datetime
from typing import Annotated, Any
from uuid import UUID, uuid4

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, StringConstraints
from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from flowforge_api.database import transaction
from flowforge_api.errors import ApiError
from flowforge_api.requests import (
    Cursor,
    Limit,
    Number,
    decode_cursor,
    encode_cursor,
    json_body,
    parse_body,
    read_json_object,
)
from flowforge_api.sessions import MAX_BYTES, Given, check_strength, protect
from flowforge_shared.tables import AuditEntry, Role, User, UserSession

router = APIRouter(tags=["users"])

UserName = Annotated[
    str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9._@+-]{1,63}$", strip_whitespace=True)
]


class UserRequest(BaseModel):
    name: UserName
    password: Given
    role: Role


class UserChange(BaseModel):
    role: Role | None = None
    disabled: bool | None = None
    password: Given | None = None


class UserResponse(BaseModel):
    id: UUID
    name: str
    role: Role
    must_change_password: bool
    disabled_at: datetime | None
    signed_in_at: datetime | None
    created_at: datetime


class UserPage(BaseModel):
    items: list[UserResponse]
    next_cursor: str | None


class AuditResponse(BaseModel):
    id: int
    at: datetime
    user_id: UUID | None
    user_name: str | None
    action: str
    target_id: str | None
    about: dict[str, Any] | None
    request_id: str | None


class AuditPage(BaseModel):
    items: list[AuditResponse]
    next_cursor: str | None


def _describe(user: User) -> UserResponse:
    return UserResponse.model_validate(user, from_attributes=True)


@router.get("/users", summary="List users by name")
async def list_users(request: Request, limit: Limit = 50, cursor: Cursor = None) -> UserPage:
    query = select(User).order_by(User.name)
    if after := decode_cursor(cursor, tuple[str]):
        query = query.where(User.name > after[0])
    async with transaction(request) as session:
        users = (await session.scalars(query.limit(limit + 1))).all()
    items = [_describe(user) for user in users[:limit]]
    return UserPage(
        items=items,
        next_cursor=encode_cursor(items[-1].name) if len(users) > limit else None,
    )


async def add_user(session: AsyncSession, name: str, protected: str, role: Role) -> User:
    """Also used by the command that creates the first one."""
    values = {"name": name, "password_hash": protected, "role": role, "must_change_password": True}
    user: User | None = await session.scalar(
        insert(User).values(id=uuid4(), **values).on_conflict_do_nothing().returning(User)
    )
    if user is None:
        raise ApiError(409, "name_taken", "A user has this name already.")
    return user


@router.post(
    "/users",
    status_code=201,
    summary="Create a user",
    openapi_extra=json_body(UserRequest, required=["name", "password", "role"]),
)
async def create_user(request: Request, response: Response) -> UserResponse:
    """The new user has to replace the password at the first sign-in."""
    wanted = parse_body(UserRequest, await read_json_object(request, max_bytes=MAX_BYTES))
    check_strength(wanted.password, wanted.name)
    protected = await protect(wanted.password)
    async with transaction(request) as session:
        user = await add_user(session, wanted.name, protected, wanted.role)
        request.state.target = user.id
    response.headers["Location"] = f"{request.url.path}/{user.id}"
    return _describe(user)


@router.patch(
    "/users/{user_id}",
    summary="Change the role, disable, enable, or set a new password",
    openapi_extra=json_body(UserChange, required=[]),
)
async def change_user(request: Request, user_id: UUID) -> UserResponse:
    """Whoever is disabled, or gets a new password, is signed out everywhere at once."""
    wanted = parse_body(UserChange, await read_json_object(request, max_bytes=MAX_BYTES))
    async with transaction(request) as session:
        # All administrators, so that two of them can't remove each other at the same time.
        admins = select(User.id).where(User.role == Role.ADMIN, User.disabled_at.is_(None))
        others = set(await session.scalars(admins.order_by(User.id).with_for_update())) - {user_id}
        user = await session.get(User, user_id, with_for_update=True)
        if user is None:
            raise ApiError(404, "user_not_found", "There is no user with this ID.")
        if wanted.password is not None:
            check_strength(wanted.password, user.name)
            user.password_hash = await protect(wanted.password)
            user.must_change_password = True
        if wanted.role:
            user.role = wanted.role
        if wanted.disabled is not None and wanted.disabled != bool(user.disabled_at):
            user.disabled_at = func.now() if wanted.disabled else None
        user.updated_at = func.now()
        await session.flush()
        await session.refresh(user)
        if not others and (user.role != Role.ADMIN or user.disabled_at):
            message = "This is the last administrator. Nobody could manage users any more."
            raise ApiError(409, "last_administrator", message)
        if user.disabled_at or wanted.password is not None:
            await session.execute(
                update(UserSession)
                .where(UserSession.user_id == user_id, UserSession.ended_at.is_(None))
                .values(ended_at=func.now())
            )
        request.state.about = wanted.model_dump(
            mode="json", exclude_none=True, exclude={"password"}
        ) | ({"password": "replaced"} if wanted.password is not None else {})
    return _describe(user)


@router.get("/audit", summary="List who changed what, newest first")
async def list_audit(
    request: Request,
    *,
    limit: Limit = 50,
    cursor: Cursor = None,
    user_id: UUID | None = None,
    target_id: str | None = None,
) -> AuditPage:
    query = (
        select(AuditEntry, User.name)
        .outerjoin(User, User.id == AuditEntry.user_id)
        .order_by(AuditEntry.id.desc())
    )
    if user_id:
        query = query.where(AuditEntry.user_id == user_id)
    if target_id:
        query = query.where(AuditEntry.target_id == target_id)
    if before := decode_cursor(cursor, tuple[Number]):
        query = query.where(AuditEntry.id < before[0])
    async with transaction(request) as session:
        rows = (await session.execute(query.limit(limit + 1))).all()
    items = [
        AuditResponse(
            id=entry.id,
            at=entry.at,
            user_id=entry.user_id,
            user_name=name,
            action=entry.action,
            target_id=entry.target_id,
            about=entry.about,
            request_id=entry.request_id,
        )
        for entry, name in rows[:limit]
    ]
    return AuditPage(
        items=items,
        next_cursor=encode_cursor(items[-1].id) if len(rows) > limit else None,
    )
