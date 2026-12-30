"""Where the time of a run went, from the times that were saved. docs/api/runs.md explains it."""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum


class Phase(StrEnum):
    """The most advanced one comes first. A moment counts for the first one that applies."""

    EXECUTING = "executing"
    LOST = "lost"  # The worker disappeared, and its lease hadn't ended yet.
    QUEUE = "queue"  # Ready, and no worker had taken it.
    RETRY = "retry"
    PLACE = "place"  # Before the run was started.
    OTHER = "other"


OF_STEPS = (Phase.EXECUTING, Phase.LOST, Phase.QUEUE, Phase.RETRY)


@dataclass(frozen=True)
class AttemptTimes:
    """One attempt, or the next one of a step that is ready. None: not known, or not yet."""

    ready_at: datetime | None
    started_at: datetime | None
    finished_at: datetime | None
    is_lost: bool = False
    waits_for_retry: bool = False  # After it, a retry was planned.
    retry_due_at: datetime | None = None  # When that wait was over.


@dataclass(frozen=True)
class Spent:
    phases: dict[Phase, timedelta]  # Each moment once.
    work: dict[Phase, timedelta]  # Of all steps together.

    @property
    def main_phase(self) -> Phase | None:
        longest = max(self.phases, key=lambda phase: self.phases[phase])
        return longest if self.phases[longest] else None


Span = tuple[Phase, datetime, datetime]


def spans_of(attempt: AttemptTimes, until: datetime) -> list[Span]:
    """What an attempt did one after the other. Whatever hasn't ended yet goes on until then."""
    spans: list[Span] = []
    if attempt.ready_at:
        spans.append((Phase.QUEUE, attempt.ready_at, attempt.started_at or until))
    if attempt.started_at:
        kind = Phase.LOST if attempt.is_lost else Phase.EXECUTING
        spans.append((kind, attempt.started_at, attempt.finished_at or until))
    if attempt.finished_at and attempt.waits_for_retry:
        spans.append((Phase.RETRY, attempt.finished_at, attempt.retry_due_at or until))
    # A clock that was set back must not lead to negative durations.
    return [(phase, begin, max(begin, end)) for phase, begin, end in spans]


def time_spent(
    created_at: datetime,
    started_at: datetime | None,
    until: datetime,
    attempts: Iterable[AttemptTimes],
) -> Spent:
    """Until is the end of the run, or now."""
    until = max(until, created_at)
    began = min(max(started_at or until, created_at), until)
    work = dict.fromkeys(OF_STEPS, timedelta())
    changes: list[tuple[datetime, Phase, int]] = []
    for attempt in attempts:
        for phase, begin, end in spans_of(attempt, until):
            work[phase] += end - begin
            inside = (max(begin, began), min(end, until))
            if inside[0] < inside[1]:
                changes += [(inside[0], phase, 1), (inside[1], phase, -1)]
    changes.sort(key=lambda change: change[0])
    phases = dict.fromkeys(Phase, timedelta())
    phases[Phase.PLACE] = began - created_at
    open_now = dict.fromkeys(OF_STEPS, 0)
    before = began
    for moment, phase, number in changes:
        current = next((p for p in OF_STEPS if open_now[p]), Phase.OTHER)
        phases[current] += moment - before
        open_now[phase] += number
        before = moment
    phases[Phase.OTHER] += until - before
    return Spent(phases, work)
