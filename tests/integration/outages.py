"""Ways to break Redis and PostgreSQL without touching anything that belongs to a developer."""

import asyncio
import socket
import subprocess
import time
from contextlib import suppress
from typing import Any, Literal, Self

from redis.asyncio import Redis

from flowforge_engine.stream import GROUP

IMAGE = "redis:8.12.2-alpine"  # The same as in docker-compose.yml, which a test checks.


class Gate:
    """A TCP connection on the way to a server, which a test can interfere with.

    open: everything passes. closed: connections end at once. frozen: connections stay, and
    nothing moves. What was sent meanwhile arrives when the gate opens again, even if the sender
    has given up, as with a process that was paused. mute: requests arrive, and answers are lost.
    """

    def __init__(self, target: int) -> None:
        self.target = target
        self.port = 0
        self.connections = 0  # All that were ever made.
        self.delay = 0.0  # Seconds for each packet, in both directions.
        self._mode: Literal["open", "closed", "frozen", "mute"] = "open"
        self._moving = asyncio.Event()
        self._moving.set()
        self._writers: set[asyncio.StreamWriter] = set()
        self._tasks: set[asyncio.Task[Any]] = set()

    async def __aenter__(self) -> Self:
        self._server = await asyncio.start_server(self._accept, "127.0.0.1", 0)
        self.port = self._server.sockets[0].getsockname()[1]
        return self

    async def __aexit__(self, *_: object) -> None:
        self._server.close()
        self.close()
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)

    def open(self) -> None:
        self._mode = "open"
        self._moving.set()

    def close(self) -> None:
        self._mode = "closed"
        self._moving.set()
        for writer in self._writers:
            writer.transport.abort()

    def freeze(self) -> None:
        self._mode = "frozen"
        self._moving.clear()

    def mute(self) -> None:
        self._mode = "mute"

    async def _accept(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.connections += 1
        if (task := asyncio.current_task()) is not None:
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)
        self._writers.add(writer)
        others = None
        try:
            await self._moving.wait()
            if self._mode == "closed":
                return
            with suppress(OSError):
                other_reader, others = await asyncio.open_connection("127.0.0.1", self.target)
                self._writers.add(others)
                await asyncio.gather(
                    self._pass(reader, others, answers=False),
                    self._pass(other_reader, writer, answers=True),
                )
        finally:
            for used in (writer, others):
                if used:
                    self._writers.discard(used)
                    used.transport.abort()

    async def _pass(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, *, answers: bool
    ) -> None:
        with suppress(OSError):
            while data := await reader.read(65536):
                if self.delay:
                    await asyncio.sleep(self.delay)
                await self._moving.wait()
                if answers and self._mode == "mute":
                    continue
                writer.write(data)
                await writer.drain()
        with suppress(OSError):
            writer.write_eof()


class OwnRedis:
    def __init__(self, name: str, port: int, password: str) -> None:
        self.name = name
        self.port = port
        self._password = password
        self._client: Redis | None = None

    def create(self) -> None:
        self._docker("rm", "--force", self.name)
        published = f"127.0.0.1:{self.port}:6379"
        server = ("redis-server", "--save", "", "--requirepass", self._password)
        self._docker("run", "--detach", "--name", self.name, "-p", published, IMAGE, *server)

    def start(self) -> None:
        """Return when Redis answers. Docker returns earlier, and accepts connections for it."""
        self._docker("start", self.name)
        for _ in range(100):
            with (
                suppress(OSError),
                socket.create_connection(("127.0.0.1", self.port), timeout=1) as connection,
            ):
                connection.sendall(b"PING\r\n")
                if connection.recv(1):  # An error, as there is no password. But an answer.
                    return
            time.sleep(0.1)
        raise AssertionError("The disposable Redis doesn't answer")

    def stop(self) -> None:
        """It keeps nothing, so stopping it also loses everything."""
        self._docker("stop", "--time", "1", self.name)

    def remove(self) -> None:
        self._docker("rm", "--force", "--volumes", self.name)

    @staticmethod
    def _docker(*args: str) -> None:
        done = subprocess.run(["docker", *args], capture_output=True, text=True, check=False)
        assert done.returncode == 0, done.stderr

    @property
    def client(self) -> Redis:
        """Directly, not through a gate."""
        if self._client is None:
            self._client = Redis(port=self.port, password=self._password, decode_responses=True)
        return self._client

    async def disconnect(self) -> None:
        if self._client:
            await self._client.aclose()
            self._client = None

    async def group(self, stream: str) -> dict[str, Any] | None:
        for group in await self.client.xinfo_groups(stream):
            if group["name"] == GROUP:
                return dict(group)
        return None
