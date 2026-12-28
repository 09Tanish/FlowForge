"""Who sends a request, and whether they may. docs/architecture/security.md has the rules."""

import hashlib
import logging
import secrets
from collections import OrderedDict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from time import monotonic
from uuid import UUID

import jwt
from fastapi import Request
from sqlalchemy import func, select

from flowforge_api.config import ApiSettings
from flowforge_api.database import transaction
from flowforge_api.errors import ApiError
from flowforge_shared.tables import Role, User, UserSession

ACCESS_MINUTES = 15
ALGORITHM = "HS256"
_ORDER = tuple(Role)

logger = logging.getLogger(__name__)

# Whoever adds a request adds it here too, if it isn't reading for everybody who is signed in.
# Anything unknown is for administrators only.
PUBLIC = frozenset(
    {"GET /health", "GET /ready", "GET /auth", "POST /auth/sign-in", "POST /auth/refresh"}
    | {"POST /auth/sign-out", "POST /hooks/{webhook_id}"}
)
# Also allowed while a new password is still missing.
OWN = frozenset({"GET /auth/me", "PUT /auth/password"})
RULES: dict[Role, frozenset[str]] = {
    # They look like changes, but save nothing.
    Role.VIEWER: OWN | {"POST /workflows/{workflow_id}/validate", "POST /schedules/preview"},
    Role.OPERATOR: frozenset(
        {
            "POST /workflows/{workflow_id}/runs",
            "POST /runs/{run_id}/cancel",
            "POST /runs/{run_id}/recovery",
            "PUT /failures/{run_id}/review",
        }
    ),
    Role.EDITOR: frozenset(
        {
            "POST /workflows",
            "PATCH /workflows/{workflow_id}",
            "POST /workflows/{workflow_id}/publish",
            "POST /workflows/{workflow_id}/archive",
            "POST /workflows/{workflow_id}/schedules",
            "PATCH /schedules/{schedule_id}",
            "DELETE /schedules/{schedule_id}",
            "POST /schedules/{schedule_id}/pause",
            "POST /schedules/{schedule_id}/resume",
            "POST /workflows/{workflow_id}/webhooks",
            "PATCH /webhooks/{webhook_id}",
            "POST /webhooks/{webhook_id}/rotate",
        }
    ),
}
# Reading that isn't for everybody.
ADMIN_READS = frozenset({"GET /users", "GET /audit"})
SAVES_NOTHING = RULES[Role.VIEWER] - OWN


@dataclass(frozen=True)
class Actor:
    id: UUID
    name: str
    role: Role
    session: UUID


def operation(request: Request) -> str:
    """`POST /runs/{run_id}/cancel`, as the rules write it."""
    path = request.scope["route"].path_format.removeprefix("/api/v1")
    return f"{request.method} {path}"


def required_role(name: str) -> Role | None:
    """None means that nobody has to sign in."""
    if name in PUBLIC:
        return None
    for role, allowed in RULES.items():
        if name in allowed:
            return role
    if name.startswith("GET ") and name not in ADMIN_READS:
        return Role.VIEWER
    return Role.ADMIN


async def authorize(request: Request) -> None:
    """Runs before every request of the API, and before its body is read."""
    settings: ApiSettings = request.app.state.settings
    request.state.actor = None  # Set at the end. Until then, nothing is noted in the audit log.
    name = operation(request)
    role = required_role(name)
    if role is None or not settings.api_auth_enabled:
        return
    user_id, session_id = _read_token(settings, request.headers.get("authorization", ""))
    # The token alone would let somebody go on for 15 minutes after they were disabled.
    query = (
        select(User.name, User.role, User.must_change_password)
        .join(UserSession, UserSession.user_id == User.id)
        .where(
            User.id == user_id,
            User.disabled_at.is_(None),
            UserSession.id == session_id,
            UserSession.ended_at.is_(None),
            UserSession.expires_at > func.now(),
        )
    )
    async with transaction(request) as session:
        user = (await session.execute(query)).one_or_none()
    if user is None:
        raise not_signed_in()
    limit_requests(request, str(user_id))
    if user.must_change_password and name not in OWN:
        raise ApiError(403, "password_change_required", "Choose a new password first.")
    if _ORDER.index(Role(user.role)) < _ORDER.index(role):
        raise ApiError(403, "forbidden", f"This needs the role {role}.")
    request.state.saves_nothing = name in SAVES_NOTHING
    request.state.actor = Actor(user_id, user.name, Role(user.role), session_id)


def not_signed_in() -> ApiError:
    return ApiError(401, "not_signed_in", "Sign in first.")


def issue_token(settings: ApiSettings, user_id: UUID, session_id: UUID) -> str:
    now = datetime.now(UTC)
    claims = {
        "sub": str(user_id),
        "sid": str(session_id),
        "iat": now,
        "exp": now + timedelta(minutes=ACCESS_MINUTES),
        "iss": "flowforge",
    }
    return jwt.encode(claims, settings.signing_key, algorithm=ALGORITHM)


def _read_token(settings: ApiSettings, header: str) -> tuple[UUID, UUID]:
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer":
        raise not_signed_in()
    try:
        claims = jwt.decode(
            token,
            settings.signing_key,
            algorithms=[ALGORITHM],
            issuer="flowforge",
            options={"require": ["exp", "iat", "sub", "sid", "iss"]},
        )
        return UUID(claims["sub"]), UUID(claims["sid"])
    except (jwt.InvalidTokenError, ValueError):
        raise not_signed_in() from None


def new_refresh_token(session_id: UUID) -> tuple[str, str]:
    """For the browser, and for the database."""
    token = f"{session_id}.{secrets.token_urlsafe(32)}"
    return token, hash_token(token)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class Limiter:
    """How often something may happen in a time. Each API process counts for itself."""

    MOST = 10_000  # Somebody who invents names can't fill the memory.

    def __init__(self, times: int, seconds: float) -> None:
        self.times, self.seconds = times, seconds
        self._seen: OrderedDict[str, tuple[float, int]] = OrderedDict()

    def wait(self, key: str) -> float:
        """Seconds until it is allowed again, 0 if it is allowed now."""
        begun, count = self._seen.get(key, (0.0, 0))
        left = begun + self.seconds - monotonic()
        return left if count >= self.times and left > 0 else 0

    def add(self, key: str) -> None:
        begun, count = self._seen.pop(key, (monotonic(), 0))
        if begun + self.seconds <= monotonic():
            begun, count = monotonic(), 0
        self._seen[key] = (begun, count + 1)
        if len(self._seen) > self.MOST:
            self._seen.popitem(last=False)

    def forget(self, key: str) -> None:
        self._seen.pop(key, None)


def limit_requests(request: Request, key: str) -> None:
    limiter: Limiter | None = request.app.state.request_limiter
    if limiter is None:
        return
    if seconds := limiter.wait(key):
        raise too_many(seconds)
    limiter.add(key)


def too_many(seconds: float) -> ApiError:
    error = ApiError(429, "too_many_requests", "Too many requests. Try again later.")
    error.headers = {"Retry-After": str(int(seconds) + 1)}
    return error
