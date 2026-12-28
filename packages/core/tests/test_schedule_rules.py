from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from flowforge_core.schedules import (
    MAX_COUNTED,
    Cron,
    Interval,
    ScheduleError,
    next_after,
    parse_cron,
    plan_due,
    upcoming,
)

BERLIN = ZoneInfo("Europe/Berlin")
NEW_YORK = ZoneInfo("America/New_York")
LORD_HOWE = ZoneInfo("Australia/Lord_Howe")  # Its summer time is only 30 minutes.
ZONES = (BERLIN, NEW_YORK, LORD_HOWE, ZoneInfo("UTC"), ZoneInfo("Asia/Kathmandu"))
MINUTE = timedelta(minutes=1)


def utc(*parts: int) -> datetime:
    return datetime(*parts, tzinfo=UTC)  # type: ignore[misc, arg-type]


def test_fields_lists_ranges_steps_and_names() -> None:
    cron = parse_cron("*/20 9-17/4 1,15 JAN-mar,dec fri-sun,7")
    assert cron.minutes == (0, 20, 40)
    assert cron.hours == (9, 13, 17)
    assert cron.days == {1, 15}
    assert cron.months == {1, 2, 3, 12}
    assert cron.weekdays == {5, 6, 0}
    assert parse_cron("0 0 * * 0") == parse_cron("0 0 * * 7")


@pytest.mark.parametrize(
    "expression",
    [
        "",
        "* * * *",
        "* * * * * *",
        "60 * * * *",
        "* 24 * * *",
        "* * 0 * *",
        "* * * 13 *",
        "* * * * 8",
        "5-1 * * * *",
        "*/0 * * * *",
        "5/10 * * * *",
        "a * * * *",
        "1,,2 * * * *",
        "1- * * * *",
        "*/ * * * *",
        "*-5 * * * *",
        "*/x * * * *",
        "@daily",
        "\u00b2 * * * *",
        "0 0 30 2 *",
        "0 0 31 4,6 *",
        "1" * 300,
    ],
)
def test_wrong_or_impossible_expressions_are_refused(expression: str) -> None:
    with pytest.raises(ScheduleError):
        parse_cron(expression)


def test_day_of_month_or_weekday_when_both_are_limited() -> None:
    after = utc(2027, 1, 1)  # A Friday.
    both = upcoming(parse_cron("0 0 13 * fri"), after, UTC, 3)
    assert [at.day for at in both] == [8, 13, 15]
    # A field that starts with * isn't limited: every second day that is also a Friday.
    starred = upcoming(parse_cron("0 0 */2 * fri"), after, UTC, 2)
    assert [at.day for at in starred] == [15, 29]
    # Impossible as a day, but the weekday is enough.
    assert next_after(parse_cron("0 0 30 2 mon"), after, UTC) == utc(2027, 2, 1)


def test_rare_dates_are_found() -> None:
    assert next_after(parse_cron("0 0 29 2 *"), utc(2097, 1, 1), UTC) == utc(2104, 2, 29)


@pytest.mark.parametrize(
    ("zone", "expression", "after", "expected"),
    [
        # Spring: 02:30 doesn't exist, so it happens when the gap ends.
        (BERLIN, "30 2 * * *", utc(2027, 3, 27, 2), utc(2027, 3, 28, 1)),
        (NEW_YORK, "30 2 * * *", utc(2027, 3, 13, 12), utc(2027, 3, 14, 7)),
        (LORD_HOWE, "15 2 * * *", utc(2027, 10, 2, 0), utc(2027, 10, 2, 15, 30)),
        # Autumn: 02:30 exists twice, and only the first one counts.
        (BERLIN, "30 2 * * *", utc(2027, 10, 30, 12), utc(2027, 10, 31, 0, 30)),
        (BERLIN, "30 2 * * *", utc(2027, 10, 31, 0, 30), utc(2027, 11, 1, 1, 30)),
        (BERLIN, "30 2 * * *", utc(2027, 10, 31, 1, 15), utc(2027, 11, 1, 1, 30)),
        (NEW_YORK, "30 1 * * *", utc(2027, 11, 7, 5, 30), utc(2027, 11, 8, 6, 30)),
        (LORD_HOWE, "45 1 * * *", utc(2027, 4, 3, 0), utc(2027, 4, 3, 14, 45)),
        (LORD_HOWE, "45 1 * * *", utc(2027, 4, 3, 14, 45), utc(2027, 4, 4, 15, 15)),
    ],
)
def test_daylight_saving_time(
    zone: ZoneInfo, expression: str, after: datetime, expected: datetime
) -> None:
    assert next_after(parse_cron(expression), after, zone) == expected


def test_all_times_of_a_gap_happen_only_once() -> None:
    found = upcoming(parse_cron("*/15 2,3 * * *"), utc(2027, 3, 28), BERLIN, 3)
    # 03:00 local, which also stands for 02:00 to 02:45, then 03:15 and 03:30.
    assert found == [utc(2027, 3, 28, 1), utc(2027, 3, 28, 1, 15), utc(2027, 3, 28, 1, 30)]


def test_intervals_count_in_utc_from_their_anchor() -> None:
    cadence = Interval(3600, utc(2027, 3, 27, 23, 10))
    assert next_after(cadence, utc(2020, 1, 1), BERLIN) == utc(2027, 3, 28, 0, 10)
    assert upcoming(cadence, utc(2027, 3, 28, 0, 10), BERLIN, 2) == [
        utc(2027, 3, 28, 1, 10),
        utc(2027, 3, 28, 2, 10),
    ]


def naive(cron: Cron, after: datetime, zone: ZoneInfo) -> datetime:
    """Every minute of UTC, one after another."""

    def matches(local: datetime) -> bool:
        return (
            local.minute in cron.minutes
            and local.hour in cron.hours
            and cron.matches_day(local.date())
        )

    at = after.replace(second=0, microsecond=0)
    while True:
        at += MINUTE
        local = at.astimezone(zone)
        if matches(local) and not local.fold:
            return at
        # The local times that were jumped over just before this minute.
        skipped = (at - MINUTE).astimezone(zone).replace(tzinfo=None) + MINUTE
        while skipped < local.replace(tzinfo=None):
            if matches(skipped):
                return at
            skipped += MINUTE


def part(low: int, high: int) -> st.SearchStrategy[str]:
    value = st.integers(low, high)
    pair = st.tuples(value, value).map(sorted)
    return st.one_of(
        st.just("*"),
        st.integers(2, 20).map("*/{}".format),
        st.lists(value, min_size=1, max_size=3).map(lambda v: ",".join(map(str, v))),
        pair.map(lambda p: f"{p[0]}-{p[1]}"),
    )


@st.composite
def near_a_change(draw: st.DrawFn) -> datetime:
    """Mostly around the changes of the clocks in 2027."""
    day = draw(st.sampled_from([(3, 14), (3, 28), (4, 4), (10, 3), (10, 31), (11, 7), (7, 1)]))
    minutes = draw(st.integers(-36 * 60, 36 * 60))
    return utc(2027, *day) + timedelta(minutes=minutes, seconds=draw(st.integers(0, 59)))


@settings(max_examples=150, deadline=None)
@given(
    part(0, 59),
    part(0, 23),
    st.sampled_from(["*", "*", "1-31/2"]),
    near_a_change(),
    st.sampled_from(ZONES),
)
def test_agrees_with_the_naive_way(
    minute: str, hour: str, day: str, after: datetime, zone: ZoneInfo
) -> None:
    cron = parse_cron(f"{minute} {hour} {day} * *")
    first = next_after(cron, after, zone)
    assert first == naive(cron, after, zone)
    assert next_after(cron, first, zone) == naive(cron, first, zone)


NOW = utc(2027, 6, 1, 12, 0, 30)
HOURLY = parse_cron("0 * * * *")


def test_an_occurrence_that_is_in_time_runs() -> None:
    due = plan_due(HOURLY, UTC, utc(2027, 6, 1, 12), NOW, latest=False)
    assert (due.run, due.at, due.missed, due.next_at) == (
        True,
        utc(2027, 6, 1, 12),
        0,
        utc(2027, 6, 1, 13),
    )


def test_missed_occurrences_are_skipped_or_only_the_last_one_runs() -> None:
    since = utc(2027, 6, 1, 8)
    skip = plan_due(HOURLY, UTC, since, NOW, latest=False)
    # 12:00 is only 30 seconds late, so it isn't missed: it is the next one.
    assert (skip.run, skip.at, skip.missed, skip.next_at) == (False, since, 4, utc(2027, 6, 1, 12))
    latest = plan_due(HOURLY, UTC, since, NOW, latest=True)
    assert (latest.run, latest.at, latest.missed, latest.next_at) == (
        True,
        utc(2027, 6, 1, 12),
        4,
        utc(2027, 6, 1, 13),
    )
    alone = plan_due(HOURLY, UTC, utc(2027, 6, 1, 11), utc(2027, 6, 1, 11, 30), latest=True)
    assert (alone.run, alone.at, alone.missed) == (True, utc(2027, 6, 1, 11), 0)


def test_very_many_missed_occurrences_are_not_all_counted() -> None:
    every_minute = parse_cron("* * * * *")
    since = utc(2020, 1, 1)
    for latest in (False, True):
        due = plan_due(every_minute, BERLIN, since, NOW, latest=latest)
        assert (due.missed, due.missed_at_least) == (MAX_COUNTED, True)
    assert due.at == utc(2027, 6, 1, 12)
    # Arithmetic is enough for an interval, so that number is exact.
    exact = plan_due(Interval(60, since), UTC, since + MINUTE, NOW, latest=True)
    assert (exact.at, exact.missed_at_least) == (utc(2027, 6, 1, 12), False)
    assert exact.missed == (exact.at - since) // MINUTE - 1
