"""Signing in and out: docs/api/auth.md"""

import asyncio
import hmac
import logging
from datetime import UTC, datetime, timedelta
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, StringConstraints
from sqlalchemy import func, select, update

from flowforge_api.auth import (
    ACCESS_MINUTES,
    Actor,
    hash_token,
    issue_token,
    new_refresh_token,
    not_signed_in,
    too_many,
)
from flowforge_api.config import ApiSettings
from flowforge_api.database import audited, transaction
from flowforge_api.errors import ApiError
from flowforge_api.requests import json_body, parse_body, read_json_object
from flowforge_shared.passwords import MAX_LENGTH, NOBODY, hash_password, is_password, why_weak
from flowforge_shared.tables import Role, User, UserSession

router = APIRouter(prefix="/auth", tags=["sign-in"])
logger = logging.getLogger(__name__)

COOKIE = "flowforge_refresh"
COOKIE_PATH = "/api/v1/auth"
MAX_BYTES = 4096
# Without any use, and at most.
IDLE, LONGEST = timedelta(days=7), timedelta(days=30)
# Two tabs that wake up together send the same token.
BOTH_ALLOWED = timedelta(seconds=30)
# Each check of a password needs 32 MiB for a moment.
_checking = asyncio.Semaphore(2)

Given = Annotated[str, StringConstraints(max_length=MAX_LENGTH)]


class SignInRequest(BaseModel):
    name: Annotated[str, StringConstraints(max_length=64)]
    password: Given


class PasswordRequest(BaseModel):
    current: Given
    new: Given


class Access(BaseModel):
    access_token: str
    expires_in: int
    name: str
    role: Role
    must_change_password: bool


class AuthState(BaseModel):
    enabled: bool
    needs_first_user: bool


class Me(BaseModel):
    id: UUID
    name: str
    role: Role
    must_change_password: bool


async def check_password(password: str, saved: str) -> bool:
    async with _checking:
        return await asyncio.to_thread(is_password, password, saved)


async def protect(password: str) -> str:
    async with _checking:
        return await asyncio.to_thread(hash_password, password)


@router.get("", summary="Is a sign-in needed?")
async def read_auth(request: Request) -> AuthState:
    settings: ApiSettings = request.app.state.settings
    if not settings.api_auth_enabled:
        return AuthState(enabled=False, needs_first_user=False)
    async with transaction(request) as session:
        any_user = await session.scalar(select(User.id).limit(1))
    return AuthState(enabled=True, needs_first_user=any_user is None)


@router.post(
    "/sign-in",
    summary="Sign in with name and password",
    openapi_extra=json_body(SignInRequest, required=["name", "password"]),
)
async def sign_in(request: Request, response: Response) -> Access:
    """The answer has a token for 15 minutes, and a cookie that only `/auth` receives."""
    _check_origin(request)
    given = parse_body(SignInRequest, await read_json_object(request, max_bytes=MAX_BYTES))
    name = given.name.strip().lower()
    address = request.client.host if request.client else "unknown"
    limits = request.app.state.sign_in_limits
    keys = {"name": f"{address} {name}", "address": address}
    if seconds := max(limits[kind].wait(key) for kind, key in keys.items()):
        raise too_many(seconds)
    async with transaction(request) as session:
        user = await session.scalar(select(User).where(User.name == name))
    # The same work and the same answer, whether the name exists or not.
    is_right = await check_password(given.password, user.password_hash if user else NOBODY)
    if user is None or not is_right or user.disabled_at:
        for kind, key in keys.items():
            limits[kind].add(key)
        # Not the name that was entered. People type their password there by mistake.
        about = {"user_id": user.id if user else None, "event": "sign_in_refused"}
        logger.warning("A sign-in was refused", extra=about)
        raise ApiError(401, "wrong_credentials", "Name or password is wrong.")
    limits["name"].forget(keys["name"])
    session_id = uuid4()
    token, token_hash = new_refresh_token(session_id)
    now = datetime.now(UTC)
    async with transaction(request) as session:
        session.add(
            UserSession(
                id=session_id, user_id=user.id, token_hash=token_hash, expires_at=now + IDLE
            )
        )
        await session.execute(update(User).where(User.id == user.id).values(signed_in_at=now))
        await audited(session, request, target=user.id, user_id=user.id)
    _set_cookie(request, response, token)
    return _access(request, user, session_id)


@router.post("/refresh", summary="Get a new token with the cookie")
async def refresh(request: Request, response: Response) -> Access:
    """The cookie is replaced each time. Whoever uses an old one ends the session, because it was
    copied."""
    _check_origin(request)
    token = request.cookies.get(COOKIE, "")
    try:
        session_id = UUID(token.partition(".")[0])
    except ValueError:
        raise not_signed_in() from None
    given, now = hash_token(token), datetime.now(UTC)
    replacement = None
    async with transaction(request) as session:
        saved = await session.get(UserSession, session_id, with_for_update=True)
        user = await session.get(User, saved.user_id) if saved else None
        if saved is None or user is None or user.disabled_at or saved.ended_at:
            raise not_signed_in()
        if saved.expires_at <= now:
            raise not_signed_in()
        if hmac.compare_digest(given, saved.token_hash):
            replacement, saved.token_hash = new_refresh_token(session_id)
            saved.previous_hash, saved.renewed_at = given, now
            saved.expires_at = min(now + IDLE, saved.created_at + LONGEST)
        elif given != saved.previous_hash or now > saved.renewed_at + BOTH_ALLOWED:
            saved.ended_at = now
            user = None
    if user is None:
        about = {"session_id": session_id, "event": "session_ended_for_safety"}
        logger.warning("An old refresh token was used, so its session has ended", extra=about)
        raise not_signed_in()
    if replacement:
        _set_cookie(request, response, replacement)
    return _access(request, user, session_id)


@router.post("/sign-out", status_code=204, summary="End this session")
async def sign_out(request: Request, response: Response) -> None:
    _check_origin(request)
    token = request.cookies.get(COOKIE, "")
    if token:
        async with transaction(request) as session:
            await session.execute(
                update(UserSession)
                .where(UserSession.token_hash == hash_token(token), UserSession.ended_at.is_(None))
                .values(ended_at=func.now())
            )
    response.delete_cookie(COOKIE, path=COOKIE_PATH)


@router.get("/me", summary="Who am I?")
async def read_me(request: Request) -> Me:
    actor = _actor(request)
    async with transaction(request) as session:
        user = await session.get_one(User, actor.id)
    return Me(
        id=user.id,
        name=user.name,
        role=Role(user.role),
        must_change_password=user.must_change_password,
    )


@router.put(
    "/password",
    status_code=204,
    summary="Choose a new password",
    openapi_extra=json_body(PasswordRequest, required=["current", "new"]),
)
async def change_password(request: Request) -> None:
    """All other sessions of this person end."""
    actor = _actor(request)
    request.state.saves_nothing = True  # Until the current password is known to be right.
    given = parse_body(PasswordRequest, await read_json_object(request, max_bytes=MAX_BYTES))
    limiter, key = request.app.state.sign_in_limits["name"], f"change {actor.id}"
    if seconds := limiter.wait(key):
        raise too_many(seconds)
    async with transaction(request) as session:
        saved = (await session.get_one(User, actor.id)).password_hash
    if not await check_password(given.current, saved):
        limiter.add(key)
        raise ApiError(403, "wrong_credentials", "The current password is wrong.")
    check_strength(given.new, actor.name)
    if given.new == given.current:
        raise ApiError(422, "weak_password", "Choose another password than the current one.")
    protected = await protect(given.new)
    async with transaction(request) as session:
        await session.execute(
            update(User)
            .where(User.id == actor.id)
            .values(password_hash=protected, must_change_password=False, updated_at=func.now())
        )
        await session.execute(
            update(UserSession)
            .where(
                UserSession.user_id == actor.id,
                UserSession.id != actor.session,
                UserSession.ended_at.is_(None),
            )
            .values(ended_at=func.now())
        )
        await audited(session, request, target=actor.id)


def check_strength(password: str, name: str) -> None:
    if problem := why_weak(password, name):
        raise ApiError(422, "weak_password", problem)


def _actor(request: Request) -> Actor:
    actor: Actor | None = request.state.actor
    if actor is None:
        raise ApiError(409, "sign_in_disabled", "This installation has no sign-in.")
    return actor


def _access(request: Request, user: User, session_id: UUID) -> Access:
    return Access(
        access_token=issue_token(request.app.state.settings, user.id, session_id),
        expires_in=ACCESS_MINUTES * 60,
        name=user.name,
        role=Role(user.role),
        must_change_password=user.must_change_password,
    )


def _check_origin(request: Request) -> None:
    """The cookie comes with a request from every page of the same site, also of another port."""
    settings: ApiSettings = request.app.state.settings
    origin = request.headers.get("origin")
    if origin and origin not in settings.cors_origins and origin != _own_origin(request):
        raise ApiError(403, "origin_not_allowed", "This page may not sign in here.")


def _own_origin(request: Request) -> str:
    return f"{request.url.scheme}://{request.url.netloc}"


def _set_cookie(request: Request, response: Response, token: str) -> None:
    settings: ApiSettings = request.app.state.settings
    response.set_cookie(
        COOKIE,
        token,
        max_age=int(IDLE.total_seconds()),
        path=COOKIE_PATH,
        httponly=True,
        samesite="strict",
        secure=settings.api_cookie_secure,
    )
