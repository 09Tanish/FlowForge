"""When a schedule is due. docs/architecture/scheduling.md has the rules and the DST table.

No clock and no I/O: the caller passes the instants and the time zone.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta, tzinfo

MIN_INTERVAL_SECONDS = 60
MAX_INTERVAL_SECONDS = 366 * 24 * 3600
MAX_CRON_CHARACTERS = 200
CRON_FIELDS = 5
# An occurrence is missed if it is later than this.
TOLERANCE = timedelta(seconds=60)
# So many missed occurrences of a cron are counted one by one. Beyond that it is "at least".
MAX_COUNTED = 1000
# 41 years: "29 February on a Sunday" can take 40 around the year 2100.
_MAX_DAYS = 41 * 366
_MICROSECOND = timedelta(microseconds=1)

_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_WEEKDAYS = ("sun", "mon", "tue", "wed", "thu", "fri", "sat")
_LONGEST = (31, 29, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)


class ScheduleError(ValueError):
    """The message can be shown to people: it never repeats what was sent."""


@dataclass(frozen=True)
class Cron:
    minutes: tuple[int, ...]
    hours: tuple[int, ...]
    days: frozenset[int]
    months: frozenset[int]
    weekdays: frozenset[int]  # 0 is Sunday.
    either: bool  # Day of month and weekday are both limited, so one of them is enough.

    def matches_day(self, day: date) -> bool:
        if day.month not in self.months:
            return False
        of_month, of_week = day.day in self.days, day.isoweekday() % 7 in self.weekdays
        return of_month or of_week if self.either else of_month and of_week


@dataclass(frozen=True)
class Interval:
    seconds: int
    anchor: datetime  # The first occurrence is one interval after it.


Cadence = Cron | Interval


@dataclass(frozen=True)
class Due:
    """What to do with a schedule whose time has come."""

    at: datetime  # The occurrence that is recorded.
    run: bool
    missed: int  # Occurrences that are left out, without a run.
    missed_at_least: bool  # There were more than were counted.
    next_at: datetime


def parse_cron(expression: str) -> Cron:
    """Five fields: minute, hour, day of month, month, weekday."""
    if len(expression) > MAX_CRON_CHARACTERS:
        raise ScheduleError(f"longer than {MAX_CRON_CHARACTERS} characters")
    fields = expression.lower().split()
    if len(fields) != CRON_FIELDS:
        raise ScheduleError("needs five fields: minute, hour, day of month, month, weekday")
    minute, hour, day, month, weekday = fields
    days = _field(day, "day of month", 1, 31)
    months = _field(month, "month", 1, 12, _MONTHS)
    weekdays = frozenset(d % 7 for d in _field(weekday, "weekday", 0, 7, _WEEKDAYS))
    # As in every cron: a field that starts with * doesn't count as limited.
    either = not day.startswith("*") and not weekday.startswith("*")
    if not either and min(days) > max(_LONGEST[m - 1] for m in months):
        raise ScheduleError("never happens: none of these months has such a day")
    return Cron(
        tuple(sorted(_field(minute, "minute", 0, 59))),
        tuple(sorted(_field(hour, "hour", 0, 23))),
        days,
        months,
        weekdays,
        either,
    )


def _field(
    text: str, name: str, low: int, high: int, names: tuple[str, ...] = ()
) -> frozenset[int]:
    def number(word: str) -> int:
        if word in names:
            return names.index(word) + low
        if _is_number(word) and low <= int(word) <= high:
            return int(word)
        raise ScheduleError(f"{name}: each value has to be between {low} and {high}")

    values: set[int] = set()
    for item in text.split(","):
        whole, slash, step = item.partition("/")
        start, dash, end = whole.partition("-")
        if whole == "*":
            first, last = low, high
        else:
            first = number(start)
            last = number(end) if dash else first
            if end == "sun" and first > 0:
                last = 7  # "fri-sun"
            if slash and not dash:
                raise ScheduleError(f"{name}: a step needs * or a range")
        if first > last:
            raise ScheduleError(f"{name}: a range has to go upwards")
        if slash and not (_is_number(step) and int(step) >= 1):
            raise ScheduleError(f"{name}: a step has to be a number of at least 1")
        values.update(range(first, last + 1, int(step or 1)))
    return frozenset(values)


def _is_number(word: str) -> bool:
    return word.isascii() and word.isdigit()


def cadence_of(cron: str | None, interval_seconds: int | None, anchor: datetime) -> Cadence:
    """From what is saved about a schedule: it has a cron expression or an interval."""
    if cron is not None:
        return parse_cron(cron)
    if interval_seconds is None or not MIN_INTERVAL_SECONDS <= interval_seconds <= (
        MAX_INTERVAL_SECONDS
    ):
        raise ScheduleError("the interval is outside its limits")
    return Interval(interval_seconds, anchor)


def next_after(cadence: Cadence, instant: datetime, zone: tzinfo) -> datetime:
    """The first occurrence strictly after an instant, in UTC.

    A local time that doesn't exist happens at the first moment after the gap. One that exists
    twice happens once, the first time. Intervals don't know time zones.
    """
    after = instant.astimezone(UTC)
    if isinstance(cadence, Interval):
        step = timedelta(seconds=cadence.seconds)
        anchor = cadence.anchor.astimezone(UTC)
        return anchor + max((after - anchor) // step + 1, 1) * step
    # A local time up to the one of `after` never happens after it, so the search starts there.
    start = after.astimezone(zone).replace(tzinfo=None, second=0, microsecond=0)
    day = start.date()
    for _ in range(_MAX_DAYS):
        if cadence.matches_day(day):
            for hour in cadence.hours:
                if day == start.date() and hour < start.hour:
                    continue
                for minute in cadence.minutes:
                    local = datetime.combine(day, time(hour, minute))
                    if local >= start and (found := _instant(local, zone)) > after:
                        return found
        day += timedelta(days=1)
    raise ScheduleError("never happens")


def _instant(local: datetime, zone: tzinfo) -> datetime:
    later = local.replace(tzinfo=zone, fold=0).astimezone(UTC)
    if later.astimezone(zone).replace(tzinfo=None) == local:
        return later
    # In the gap, fold 0 gives a moment after it and fold 1 one before it. Find where it ends.
    earlier = local.replace(tzinfo=zone, fold=1).astimezone(UTC)
    offset = earlier.astimezone(zone).utcoffset()
    while (seconds := int((later - earlier).total_seconds())) > 1:
        middle = earlier + timedelta(seconds=seconds // 2)
        if middle.astimezone(zone).utcoffset() == offset:
            earlier = middle
        else:
            later = middle
    return later


def upcoming(cadence: Cadence, instant: datetime, zone: tzinfo, count: int) -> list[datetime]:
    found: list[datetime] = []
    for _ in range(count):
        instant = next_after(cadence, instant, zone)
        found.append(instant)
    return found


def plan_due(
    cadence: Cadence, zone: tzinfo, due_at: datetime, now: datetime, *, latest: bool
) -> Due:
    """Decide about the occurrence due_at, which is not after now.

    More than TOLERANCE late, it counts as missed. `latest` then runs only the last occurrence up
    to now. Otherwise none of the missed ones runs.
    """
    if now - due_at <= TOLERANCE:
        return Due(due_at, True, 0, False, next_after(cadence, due_at, zone))

    def following(instant: datetime) -> datetime:
        return next_after(cadence, instant, zone)

    if latest:
        last = _last_until(cadence, due_at, now, following)
        missed, at_least = _count(cadence, due_at, last, following)
        return Due(last, True, missed, at_least, following(now))
    # What is at most TOLERANCE late isn't missed, and is handled next.
    limit = now - TOLERANCE
    missed, at_least = _count(cadence, due_at, limit, following)
    return Due(due_at, False, missed, at_least, following(limit - _MICROSECOND))


def _last_until(
    cadence: Cadence, due_at: datetime, now: datetime, following: Callable[[datetime], datetime]
) -> datetime:
    """The last occurrence up to now, found without going through all of them."""
    if isinstance(cadence, Interval):
        step = timedelta(seconds=cadence.seconds)
        return max(due_at, cadence.anchor + (now - cadence.anchor) // step * step)
    if following(due_at) > now:
        return due_at
    early, late = due_at, now  # Something happens after `early` and nothing after `late`.
    while late - early > timedelta(minutes=1):
        middle = early + (late - early) / 2
        if following(middle) <= now:
            early = middle
        else:
            late = middle
    return following(early)


def _count(
    cadence: Cadence, first: datetime, end: datetime, following: Callable[[datetime], datetime]
) -> tuple[int, bool]:
    """How many occurrences there are from first, which is one, to before end."""
    if first >= end:
        return 0, False
    if isinstance(cadence, Interval):
        return (end - first - _MICROSECOND) // timedelta(seconds=cadence.seconds) + 1, False
    count, at = 1, following(first)
    while at < end and count < MAX_COUNTED:
        count, at = count + 1, following(at)
    return count, at < end
