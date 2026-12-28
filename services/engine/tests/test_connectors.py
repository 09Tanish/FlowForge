"""The safety rules of the HTTP nodes, against a server of the test, and what the data nodes do."""

import gzip
import json
import socket
import ssl
import sys
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Event, Timer
from time import monotonic
from typing import Any

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from flowforge_core.builtin import BUILTIN_TYPES
from flowforge_core.definition import Node
from flowforge_core.failures import FailureCode, NodeError
from flowforge_engine import network
from flowforge_engine.connectors import Context, Secret
from flowforge_engine.execution import execute_node
from flowforge_engine.handlers import BUILTIN_HANDLERS

sys.path.insert(0, str(Path(__file__).parents[3] / "tests" / "integration"))

from service import Answer, Service, local_service, zipped

LOCAL = frozenset({"127.0.0.1", "localhost"})
TOKEN = "s3cret-token-value"


@pytest.fixture
def service() -> Iterator[Service]:
    with local_service() as running:
        yield running


def run(node_type: str, settings: dict[str, Any], value: Any = None, **context: Any) -> Any:
    node = Node(id="x", type=node_type, type_version=1, name="X", settings=settings)
    options: dict[str, Any] = {"allowed_private": LOCAL, "max_seconds": 5, "max_bytes": 2000}
    given = Context(**options | context)
    outputs = execute_node(
        node,
        BUILTIN_TYPES.latest(node_type),
        BUILTIN_HANDLERS,
        {"main": [{} if value is None else value]},
        run_input=None,
        operation="origin/x",
        max_bytes=10_000,
        context=given,
    )
    return outputs["main"]


def failed(
    node_type: str, settings: dict[str, Any], value: Any = None, **context: Any
) -> NodeError:
    with pytest.raises(NodeError) as caught:
        run(node_type, settings, value, **context)
    return caught.value


def bearer(*hosts: str) -> Secret:
    return Secret("bearer", hosts or ("127.0.0.1",), None, {"secret": TOKEN})


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "127.8.9.10",
        "0.0.0.0",  # noqa: S104 - it is refused
        "10.0.0.1",
        "172.16.0.1",
        "192.168.1.1",
        "169.254.169.254",
        "100.64.0.1",
        "100.100.100.200",
        "168.63.129.16",
        "192.0.0.8",
        "198.18.0.1",
        "224.0.0.1",
        "240.0.0.1",
        "255.255.255.255",
        "::",
        "::1",
        "::127.0.0.1",
        "::ffff:127.0.0.1",
        "::ffff:8.8.8.8",
        "64:ff9b::7f00:1",
        "64:ff9b:1::1",
        "2002:7f00:1::1",
        "2001::1",
        "fc00::1",
        "fd00:ec2::254",
        "fe80::1",
        "fec0::1",
        "ff02::1",
        "2001:db8::1",
    ],
)
def test_addresses_that_are_not_public(address: str) -> None:
    assert not network.is_public(address)


@pytest.mark.parametrize("address", ["8.8.8.8", "93.184.215.14", "2606:4700:4700::1111"])
def test_public_addresses(address: str) -> None:
    assert network.is_public(address)


@pytest.mark.parametrize(
    "host", ["127.0.0.1", "localhost", "[::1]", "2130706433", "0x7f.1", "127.1"]
)
def test_a_local_service_is_refused_in_every_writing(host: str, service: Service) -> None:
    settings = {"url": f"http://{host}:{service.port}/"}
    error = failed("http.fetch", settings, allowed_private=frozenset())
    assert error.code is FailureCode.INVALID_CONFIGURATION
    assert service.received == []


def test_one_private_address_of_several_refuses_the_name(monkeypatch: pytest.MonkeyPatch) -> None:
    answers = [(2, 1, 6, "", ("93.184.215.14", 80)), (2, 1, 6, "", ("10.0.0.1", 80))]
    monkeypatch.setattr(socket, "getaddrinfo", lambda *_, **__: answers)
    error = failed("http.fetch", {"url": "http://example.test/"}, allowed_private=frozenset())
    assert error.code is FailureCode.INVALID_CONFIGURATION


def test_the_name_is_resolved_once_and_the_checked_address_is_used(
    service: Service, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A second answer of DNS, such as a private address, is never asked for."""
    asked: list[str] = []

    def resolve(host: str, port: int, **_: Any) -> list[Any]:
        asked.append(host)
        address = "127.0.0.1" if len(asked) == 1 else "10.255.255.1"
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, port))]

    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    url = f"http://rebinding.test:{service.port}/a"
    result = run("http.fetch", {"url": url}, allowed_private=frozenset({"rebinding.test"}))
    assert (result["status"], asked) == (200, ["rebinding.test"])
    assert service.received[0].headers["host"] == f"rebinding.test:{service.port}"


def test_proxies_of_the_environment_are_not_used(
    service: Service, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("http_proxy", "HTTP_PROXY", "ALL_PROXY"):
        monkeypatch.setenv(name, "http://127.0.0.1:1")
    assert run("http.fetch", {"url": service.url})["status"] == 200


def test_a_request_and_its_answer(service: Service) -> None:
    settings = {
        "url": f"{service.url}/orders?a=1",
        "query": {"q": "x y&z"},
        "headers": {"X-Source": "test"},
        "body_fields": {"order": "order.id", "first": "lines.0"},
    }
    value = {"order": {"id": 7}, "lines": ["a", "b"]}
    result = run("http.send", settings, value)
    assert result["body"] == {"ok": True}
    assert result["headers"]["content-type"] == "application/json"
    (got,) = service.received
    assert (got.method, got.path) == ("POST", "/orders?a=1&q=x+y%26z")
    assert got.headers["idempotency-key"] == "origin/x"
    assert got.headers["x-source"] == "test"
    assert json.loads(got.body) == {"order": 7, "first": "a"}


def test_bodies_that_are_text_or_missing(service: Service) -> None:
    service.reply(200, b"not json", {"Content-Type": "application/json"})
    assert run("http.fetch", {"url": service.url})["body"] == "not json"
    assert run("http.fetch", {"url": service.url, "method": "HEAD"})["body"] is None
    error = failed("http.send", {"url": service.url, "body_path": "gone"}, {"a": 1})
    assert error.code is FailureCode.MISSING_INPUT
    assert len(service.received) == 2  # Nothing was sent for the last one.


@pytest.mark.parametrize(
    ("status", "fetch", "send"),
    [
        (400, "invalid_configuration", "invalid_configuration"),
        (401, "authentication_failed", "authentication_failed"),
        (403, "authentication_failed", "authentication_failed"),
        (404, "invalid_configuration", "invalid_configuration"),
        (408, "timeout", "timeout"),
        (409, "node_failed", "node_failed"),
        (429, "rate_limited", "rate_limited"),
        (500, "service_failed", "service_failed"),
        (503, "service_failed", "service_failed"),
        (302, "invalid_configuration", "node_failed"),
    ],
)
def test_what_a_status_means(status: int, fetch: str, send: str, service: Service) -> None:
    service.reply(status, headers={"Location": f"{service.url}/elsewhere"})
    for node_type, code in (("http.fetch", fetch), ("http.send", send)):
        error = failed(node_type, {"url": service.url, "credential": None})
        assert error.code == code
        assert service.url not in error.message
    assert [one.path for one in service.received] == ["/", "/"]  # No redirect was followed.


def test_expected_statuses(service: Service) -> None:
    service.reply(404)
    assert run("http.fetch", {"url": service.url, "expected_status": [200, 404]})["status"] == 404
    service.reply(200)
    error = failed("http.fetch", {"url": service.url, "expected_status": [201]})
    assert error.code is FailureCode.NODE_FAILED


@pytest.mark.parametrize(
    ("header", "seconds"),
    [("30", 30), ("-5", 0), ("soon", 0), ("", 0), ("9" * 30, 604_800)],
)
def test_retry_after(header: str, seconds: float, service: Service) -> None:
    service.reply(429, headers={"Retry-After": header})
    assert failed("http.fetch", {"url": service.url}).not_before == seconds


def test_retry_after_with_a_date(service: Service) -> None:
    later = datetime.now(UTC) + timedelta(seconds=100)
    service.reply(503, headers={"Retry-After": later.strftime("%a, %d %b %Y %H:%M:%S GMT")})
    assert 90 < failed("http.fetch", {"url": service.url}).not_before <= 100


@pytest.mark.parametrize(
    "answer",
    [Answer(body=b"x" * 2001), zipped(b"0" * 10_000_000)],
    ids=["large", "compressed bomb"],
)
def test_the_size_of_an_answer_is_limited(answer: Answer, service: Service) -> None:
    service.answer = lambda _: answer
    assert failed("http.fetch", {"url": service.url}).code is FailureCode.OUTPUT_TOO_LARGE


def test_compressed_answers(service: Service) -> None:
    service.answer = lambda _: zipped(b"hello")
    assert run("http.fetch", {"url": service.url})["body"] == "hello"
    service.reply(200, gzip.compress(b"hello")[:-6], {"Content-Encoding": "gzip"})
    assert failed("http.fetch", {"url": service.url}).code is FailureCode.INVALID_OUTPUT
    service.reply(200, b"x", {"Content-Encoding": "br"})
    assert failed("http.fetch", {"url": service.url}).code is FailureCode.INVALID_OUTPUT


def test_an_answer_that_is_cut_off(service: Service) -> None:
    service.reply(200, b"abc", {"Content-Length": "10", "Connection": "close"})
    assert failed("http.fetch", {"url": service.url}).code is FailureCode.SERVICE_FAILED


@pytest.mark.parametrize("slow", [{"delay": 3.0}, {"drip": 0.2, "body": b"x" * 100}])
def test_the_time_limit_covers_the_whole_request(slow: dict[str, Any], service: Service) -> None:
    service.answer = lambda _: Answer(**slow)
    began = monotonic()
    error = failed("http.fetch", {"url": service.url}, max_seconds=0.6)
    assert error.code is FailureCode.TIMEOUT
    assert monotonic() - began < 2


def test_a_request_is_ended_when_nobody_wants_it_any_more(service: Service) -> None:
    service.answer = lambda _: Answer(delay=3)
    stop = Event()
    Timer(0.2, stop.set).start()
    began = monotonic()
    failed("http.fetch", {"url": service.url}, stop=stop)
    assert monotonic() - began < 2
    sent = len(service.received)
    error = failed("http.send", {"url": service.url}, stop=stop)  # Already unwanted.
    assert (error.code, len(service.received)) == (FailureCode.DEPENDENCY_UNAVAILABLE, sent)


def test_nothing_listens() -> None:
    with socket.socket() as unused:
        unused.bind(("127.0.0.1", 0))
        port = unused.getsockname()[1]
    error = failed("http.send", {"url": f"http://127.0.0.1:{port}/?key=hidden"})
    assert error.code is FailureCode.DEPENDENCY_UNAVAILABLE
    assert "hidden" not in error.message
    missing = failed("http.fetch", {"url": "http://nowhere.invalid/"})
    assert missing.code is FailureCode.DEPENDENCY_UNAVAILABLE


def test_a_credential_goes_only_to_its_hosts(service: Service) -> None:
    settings = {"url": service.url, "credential": "0" * 8 + "-0000-0000-0000-" + "0" * 12}
    run("http.fetch", settings, credential=bearer())
    assert service.received[0].headers["authorization"] == f"Bearer {TOKEN}"
    for wrong in (bearer("example.com"), None):
        error = failed("http.fetch", settings, credential=wrong)
        assert error.code is FailureCode.INVALID_CONFIGURATION
    # Without https only to a host that the operator has allowed as private.
    public = settings | {"url": "http://example.com/"}
    error = failed("http.fetch", public, credential=bearer("example.com"))
    assert error.message == "A credential is only sent over https."
    assert len(service.received) == 1


def test_kinds_of_credentials(service: Service) -> None:
    settings = {"url": service.url, "credential": "0" * 8 + "-0000-0000-0000-" + "0" * 12}
    basic = Secret("basic", ("127.0.0.1",), None, {"secret": "pw", "username": "u"})
    run("http.fetch", settings, credential=basic)
    key = Secret("api_key", ("127.0.0.1",), "X-Api-Key", {"secret": TOKEN})
    run("http.fetch", settings, credential=key)
    assert service.received[0].headers["authorization"] == "Basic dTpwdw=="
    assert service.received[1].headers["x-api-key"] == TOKEN
    assert TOKEN not in repr(key)


def test_a_secret_that_comes_back_is_blanked_out(service: Service) -> None:
    settings = {"url": service.url, "credential": "0" * 8 + "-0000-0000-0000-" + "0" * 12}
    escaped = json.dumps({TOKEN: [f"Bearer {TOKEN}"]}).replace("s3cret", "\\u00733cret")
    service.reply(200, escaped.encode())
    result = run("http.fetch", settings, credential=bearer())
    assert result["body"] == {"***": ["Bearer ***"]}


def test_tls_is_verified_against_the_name(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    certificate = _certificate(tmp_path, "service.test")
    served = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    served.load_cert_chain(certificate)
    address = lambda _, port, **__: [(2, 1, 6, "", ("127.0.0.1", port))]  # noqa: E731
    monkeypatch.setattr(socket, "getaddrinfo", address)
    trusted = ssl.create_default_context(cafile=certificate)

    def fetch(name: str, port: int, tls: ssl.SSLContext | None) -> int:
        url = f"https://{name}:{port}/"
        reply = network.request(
            "GET",
            url,
            {},
            None,
            seconds=5,
            max_bytes=100,
            allowed_private={name},
            stop=Event(),
            tls=tls,
        )
        return reply.status

    with local_service(served) as service:
        assert fetch("service.test", service.port, trusted) == 200
        for name, tls in (("other.test", trusted), ("service.test", None)):
            with pytest.raises(NodeError) as caught:
                fetch(name, service.port, tls)
            assert caught.value.code is FailureCode.DEPENDENCY_UNAVAILABLE
        assert len(service.received) == 1


def _certificate(folder: Path, name: str) -> Path:
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
    now = datetime.now(UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(1)
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(name)]), critical=False)
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    path = folder / "certificate.pem"
    path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        + certificate.public_bytes(serialization.Encoding.PEM)
    )
    return path


def test_set_fields() -> None:
    settings = {"values": {"source": "web"}, "paths": {"city": "customer.address.city"}}
    value = {"customer": {"address": {"city": "Brno"}}, "source": "old"}
    assert run("data.set_fields", settings, value) == value | {"source": "web", "city": "Brno"}
    assert failed("data.set_fields", settings, {}).code is FailureCode.MISSING_INPUT


def test_filter() -> None:
    items = [{"n": 1}, {"n": 5}, {"other": 9}, {"n": 7}]
    settings = {"path": "n", "operator": "greater_than", "value": 4}
    assert run("data.filter", settings, items) == [{"n": 5}, {"n": 7}]
    assert run("data.filter", {"path": "n", "operator": "exists"}, items) == [
        items[0],
        *items[1::2],
    ]
    wrong = failed("data.filter", settings, [{"n": "x"}])
    assert wrong.code is FailureCode.INVALID_INPUT_TYPE
    assert failed("data.filter", settings, {"n": 1}).code is FailureCode.INVALID_INPUT_TYPE


def test_get() -> None:
    value = {"a": [{"b": None}]}
    assert run("data.get", {"path": "a.0.b"}, value) is None
    assert run("data.get", {"path": ""}, value) == value
    assert run("data.get", {"path": "a.1", "default": 3}, value) == 3
    assert failed("data.get", {"path": "a.1"}, value).code is FailureCode.MISSING_INPUT


def test_combine() -> None:
    node = Node(id="x", type="data.combine", type_version=1, name="X")
    outputs = execute_node(
        node,
        BUILTIN_TYPES.latest("data.combine"),
        BUILTIN_HANDLERS,
        {"main": [{"a": 1, "b": 1}, {"b": 2}]},
        run_input=None,
        operation="o",
        max_bytes=100,
    )
    assert outputs == {"main": {"a": 1, "b": 2}}
