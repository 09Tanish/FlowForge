"""What the contracts of the HTTP nodes refuse before anything runs."""

import json
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from flowforge_core.builtin import BUILTIN_TYPES
from flowforge_core.definition import read_definition
from flowforge_core.json_values import parse_strictly
from flowforge_core.validation import validate_workflow


def check(node_type: str, settings: dict[str, Any]) -> None:
    parse_strictly(BUILTIN_TYPES.latest(node_type).settings, settings)


def test_only_reading_may_be_repeated() -> None:
    assert BUILTIN_TYPES.latest("http.fetch").repeatable
    assert not BUILTIN_TYPES.latest("http.send").repeatable


@pytest.mark.parametrize(
    "url",
    [
        "ftp://example.com/",
        "file:///etc/passwd",
        "example.com",
        "http://",
        "http://user:password@example.com/",
        "http://user@example.com/",
        "http://exa mple.com/",
        "http://example.com/a\r\nX: y",
        "http://ex%61mple.com/",
        "http://example.com\\@evil.test/",
        "http://example.com:99999/",
        "http://example.com:0/",
        "http://[::1/",
        "http://exämple.com/",
        "https://example.com/#part",
    ],
)
def test_urls_that_are_refused(url: str) -> None:
    with pytest.raises(ValidationError):
        check("http.fetch", {"url": url})


@pytest.mark.parametrize(
    "name",
    ["Authorization", "cookie", "Host", "Proxy-Authorization", "Content-Length", "X-Api-Key",
     "Transfer-Encoding", "Connection", "Idempotency-Key", "bad name", "a:b"],
)  # fmt: skip
def test_headers_that_are_refused(name: str) -> None:
    with pytest.raises(ValidationError):
        check("http.send", {"url": "https://example.com/", "headers": {name: "x"}})


def test_methods_and_bodies() -> None:
    url = "https://example.com/"
    check("http.fetch", {"url": url, "method": "HEAD", "headers": {"X-Trace": "1"}})
    check("http.send", {"url": url, "method": "DELETE", "body_path": ""})
    for node_type, settings in (
        ("http.fetch", {"method": "POST"}),
        ("http.send", {"method": "GET"}),
        ("http.fetch", {"body_path": ""}),
        ("http.send", {"body_path": "", "body_fields": {"a": "b"}}),
        ("http.fetch", {"credential": "not-an-id"}),
        ("http.fetch", {"timeout_seconds": 0}),
        ("http.fetch", {"headers": {"X": "a\nb"}}),
    ):
        with pytest.raises(ValidationError):
            check(node_type, {"url": url} | settings)


def test_data_settings() -> None:
    for node_type, settings in (
        ("data.set_fields", {}),
        ("data.set_fields", {"values": {"a": 1}, "paths": {"a": "b"}}),
        ("data.filter", {"path": "", "operator": "equals"}),
        ("data.filter", {"path": "", "operator": "less_than", "value": "1"}),
        ("data.get", {}),
    ):
        with pytest.raises(ValidationError):
            check(node_type, settings)


def test_the_example() -> None:
    """In a folder of its own: the accepted core of compatibility.py doesn't know these types."""
    path = Path(__file__).parents[3] / "docs/architecture/examples/connectors/webhook-order.json"
    definition = read_definition(json.loads(path.read_text()))
    assert validate_workflow(definition, BUILTIN_TYPES).issues == ()
