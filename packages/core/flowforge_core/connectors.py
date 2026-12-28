"""Settings and contracts of the HTTP and data nodes. Only rules: the engine does the requests.

docs/architecture/connectors.md says what is safe to send where, and what a failure means.
"""

import re
from typing import Annotated, Literal, Self
from urllib.parse import urlsplit

from pydantic import Field, JsonValue, field_validator, model_validator

from flowforge_core.contracts import DataType, InputPort, NodeSettings, NodeType, OutputPort
from flowforge_core.failures import FailureCode
from flowforge_core.paths import Path

# A header name as HTTP defines a token.
HEADER_NAME = re.compile(r"[A-Za-z0-9!#$%&'*+.^_`|~-]{1,100}")
# Set by FlowForge or by the connection itself. Nobody may set them, not even a credential.
CONNECTION_HEADERS = frozenset(
    {
        "accept-encoding",
        "connection",
        "content-length",
        "expect",
        "host",
        "idempotency-key",
        "keep-alive",
        "te",
        "trailer",
        "transfer-encoding",
        "upgrade",
    }
)
# Carry a secret, which belongs in a credential and not in a workflow that everybody can read.
SECRET_HEADERS = frozenset({"authorization", "cookie", "x-api-key", "api-key", "x-auth-token"})

Name = Annotated[str, Field(min_length=1, max_length=200)]
Text = Annotated[str, Field(max_length=2000)]
Status = Annotated[int, Field(ge=100, le=599)]
CredentialId = Annotated[
    str, Field(pattern=r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
]


def check_url(url: str) -> str:
    """Refuse what can be seen without a network. The engine also checks where the name leads."""
    if not url.isascii() or any(character <= " " or character == "\x7f" for character in url):
        raise ValueError("The URL may only have visible ASCII characters")
    parts = urlsplit(url)  # Raises ValueError for brackets that don't match.
    if parts.scheme not in ("http", "https"):
        raise ValueError("The URL has to start with http:// or https://")
    if "@" in parts.netloc:
        raise ValueError("The URL may not contain a user or password. Use a credential")
    if not parts.hostname or "%" in parts.netloc or "\\" in url or parts.fragment:
        raise ValueError("The URL needs a host, and may not have '%' in it, '\\' or '#'")
    if parts.port == 0:  # Reading the port raises ValueError if it isn't a number.
        raise ValueError("The URL has a port that doesn't exist")
    return url


class HttpSettings(NodeSettings):
    url: Text
    query: Annotated[dict[Name, Text], Field(default_factory=dict, max_length=50)]
    headers: Annotated[dict[Name, Text], Field(default_factory=dict, max_length=50)]
    timeout_seconds: Annotated[int, Field(ge=1, le=300)] = 10
    # Which answers count as success. Empty: every 2xx.
    expected_status: Annotated[list[Status], Field(default_factory=list, max_length=20)]
    credential: CredentialId | None = None

    @field_validator("url")
    @classmethod
    def check_the_url(cls, url: str) -> str:
        return check_url(url)

    @field_validator("headers")
    @classmethod
    def check_headers(cls, headers: dict[str, str]) -> dict[str, str]:
        for name, value in headers.items():
            lower = name.lower()
            if not HEADER_NAME.fullmatch(name):
                raise ValueError("A header name has characters that HTTP doesn't allow")
            if lower in SECRET_HEADERS or lower.startswith("proxy-"):
                raise ValueError(f"The header {lower!r} carries a secret. Use a credential")
            if lower in CONNECTION_HEADERS:
                raise ValueError(f"The header {lower!r} is set by FlowForge")
            if not value.isascii() or not value.isprintable():
                raise ValueError("A header value may only have printable ASCII characters")
        return headers


class HttpFetchSettings(HttpSettings):
    method: Literal["GET", "HEAD"] = "GET"


class HttpSendSettings(HttpSettings):
    method: Literal["POST", "PUT", "PATCH", "DELETE"] = "POST"
    # The body: the value at one path of the input, or an object of several. Neither: no body.
    body_path: Path | None = None
    body_fields: Annotated[dict[Name, Path], Field(min_length=1, max_length=200)] | None = None

    @model_validator(mode="after")
    def one_body(self) -> Self:
        if self.body_path is not None and self.body_fields is not None:
            raise ValueError("Give body_path or body_fields, not both")
        return self


class SetFieldsSettings(NodeSettings):
    # New or replaced fields: fixed values, and values from paths of the input.
    values: Annotated[dict[Name, JsonValue], Field(default_factory=dict, max_length=200)]
    paths: Annotated[dict[Name, Path], Field(default_factory=dict, max_length=200)]

    @model_validator(mode="after")
    def check_names(self) -> Self:
        if not self.values and not self.paths:
            raise ValueError("Give values or paths")
        if self.values.keys() & self.paths.keys():
            raise ValueError("A field is in both values and paths")
        return self


class FilterSettings(NodeSettings):
    path: Path  # In each item. Empty: the item itself.
    operator: Literal["exists", "equals", "not_equals", "greater_than", "less_than"]
    value: JsonValue = None

    @model_validator(mode="after")
    def check_value(self) -> Self:
        has_value = "value" in self.model_fields_set
        if self.operator == "exists":
            if has_value:
                raise ValueError("'exists' takes no value")
        elif not has_value:
            raise ValueError(f"{self.operator!r} needs a value")
        elif self.operator in ("greater_than", "less_than") and (
            isinstance(self.value, bool) or not isinstance(self.value, int | float)
        ):
            raise ValueError(f"{self.operator!r} needs a number")
        return self


class GetSettings(NodeSettings):
    path: Path
    default: JsonValue = None  # Used if it is given and there is nothing at the path.


_TEMPORARY = frozenset(
    {
        FailureCode.DEPENDENCY_UNAVAILABLE,
        FailureCode.RATE_LIMITED,
        FailureCode.SERVICE_FAILED,
        FailureCode.AUTHENTICATION_FAILED,
        FailureCode.OUTPUT_TOO_LARGE,
    }
)
_WRONG_INPUT = frozenset(
    {FailureCode.INVALID_INPUT_TYPE, FailureCode.MISSING_INPUT, FailureCode.OUTPUT_TOO_LARGE}
)
_OBJECT_OUT = (OutputPort(data_type=DataType.OBJECT),)

CONNECTOR_TYPES = (
    NodeType(
        "http.fetch",
        1,
        "HTTP request: read",
        HttpFetchSettings,
        outputs=_OBJECT_OUT,
        repeatable=True,
        failures=_TEMPORARY,
        description="Reads from a service with GET or HEAD.",
    ),
    NodeType(
        "http.send",
        1,
        "HTTP request: send",
        HttpSendSettings,
        outputs=_OBJECT_OUT,
        failures=_TEMPORARY | {FailureCode.MISSING_INPUT},
        description="Changes something in a service. Never repeated if it may have arrived.",
    ),
    NodeType(
        "data.set_fields",
        1,
        "Set fields",
        SetFieldsSettings,
        inputs=(InputPort(data_type=DataType.OBJECT),),
        outputs=_OBJECT_OUT,
        repeatable=True,
        failures=_WRONG_INPUT,
        description="Adds fixed values, or values from deeper in the input, to an object.",
    ),
    NodeType(
        "data.filter",
        1,
        "Filter a list",
        FilterSettings,
        inputs=(InputPort(data_type=DataType.ARRAY),),
        outputs=(OutputPort(data_type=DataType.ARRAY),),
        repeatable=True,
        failures=_WRONG_INPUT,
        description="Keeps the items of a list that match a condition.",
    ),
    NodeType(
        "data.combine",
        1,
        "Combine objects",
        inputs=(InputPort(data_type=DataType.OBJECT, multiple=True),),
        outputs=_OBJECT_OUT,
        repeatable=True,
        failures=_WRONG_INPUT | {FailureCode.INPUT_TOO_LARGE},
        description="Makes one object of several. For a field that two have, the later wins.",
    ),
    NodeType(
        "data.get",
        1,
        "Get a value",
        GetSettings,
        repeatable=True,
        failures=_WRONG_INPUT,
        description="Sends on the value at a path of the input.",
    ),
)
