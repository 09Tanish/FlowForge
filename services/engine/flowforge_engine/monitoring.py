"""What happens to messages and leases, as log entries and as numbers.

The engine logs the numbers when it stops, shows them in the registry, and the benchmarks read them.
The Monitor also passes on what is measured. So the rest of the engine only knows the Monitor, and
nothing about Prometheus: docs/architecture/metrics.md
"""

import logging
from collections import Counter
from collections.abc import Mapping
from enum import StrEnum
from types import MappingProxyType

from flowforge_shared import metrics

logger = logging.getLogger(__name__)


class Happened(StrEnum):
    MESSAGE_SENT = "message_sent"  # For the first time, or "again" by the reconciliation.
    SENDING_FAILED = "sending_failed"
    MESSAGE_REFUSED = "message_refused"  # It can't be read.
    MESSAGES_EXPIRED = "messages_expired"
    CLAIM_ACCEPTED = "claim_accepted"
    CLAIM_REFUSED = "claim_refused"
    ACKNOWLEDGEMENT_FAILED = "acknowledgement_failed"
    CLAIM_DECLINED = "claim_declined"  # Left for another worker, which knows the type of node.
    ATTEMPT_LOST = "attempt_lost"
    RETRY_SCHEDULED = "retry_scheduled"
    RETRY_DUE = "retry_due"
    RUN_EXPIRED = "run_expired"
    # Somebody else used the run for too long.
    RECOVERY_POSTPONED = "recovery_postponed"
    DUE_POSTPONED = "due_postponed"  # The same with a retry or a deadline.
    WORKER_SILENT = "worker_silent"  # It stopped reporting without having said goodbye.
    SIGNAL_FAILED = "signal_failed"
    STREAM_CREATED = "stream_created"
    REDIS_RECOVERED = "redis_recovered"


# Everything else happens for each step, so only LOG_LEVEL=DEBUG shows it.
LEVELS = {
    Happened.SENDING_FAILED: logging.WARNING,
    Happened.MESSAGE_REFUSED: logging.WARNING,
    Happened.MESSAGES_EXPIRED: logging.INFO,
    Happened.CLAIM_REFUSED: logging.INFO,
    Happened.ACKNOWLEDGEMENT_FAILED: logging.WARNING,
    Happened.CLAIM_DECLINED: logging.INFO,
    Happened.ATTEMPT_LOST: logging.WARNING,
    Happened.RETRY_SCHEDULED: logging.INFO,
    Happened.RUN_EXPIRED: logging.WARNING,
    Happened.RECOVERY_POSTPONED: logging.WARNING,
    Happened.DUE_POSTPONED: logging.WARNING,
    Happened.WORKER_SILENT: logging.WARNING,
    Happened.STREAM_CREATED: logging.WARNING,
    Happened.REDIS_RECOVERED: logging.INFO,
}


class Monitor:
    # Of the process, not of this Monitor. Without a port for metrics they do nothing.
    count = staticmethod(metrics.count)
    observe = staticmethod(metrics.observe)
    show = staticmethod(metrics.show)
    read = staticmethod(metrics.read)
    publish = staticmethod(metrics.publish)
    lead = staticmethod(metrics.lead)
    stop_leading = staticmethod(metrics.stop_leading)
    when_committed = staticmethod(metrics.when_committed)
    locking = staticmethod(metrics.locking)
    is_measuring = staticmethod(metrics.is_on)

    def __init__(self) -> None:
        self.counts: Counter[tuple[Happened, str]] = Counter()

    def report(
        self,
        what: Happened,
        reason: str = "",
        about: Mapping[str, object] = MappingProxyType({}),
        *,
        number: int = 1,
    ) -> None:
        """Never pass the contents of a message or of a step."""
        self.counts[what, reason] += number
        extra = dict(about) | {"event": what.value} | ({"reason": reason} if reason else {})
        text = what.value.replace("_", " ").capitalize()
        logger.log(LEVELS.get(what, logging.DEBUG), text, extra=extra)

    def total(self, what: Happened) -> int:
        return sum(number for (happened, _), number in self.counts.items() if happened is what)

    def summary(self) -> dict[str, int]:
        return {
            f"{what.value}{f'.{reason}' if reason else ''}": number
            for (what, reason), number in sorted(self.counts.items())
        }
