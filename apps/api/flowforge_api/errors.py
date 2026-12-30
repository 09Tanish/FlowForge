"""One error shape for every failed request."""

from collections.abc import Iterable
from http import HTTPStatus
from typing import Self

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from starlette.exceptions import HTTPException

from flowforge_core.issues import Issue, Severity
from flowforge_shared.logging import request_id_var


class IssueDetail(BaseModel):
    """One problem of a workflow. docs/architecture/graph-validation.md lists the codes."""

    code: str
    severity: Severity
    message: str
    path: str
    nodes: list[str]
    edges: list[str]
    hint: str | None

    @classmethod
    def of(cls, issue: Issue) -> Self:
        return cls(
            code=issue.code,
            severity=issue.severity,
            message=issue.message,
            path=issue.path,
            nodes=list(issue.nodes),
            edges=list(issue.edges),
            hint=issue.hint,
        )


class ErrorDetail(BaseModel):
    code: str
    message: str
    request_id: str | None
    fields: list[str] | None = None
    issues: list[IssueDetail] | None = None
    nodes: list[str] | None = Field(
        default=None, description="Only with `confirmation_required`: the steps to be confirmed"
    )


class ErrorResponse(BaseModel):
    error: ErrorDetail


class ApiError(HTTPException):
    """A failure that a client can react to by its code."""

    def __init__(
        self,
        status: int,
        code: str,
        message: str,
        *,
        issues: Iterable[Issue] = (),
        nodes: Iterable[str] = (),
    ) -> None:
        super().__init__(status, message)
        self.code = code
        self.nodes = list(nodes)
        self.issues = [IssueDetail.of(issue) for issue in issues]


def _name(status: int) -> str:
    try:
        return HTTPStatus(status).name.lower()
    except ValueError:  # Python doesn't know every number that is allowed.
        return "error"


def error_response(  # noqa: PLR0913 - everything after the message is optional
    status: int,
    message: str,
    *,
    code: str | None = None,
    fields: list[str] | None = None,
    issues: list[IssueDetail] | None = None,
    nodes: list[str] | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    detail = ErrorDetail(
        code=code or _name(status),
        message=message,
        request_id=request_id_var.get(),
        fields=fields,
        issues=issues,
        nodes=nodes,
    )
    body = ErrorResponse(error=detail).model_dump(exclude_none=True)
    return JSONResponse(body, status_code=status, headers=headers)


async def _handle_http_error(_: Request, error: Exception) -> JSONResponse:
    assert isinstance(error, HTTPException)  # noqa: S101 - narrows the handler's type
    if isinstance(error, ApiError):
        return error_response(
            error.status_code,
            str(error.detail),
            code=error.code,
            issues=error.issues or None,
            nodes=error.nodes or None,
            headers=dict(error.headers or {}) or None,
        )
    return error_response(
        error.status_code, str(error.detail), headers=dict(error.headers or {}) or None
    )


async def _handle_validation_error(_: Request, error: Exception) -> JSONResponse:
    assert isinstance(error, RequestValidationError)  # noqa: S101 - narrows the handler's type
    # Name the fields but never echo the submitted values.
    fields = [f"{'.'.join(map(str, item['loc']))}: {item['msg']}" for item in error.errors()]
    return error_response(422, "The request is not valid.", fields=fields)


def register_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(HTTPException, _handle_http_error)
    app.add_exception_handler(RequestValidationError, _handle_validation_error)
