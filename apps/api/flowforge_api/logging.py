"""Structured JSON logging."""

import json
import logging
import os
import sys
import traceback
from contextvars import ContextVar
from datetime import UTC, datetime
from types import TracebackType

request_id_var: ContextVar[str | None] = ContextVar("request_id", default=None)

_PACKAGE = os.path.dirname(__file__)

_STANDARD_ATTRIBUTES = frozenset(vars(logging.makeLogRecord({}))) | {
    "message",
    "asctime",
    "color_message",  # uvicorn's copy of the message with terminal colours
}


def _is_ours(filename: str) -> bool:
    if filename.startswith(_PACKAGE):  # Installed into site-packages in the container.
        return True
    # Compiled libraries report relative paths, and generated code reports "<string>".
    return os.path.isabs(filename) and not filename.startswith((sys.prefix, sys.base_prefix))


def _describe(error: traceback.TracebackException) -> dict[str, object]:
    """Say what failed and where in our code, without messages: they can carry credentials."""
    ours = [frame for frame in error.stack if _is_ours(frame.filename)] or error.stack[-1:]
    described: dict[str, object] = {
        "type": error.exc_type_str.rpartition(".")[2],
        "frames": [f"{frame.filename}:{frame.lineno} {frame.name}" for frame in ours],
    }
    if cause := error.__cause__ or (None if error.__suppress_context__ else error.__context__):
        described["cause"] = _describe(cause)
    if error.exceptions:
        described["errors"] = [_describe(member) for member in error.exceptions]
    return described


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry: dict[str, object] = {
            "timestamp": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        if request_id := request_id_var.get():
            entry["request_id"] = request_id
        entry |= {k: v for k, v in vars(record).items() if k not in _STANDARD_ATTRIBUTES}
        if record.exc_info and record.exc_info[1]:
            error = traceback.TracebackException.from_exception(
                record.exc_info[1], lookup_lines=False
            )
            entry["error"] = _describe(error)
        return json.dumps(entry, default=str)


def _log_uncaught(
    kind: type[BaseException], error: BaseException, trace: TracebackType | None
) -> None:
    logging.getLogger(__name__).critical("Uncaught error", exc_info=(kind, error, trace))


def configure_logging(level: str = "INFO") -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    logging.basicConfig(level=level, handlers=[handler], force=True)
    # The uvicorn CLI installs its own handlers; send its records through ours instead.
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        logging.getLogger(name).handlers.clear()
        logging.getLogger(name).propagate = True
    # A failing process, such as a migration, would otherwise print a plain stack trace.
    sys.excepthook = _log_uncaught
