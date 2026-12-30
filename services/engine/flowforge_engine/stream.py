"""The Redis stream that carries messages from the dispatcher to the workers.

Everything in it may disappear at any moment. docs/architecture/redis-delivery.md says why that is
harmless, and consumer-groups.md explains the commands.
"""

import asyncio
import logging
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from enum import StrEnum
from time import monotonic, time
from typing import Any
from uuid import UUID

from redis.exceptions import ResponseError

from flowforge_engine.config import EngineSettings
from flowforge_engine.messages import Problem, StepMessage, UnreadableMessageError
from flowforge_engine.monitoring import FAILED, Monitor, cause_of
from flowforge_shared.redis import bounded, create_redis

logger = logging.getLogger(__name__)

GROUP = "workers"
# How long one read waits for messages. A frozen Redis is noticed after this and the normal limit.
READ_SECONDS = 2.0
# A consumer without messages that has been silent for this long belongs to an engine that is gone.
CONSUMER_IDLE_SECONDS = 3600.0


class Found(StrEnum):
    COMPLETE = "complete"
    NO_GROUP = "group_missing"  # The messages are still there.
    NOTHING = "stream_missing"  # Whatever was sent is lost.


@dataclass(frozen=True)
class Delivery:
    id: str
    message: StepMessage | None
    problem: Problem | None = None
    received_at: float = 0.0  # By the monotonic clock.


class TaskStream:
    def __init__(self, settings: EngineSettings, consumer: UUID) -> None:
        self.name = settings.engine_stream
        self._signals = f"{self.name}:signal"
        self._last_signal = "0"
        self.consumer = str(consumer)
        self._reclaim_ms = int(settings.engine_redelivery_seconds * 1000)
        self._client = create_redis(settings)
        self._reader = create_redis(settings, blocking_seconds=READ_SECONDS, max_connections=1)
        # Whether the stream and the group exist, as far as this process knows.
        self.is_open = asyncio.Event()

    # For the dispatcher.

    async def inspect(self) -> Found:
        try:
            groups = await self._client.xinfo_groups(self.name)
        except ResponseError as error:
            if "no such key" not in str(error):
                raise
            return Found.NOTHING
        if all(group["name"] != GROUP for group in groups):
            return Found.NO_GROUP
        self.is_open.set()
        return Found.COMPLETE

    async def state(self) -> dict[str, int]:
        """How many messages there are, and how many of them were received. Only for people."""
        try:
            groups = await self._client.xinfo_groups(self.name)
        except ResponseError as error:
            if "no such key" not in str(error):
                raise
            groups = []
        pending = sum(group["pending"] for group in groups if group["name"] == GROUP)
        return {"all": await self._client.xlen(self.name), "pending": pending}

    async def create(self) -> None:
        """Create what is missing. The group starts with the oldest message that is there."""
        try:
            await self._client.xgroup_create(self.name, GROUP, id="0", mkstream=True)
        except ResponseError as error:
            if not str(error).startswith("BUSYGROUP"):  # Another engine was faster.
                raise
        self.is_open.set()

    async def submit(self, messages: Sequence[StepMessage]) -> list[bool]:
        """Add messages, and say which ones were surely added.

        If this raises, any of them may have been added. The stream is never created here, because
        that would hide the loss of everything that was sent before.
        """
        with _timed("send"):
            async with (
                bounded(self._client.limit_seconds),
                self._client.pipeline(False) as pipeline,
            ):
                for message in messages:
                    pipeline.xadd(self.name, message.encode(), nomkstream=True)  # type: ignore[arg-type]
                replies = await pipeline.execute(raise_on_error=False)
        if errors := [reply for reply in replies if isinstance(reply, Exception)]:
            logger.error("Redis refused messages", exc_info=errors[0])
        if None in replies:
            self.is_open.clear()
        return [isinstance(reply, str) for reply in replies]

    async def expire(self, seconds: float) -> int:
        """Remove messages of a certain age, also those that a consumer has never acknowledged."""
        now, microseconds = await self._client.time()  # IDs are times by the clock of Redis.
        oldest = f"{int((now - seconds) * 1000 + microseconds / 1000)}-0"
        return int(
            await self._client.xtrim(
                self.name, minid=oldest, approximate=False, ref_policy="DELREF"
            )
        )

    async def forget_consumers(self) -> None:
        """Remove the names of engines that were killed. Their messages are taken over earlier."""
        for consumer in await self._client.xinfo_consumers(self.name, GROUP):
            if not consumer["pending"] and consumer["idle"] > CONSUMER_IDLE_SECONDS * 1000:
                await self._client.xgroup_delconsumer(self.name, GROUP, consumer["name"])

    async def wait_for_signal(self) -> bool:
        """Wait until a worker calls for the dispatcher, at most READ_SECONDS."""
        since, self._last_signal = self._last_signal, "0"  # After an error, start again.
        reply: Any = await self._reader.xread(
            {self._signals: since}, block=int(READ_SECONDS * 1000)
        )
        self._last_signal = reply[0][1][-1][0] if reply else since
        return bool(reply)

    # For the workers.

    async def signal(self) -> None:
        """Call for the dispatcher. Many calls at once are one, because only the last is kept."""
        await self._client.xadd(self._signals, {"v": "1"}, maxlen=1, approximate=False)

    async def read(self, count: int) -> list[Delivery]:
        """Wait for messages, at most READ_SECONDS. First come those that another consumer left.

        Without a stream it returns at once, and is_open is not set.
        """
        try:
            reply: Any = await self._reader.xreadgroup(
                GROUP,
                self.consumer,
                {self.name: ">"},
                count=count,
                block=int(READ_SECONDS * 1000),
                claim_min_idle_time=self._reclaim_ms,
            )
        except Exception as error:
            cause = cause_of(error)
            Monitor.count(FAILED, step="read", reason=cause)
            if cause != "missing":
                raise
            self.is_open.clear()  # The dispatcher creates it again, and knows what was lost.
            return []
        self.is_open.set()
        received_at = monotonic()
        if Monitor.is_measuring():
            _measure(reply)
        return [
            _decode(id_, fields, received_at) for _, entries in reply for id_, fields, *_ in entries
        ]

    async def acknowledge(self, delivery: Delivery) -> int:
        """Remove a message, and return how many are left."""
        with _timed("acknowledge"):
            async with bounded(self._client.limit_seconds), self._client.pipeline() as pipeline:
                pipeline.xackdel(self.name, GROUP, delivery.id)
                pipeline.xlen(self.name)
                _, left = await pipeline.execute()
        return int(left)

    async def leave(self) -> None:
        """Give back what was delivered but not claimed, and remove this consumer."""
        pending = await self._client.xpending_range(
            self.name, GROUP, "-", "+", count=1000, consumername=self.consumer
        )
        if pending:
            ids = [entry["message_id"] for entry in pending]
            # Silent: it doesn't count as a failed delivery. The next read gets them at once.
            await self._client.xnack(self.name, GROUP, "SILENT", *ids)
        await self._client.xgroup_delconsumer(self.name, GROUP, self.consumer)

    async def close(self) -> None:
        await asyncio.gather(self._client.aclose(), self._reader.aclose())


@contextmanager
def _timed(command: str) -> Iterator[None]:
    started = monotonic()
    try:
        yield
    finally:
        seconds = monotonic() - started
        Monitor.observe("flowforge_redis_command_seconds", seconds, command=command)


def _measure(reply: Any) -> None:
    """Redis says of each message for how long another consumer had it, and how often.

    Both are 0 for a new one. A worker that stops gives its messages back, and then only the number
    may be 0: that is neither a new message nor one that somebody lost.
    """
    now = time()
    for _, entries in reply:
        for entry in entries:
            match entry:
                case (str(id_), _, 0, 0):
                    # The ID is the time by the clock of Redis, which may differ from this one.
                    sent_at = int(id_.partition("-")[0]) / 1000
                    seconds = now - sent_at
                    Monitor.observe("flowforge_step_phase_seconds", seconds, phase="delivery")
                case (_, _, _, int(times)) if times:
                    Monitor.count("flowforge_messages_reclaimed_total")


def _decode(id_: str, fields: dict[str, str] | None, received_at: float) -> Delivery:
    try:
        return Delivery(id_, StepMessage.decode(fields or {}), received_at=received_at)
    except UnreadableMessageError as error:
        return Delivery(id_, None, error.problem, received_at)
