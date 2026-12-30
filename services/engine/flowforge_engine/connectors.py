"""The HTTP nodes: what is sent, and what an answer means. docs/architecture/connectors.md"""

import base64
import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from email.utils import parsedate_to_datetime
from threading import Event
from time import time
from typing import Any
from urllib.parse import urlencode, urlsplit

from flowforge_core.connectors import HttpFetchSettings, HttpSendSettings
from flowforge_core.failures import FailureCode, NodeError
from flowforge_core.paths import find
from flowforge_core.retries import MAX_TIME_SECONDS
from flowforge_core.serialization import InvalidJsonError, parse_json
from flowforge_engine import network

SHOWN_HEADERS = ("content-type", "date", "etag", "last-modified", "retry-after", "x-request-id")
# The service refused the request without doing what it asked. A workflow or its data is wrong.
REFUSALS = frozenset({400, 404, 405, 406, 410, 411, 413, 414, 415, 422, 431})


@dataclass(frozen=True)
class Secret:
    """A credential, decrypted for one step. It is never shown, also not in a traceback."""

    kind: str
    hosts: tuple[str, ...]
    header: str | None
    values: Mapping[str, str] = field(repr=False)


@dataclass(frozen=True)
class Context:
    """What a connector gets from its worker, besides the settings and inputs of the node."""

    allowed_private: frozenset[str] = frozenset()
    max_seconds: float = 25.0  # Shorter than the time limit of the step.
    max_bytes: int = 1024 * 1024
    credential: Secret | None = None
    stop: Event = field(default_factory=Event)  # Set when nobody wants the result any more.


HttpSettings = HttpFetchSettings | HttpSendSettings


def http_request(
    settings: HttpSettings, context: Context, value: Any, operation: str
) -> dict[str, Any]:
    url = settings.url
    if settings.query:
        url += ("&" if urlsplit(url).query else "?") + urlencode(settings.query)
    headers = {"Accept": "*/*", "User-Agent": "FlowForge", **settings.headers}
    body = None
    if isinstance(settings, HttpSendSettings):
        headers["Idempotency-Key"] = operation
        if settings.body_path is not None:
            body = json.dumps(_at(value, settings.body_path)).encode()
        elif settings.body_fields is not None:
            fields = {name: _at(value, path) for name, path in settings.body_fields.items()}
            body = json.dumps(fields).encode()
        if body is not None:
            headers["Content-Type"] = "application/json"
    secrets: list[str] = []
    if settings.credential:
        secrets = _authorize(headers, context, url)
    reply = network.request(
        settings.method,
        url,
        headers,
        body,
        seconds=min(settings.timeout_seconds, context.max_seconds),
        max_bytes=context.max_bytes,
        allowed_private=context.allowed_private,
        stop=context.stop,
    )
    _check_status(settings, reply)
    shown = {name: reply.headers[name] for name in SHOWN_HEADERS if name in reply.headers}
    result = {"status": reply.status, "headers": shown, "body": _content(settings.method, reply)}
    safe: dict[str, Any] = _without(result, secrets) if secrets else result
    return safe


def _at(value: Any, path: str) -> Any:
    found, result = find(value, path)
    if not found:
        raise NodeError(FailureCode.MISSING_INPUT, f"The input has nothing at {path!r}.")
    return result


def _authorize(headers: dict[str, str], context: Context, url: str) -> list[str]:
    """Add the credential, only for its hosts. Return what must never appear in the output."""
    credential, parts = context.credential, urlsplit(url)
    if credential is None or parts.hostname not in credential.hosts:
        message = "The credential may not be sent to this host."
        raise NodeError(FailureCode.INVALID_CONFIGURATION, message)
    if parts.scheme != "https" and parts.hostname not in context.allowed_private:
        message = "A credential is only sent over https."
        raise NodeError(FailureCode.INVALID_CONFIGURATION, message)
    secret = credential.values["secret"]
    if credential.kind == "bearer":
        headers["Authorization"] = f"Bearer {secret}"
        return [secret]
    if credential.kind == "basic":
        pair = f"{credential.values['username']}:{secret}"
        encoded = base64.b64encode(pair.encode()).decode()
        headers["Authorization"] = f"Basic {encoded}"
        return [secret, encoded]
    assert credential.header  # noqa: S101 - the table has a check for it
    headers[credential.header] = secret
    return [secret]


def _check_status(settings: HttpSettings, reply: network.Reply) -> None:
    status = reply.status
    expected = settings.expected_status
    if status in expected if expected else 200 <= status < 300:  # noqa: PLR2004
        return
    message = f"The service answered with status {status}."
    wait = _retry_after(reply.headers)
    if status in (401, 403):
        raise NodeError(FailureCode.AUTHENTICATION_FAILED, message)
    if status == 429:  # noqa: PLR2004 - refused without executing it
        raise NodeError(FailureCode.RATE_LIMITED, message, not_before=wait)
    if status == 408:  # noqa: PLR2004
        raise NodeError(FailureCode.TIMEOUT, message)
    if status >= 500:  # noqa: PLR2004 - also 503: it may have done something before
        raise NodeError(FailureCode.SERVICE_FAILED, message, not_before=wait)
    if status in REFUSALS:
        raise NodeError(FailureCode.INVALID_CONFIGURATION, message)
    if 300 <= status < 400 and settings.method in ("GET", "HEAD"):  # noqa: PLR2004
        message = f"The service answered with a redirect ({status}), which isn't followed."
        raise NodeError(FailureCode.INVALID_CONFIGURATION, message)
    # Such as 303 or 409 after a POST: it may well have been done. So nothing is promised.
    raise NodeError(FailureCode.NODE_FAILED, message)


def _retry_after(headers: Mapping[str, str]) -> float:
    """Seconds from `Retry-After`, which has a number or a date. 0 if it says nothing usable."""
    text = headers.get("retry-after", "").strip()
    try:
        if text.isdecimal():
            seconds = float(text)
        else:
            seconds = parsedate_to_datetime(text).timestamp() - time()
    except (ValueError, OverflowError):
        return 0
    return min(max(seconds, 0), MAX_TIME_SECONDS)


def _content(method: str, reply: network.Reply) -> Any:
    if method == "HEAD":
        return None
    kind = reply.headers.get("content-type", "").partition(";")[0].strip().lower()
    if reply.body and (kind == "application/json" or kind.endswith("+json")):
        try:
            return parse_json(reply.body)
        except InvalidJsonError:
            pass  # It says JSON and isn't, so it is kept as text.
    return reply.body.decode(errors="replace")


def _without(value: Any, secrets: list[str]) -> Any:
    """Blank out a secret that the service sends back, so that it never reaches the database."""
    if isinstance(value, str):
        for secret in secrets:
            value = value.replace(secret, "***")
        return value
    if isinstance(value, dict):
        return {_without(key, secrets): _without(item, secrets) for key, item in value.items()}
    if isinstance(value, list):
        return [_without(item, secrets) for item in value]
    return value
