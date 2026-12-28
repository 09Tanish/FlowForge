"""One HTTP request to a place that is allowed: docs/architecture/connectors.md

The name is resolved once, every address is checked, and the connection goes to a checked one, so
that a second answer of DNS can't lead elsewhere. No redirect is followed, and no proxy of the
environment is used, because a proxy would resolve the name itself. A watchdog ends the connection
when the time is over or nobody wants the answer any more, however slowly the service writes.
"""

import http.client
import ipaddress
import socket
import ssl
import zlib
from collections.abc import Collection, Mapping
from contextlib import suppress
from dataclasses import dataclass
from queue import Empty, Queue
from threading import Event, Thread
from time import monotonic
from typing import Any
from urllib.parse import urlsplit

from flowforge_core.failures import FailureCode, NodeError

_NOT_PUBLIC = tuple(
    ipaddress.ip_network(network)
    for network in (
        "64:ff9b::/96",  # NAT64 leads to an IPv4 address that nothing here has checked.
        "64:ff9b:1::/48",
        "2001::/32",  # Teredo and 6to4 carry an IPv4 address too.
        "2002::/16",
        "fec0::/10",
        "168.63.129.16/32",  # The platform service of Azure has a public-looking address.
    )
)


# What getaddrinfo returns: family, kind, protocol, name and address.
Address = tuple[int, int, int, str, tuple[Any, ...]]


@dataclass(frozen=True)
class Reply:
    status: int
    headers: Mapping[str, str]  # Names in lower case.
    body: bytes  # Decompressed.


def is_public(address: str) -> bool:
    ip = ipaddress.ip_address(address)
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        return False
    special = ip.is_multicast or ip.is_reserved or ip.is_unspecified
    return ip.is_global and not special and not any(ip in network for network in _NOT_PUBLIC)


def resolve(
    host: str, port: int, allowed_private: Collection[str], seconds: float
) -> list[Address]:
    """Return what to connect to. Refuses a name with any address that isn't public."""
    answer: Queue[list[Address] | Exception] = Queue()

    def ask() -> None:
        try:
            answer.put(list(socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)))
        except Exception as error:
            answer.put(error)

    # In a thread of its own, because asking for a name has no time limit.
    Thread(target=ask, daemon=True).start()
    try:
        found = answer.get(timeout=max(seconds, 0))
    except Empty:
        found = OSError()
    if isinstance(found, Exception) or not found:
        message = "The name of the service couldn't be resolved."
        raise NodeError(FailureCode.DEPENDENCY_UNAVAILABLE, message)
    if host not in allowed_private and not all(is_public(entry[4][0]) for entry in found):
        message = "This host has an address that FlowForge may not connect to."
        raise NodeError(FailureCode.INVALID_CONFIGURATION, message)
    return found


class _Connection:
    """The socket of one request, which another thread may shut."""

    def __init__(self, seconds: float, stop: Event) -> None:
        self.deadline = monotonic() + seconds
        self.sock: socket.socket | None = None
        self.expired = False
        self.done = False
        self._stop = stop
        Thread(target=self._watch, daemon=True).start()

    def left(self) -> float:
        left = self.deadline - monotonic()
        if left <= 0 or self._stop.is_set():
            raise TimeoutError
        return left

    def _watch(self) -> None:
        self._stop.wait(max(self.deadline - monotonic(), 0))
        if not self.done:
            self.expired = True
            if self.sock:
                with suppress(OSError):
                    # Not the method of SSLSocket, which changes state that the reader uses.
                    socket.socket.shutdown(self.sock, socket.SHUT_RDWR)

    def close(self) -> None:
        self.done = True
        self._stop.set()  # Ends the watchdog.
        if self.sock:
            self.sock.close()

    def open(
        self, addresses: list[Address], host: str, tls: ssl.SSLContext | None
    ) -> socket.socket:
        error: OSError = OSError()
        for family, kind, protocol, _, address in addresses:
            sock = socket.socket(family, kind, protocol)
            self.sock = sock
            try:
                sock.settimeout(self.left())
                sock.connect(address)
                break
            except OSError as failed:
                sock.close()
                error = failed
        else:
            raise error
        if tls:
            sock.settimeout(self.left())
            # The handshake by itself, so that the watchdog knows the socket that it happens on.
            self.sock = tls.wrap_socket(sock, server_hostname=host, do_handshake_on_connect=False)
            self.sock.do_handshake()
        return self.sock


def request(  # noqa: PLR0913 - the parts of a request and its limits
    method: str,
    url: str,
    headers: Mapping[str, str],
    body: bytes | None,
    *,
    seconds: float,
    max_bytes: int,
    allowed_private: Collection[str],
    stop: Event,
    tls: ssl.SSLContext | None = None,
) -> Reply:
    """Send one request. The URL was checked by the contract of the node.

    DEPENDENCY_UNAVAILABLE promises that nothing was sent. After that, a failure never does.
    """
    parts = urlsplit(url)
    host = parts.hostname or ""
    secure = parts.scheme == "https"
    port = parts.port or (443 if secure else 80)
    connection = _Connection(seconds, stop)
    try:
        try:
            addresses = resolve(host, port, allowed_private, connection.left())
            context = (tls or ssl.create_default_context()) if secure else None
            sock = connection.open(addresses, host, context)
            connection.left()  # Not sent if the time is over, or nobody wants it any more.
        except OSError:  # Also a certificate that can't be verified, and a time limit.
            message = "No connection to the service could be made."
            raise NodeError(FailureCode.DEPENDENCY_UNAVAILABLE, message) from None
        client = http.client.HTTPConnection(host, port)
        client.sock = sock
        client.auto_open = 0  # It never connects by itself, which would resolve the name again.
        target = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
        try:
            sock.settimeout(connection.left())
            client.request(method, target, body, {"Host": parts.netloc, **headers})
            # Closed also after a failure, or its file would keep the connection open.
            with client.getresponse() as response:
                content = _read(response, connection, max_bytes)
        except (OSError, http.client.HTTPException, zlib.error) as error:
            if connection.expired or isinstance(error, TimeoutError):
                raise _too_slow() from None
            if isinstance(error, zlib.error):
                message = "The answer of the service can't be decompressed."
                raise NodeError(FailureCode.INVALID_OUTPUT, message) from None
            message = "The connection to the service broke before its answer was complete."
            raise NodeError(FailureCode.SERVICE_FAILED, message) from None
        if connection.expired:  # A shut connection can look like the end of an answer.
            raise _too_slow()
        found = {name.lower(): value for name, value in response.headers.items()}
        return Reply(response.status, found, content)
    finally:
        connection.close()


def _too_slow() -> NodeError:
    return NodeError(FailureCode.TIMEOUT, "The service didn't answer in time.")


def _read(response: http.client.HTTPResponse, connection: _Connection, limit: int) -> bytes:
    """Read the body, and count what it is after decompression."""
    encoding = response.headers.get("content-encoding", "identity").strip().lower()
    if encoding not in ("identity", "gzip", "deflate"):
        message = "The service compressed its answer in a way that FlowForge can't read."
        raise NodeError(FailureCode.INVALID_OUTPUT, message)
    decompressor = None if encoding == "identity" else zlib.decompressobj(zlib.MAX_WBITS | 32)
    body, received = bytearray(), 0
    while chunk := response.read1(65536):
        connection.left()
        received += len(chunk)
        if decompressor:
            chunk = decompressor.decompress(chunk, limit + 1 - len(body))
        body += chunk
        if max(len(body), received) > limit:
            message = f"The answer of the service is larger than {limit // 1024} KiB."
            raise NodeError(FailureCode.OUTPUT_TOO_LARGE, message)
    if response.length:  # Fewer bytes than announced.
        raise http.client.IncompleteRead(b"")
    if decompressor and received and not decompressor.eof:
        raise zlib.error
    return bytes(body)
