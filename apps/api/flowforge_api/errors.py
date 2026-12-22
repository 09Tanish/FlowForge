"""One error shape for every failed request."""

from http import HTTPStatus

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.exceptions import HTTPException

from flowforge_shared.logging import request_id_var


class ErrorDetail(BaseModel):
    code: str
    message: str
    request_id: str | None
    fields: list[str] | None = None


class ErrorResponse(BaseModel):
    error: ErrorDetail


def error_response(
    status: int,
    message: str,
    *,
    fields: list[str] | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    detail = ErrorDetail(
        code=HTTPStatus(status).name.lower(),
        message=message,
        request_id=request_id_var.get(),
        fields=fields,
    )
    body = ErrorResponse(error=detail).model_dump(exclude_none=True)
    return JSONResponse(body, status_code=status, headers=headers)


async def _handle_http_error(_: Request, error: Exception) -> JSONResponse:
    assert isinstance(error, HTTPException)  # noqa: S101 - narrows the handler's type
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
