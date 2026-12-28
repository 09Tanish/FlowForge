"""Reading request bodies and page cursors."""

import asyncio
import base64
import json
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import Query, Request
from fastapi.exceptions import RequestValidationError
from pydantic import AfterValidator, AwareDatetime, BaseModel, Field, TypeAdapter, ValidationError

from flowforge_api.errors import ApiError
from flowforge_core.definition import WorkflowDefinition
from flowforge_core.json_values import parse_strictly
from flowforge_core.serialization import InvalidJsonError, parse_json

Limit = Annotated[int, Query(ge=1, le=100, description="The most items to return")]
Cursor = Annotated[
    str | None, Query(max_length=300, description="`next_cursor` of the page before this one")
]


def _to_utc(value: datetime) -> datetime:
    try:
        return value.astimezone(UTC)
    except OverflowError:
        raise ValueError("outside the years 1 to 9999") from None


# Parts of a cursor. A client can invent one, so they allow only what PostgreSQL can compare.
Moment = Annotated[AwareDatetime, AfterValidator(_to_utc)]
Number = Annotated[int, Field(ge=1, le=2**31 - 1)]


LARGE_BYTES = 1024 * 1024  # A body beyond it counts as a large request until it was answered.
MAX_LARGE_REQUESTS = 4


def _count_large(request: Request) -> None:
    """Several large workflows at once would need a lot of memory. The middleware counts back."""
    state = request.app.state
    if state.large_requests >= MAX_LARGE_REQUESTS:
        error = ApiError(503, "too_many_large_requests", "Too many large requests. Try it again.")
        error.headers = {"Retry-After": "2"}
        raise error
    state.large_requests += 1
    request.state.is_large = True


async def read_json_object(request: Request, *, max_bytes: int) -> dict[str, Any]:
    """Read a body as strictly as the core reads workflows, and never more than the limit.

    FastAPI's own reading has no limit, and accepts repeated keys and NaN.
    """
    # Another website can't send this type without the browser asking the API first.
    if request.headers.get("content-type", "").partition(";")[0].strip() != "application/json":
        raise ApiError(415, "unsupported_media_type", "Send the body as application/json.")
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > max_bytes:
            message = f"The body is larger than {max_bytes // 1024} KiB."
            raise ApiError(413, "content_too_large", message)
        if len(body) > LARGE_BYTES and not getattr(request.state, "is_large", False):
            _count_large(request)
    try:
        # In a thread, because a large workflow takes long enough to delay other requests.
        document = await asyncio.to_thread(parse_json, bytes(body))
    except InvalidJsonError as error:
        raise ApiError(400, "invalid_json", f"This isn't valid JSON: {error}.") from None
    if not isinstance(document, dict):
        raise ApiError(422, "invalid_format", "The body has to be a JSON object.")
    return document


def parse_body[Model: BaseModel](model: type[Model], document: dict[str, Any]) -> Model:
    """Check a body against its model. The answer names the fields, and never their values."""
    try:
        return parse_strictly(model, document)
    except ValidationError as error:
        problems = [
            {**problem, "loc": ("body", *problem["loc"])}
            for problem in error.errors(include_url=False, include_context=False)
        ]
        raise RequestValidationError(problems) from None


def json_body(model: type[BaseModel], *, required: list[str], without: tuple[str, ...] = ()) -> Any:
    """Describe a body that a handler reads itself, for the OpenAPI document."""
    schema = model.model_json_schema(ref_template="#/components/schemas/{model}")
    schema.pop("$defs", None)
    schema["properties"] = {k: v for k, v in schema["properties"].items() if k not in without}
    schema.pop("required", None)
    if required:
        schema["required"] = required
    content = {"application/json": {"schema": schema}}
    return {"requestBody": {"required": True, "content": content}}


def workflow_body(*, required: list[str]) -> Any:
    return json_body(WorkflowDefinition, required=required, without=("id", "version"))


def encode_cursor(*position: object) -> str:
    text = json.dumps([str(part) for part in position], separators=(",", ":"))
    return base64.urlsafe_b64encode(text.encode()).decode().rstrip("=")


def decode_cursor[T](cursor: str | None, kind: type[T]) -> T | None:
    """Return the position that a page starts after. The kind says what it consists of."""
    if cursor is None:
        return None
    try:
        text = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))
        return TypeAdapter(kind).validate_json(text)
    except (ValueError, ValidationError):
        problem = {"loc": ("query", "cursor"), "msg": "This isn't a cursor of this list"}
        raise RequestValidationError([problem]) from None
