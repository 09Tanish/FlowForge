"""The catalogue in the code against docs/architecture/metrics-catalogue.md, and its largest size.

The expected values come from the document, the core and the tables, never from metric_catalogue.py.
"""

import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from itertools import product
from math import prod
from pathlib import Path

import pytest
from prometheus_client.parser import text_string_to_metric_families

from flowforge_api.config import ApiSettings
from flowforge_api.main import API_V1_PREFIX, _route_patterns, create_app
from flowforge_core.builtin import BUILTIN_TYPES
from flowforge_core.failures import FAILURE_RULES, FailureCode, is_retryable
from flowforge_core.retries import FinalReason, RetryPolicy, why_not_retryable
from flowforge_core.states import RunState
from flowforge_shared.database import Base
from flowforge_shared.metric_catalogue import (
    ALL,
    BUCKETS,
    CATALOGUE,
    LIBRARY,
    OTHER,
    RUN_BUCKETS,
    Metric,
    Role,
)
from flowforge_shared.metrics import Metrics

DOCUMENT = (
    Path(__file__).resolve().parents[3] / "docs/architecture/metrics-catalogue.md"
).read_text()
MOST_SERIES = 5_000  # "a test should fail when a process has more"
ROLES: Mapping[str, Role] = {"A": "api", "O": "orchestrator", "W": "worker"}
COLLECTED = {
    "Event": "event",
    "0.5 s": "event",
    "Scrape": "read",
    "15 s": "snapshot",
    "5 min": "snapshot",
}
UNITS = {"seconds": "_seconds", "seconds since 1970": "_seconds", "bytes": "_bytes"}
FORBIDDEN = {
    "run", "run_id", "step_id", "node", "node_id", "attempt", "attempt_id", "workflow",
    "workflow_id", "workflow_name", "worker", "worker_id", "worker_name", "owner", "message",
    "error", "input", "output", "path", "url", "host", "user", "reference", "operation_id",
}  # fmt: skip

BY_NAME = {metric.name: metric for metric in CATALOGUE}
NODE_TYPES = {f"{n}@{v}" for n in BUILTIN_TYPES.names for v in BUILTIN_TYPES.versions(n)}


def routes_of_the_api() -> dict[str, set[str]]:
    """Of the real API, so that a new route counts here at once. Whether it works doesn't matter."""
    settings = {f"{s}_{n}": "x" for s in ("postgres", "redis") for n in ("host", "password")}
    about = settings | {"postgres_user": "x", "postgres_db": "x"}
    app = create_app(ApiSettings.model_validate(about | {"api_auth_enabled": False}))
    found = {
        path.removeprefix(API_V1_PREFIX): {method.upper() for method in item}
        for path, item in app.openapi()["paths"].items()
    }
    assert found.keys() == _route_patterns(app)
    return found


ROUTES = routes_of_the_api()


@dataclass(frozen=True)
class Row:
    """One line of a table in the document."""

    name: str
    what: str
    unit: str
    kind: str
    labels: Mapping[str, tuple[str, ...]]  # Empty: the values are said somewhere else.
    roles: set[Role]
    collected: str
    series: int
    section: str


def rows() -> Iterator[Row]:
    section = ""
    for line in DOCUMENT.splitlines():
        if line.startswith("### "):
            section = line[4:]
        cells = [cell.strip(" |") for cell in line.split(" | ")]
        if len(cells) != 11 or not cells[0].startswith("`"):
            continue
        name, what, unit, kind, labels, roles, collected, _, series, _, _ = cells
        found = dict(re.findall(r"`(\w+)`(?:: ([^;`]*?))?(?=[,;] `|$)", labels))
        yield Row(
            name.strip("`"),
            what,
            unit,
            kind.lower(),
            {label: tuple(filter(None, values.split(", "))) for label, values in found.items()},
            {ROLES[role] for role in roles.split(", ")},
            collected,
            int(series.replace(",", "")),
            section,
        )


ROWS = {row.name: row for row in rows()}
OURS = [name for name in ROWS if name not in LIBRARY]


def test_the_document_has_72_metrics_and_so_has_the_code() -> None:
    assert len(ROWS) == 72
    assert "72 metrics" in DOCUMENT
    assert len(CATALOGUE) + len(LIBRARY) == 72, "a metric is there twice"
    assert ROWS.keys() == BY_NAME.keys() | set(LIBRARY)
    for name in LIBRARY:
        assert (ROWS[name].roles, ROWS[name].labels) == (set(ALL), {})


# What the document says in a sentence instead of in the column, or leaves to another part.
OPERATIONS = (
    "claim, load, save, renew, report, search, record, start, wake, recover, expire, snapshot, "
    "request"
)
LOCKING = ("claim", "save", "recover", "wake", "cancel")
ELSEWHERE: Mapping[tuple[str, str], set[str]] = {
    ("flowforge_runs_finished_total", "state"): {s.value for s in RunState if s.is_terminal},
    ("flowforge_run_duration_seconds", "state"): {s.value for s in RunState if s.is_terminal},
    ("flowforge_recovery_runs_finished_total", "state"): {
        s.value for s in RunState if s.is_terminal
    },
    ("flowforge_runs_finished_total", "code"): {"none", "step_failed", "deadline_exceeded"},
    ("flowforge_steps_failed_total", "code"): {code.value for code in FailureCode},
    ("flowforge_steps_failed_total", "reason"): {reason.value for reason in FinalReason},
    ("flowforge_step_retries_total", "code"): {code.value for code in FailureCode},
    ("flowforge_step_phase_seconds", "phase"): {
        "dispatch", "delivery", "local", "claim", "load", "execute", "save",
    },
    # Only their number is in the document: 12 series for 4 steps.
    ("flowforge_messages_failed_total", "reason"): {"unavailable", "refused", "missing"},
    ("flowforge_claims_total", "result"): {
        "accepted", "declined", "duplicate", "outdated", "run_not_running", "unknown_step",
        "unknown_attempt", "step_not_ready",
    },
    ("flowforge_dependency_up", "dependency"): {"postgres", "redis"},
    ("flowforge_dependency_outage_seconds", "dependency"): {"postgres", "redis"},
    ("flowforge_db_transaction_seconds", "operation"): set(OPERATIONS.split(", ")),
    ("flowforge_db_statement_seconds", "operation"): set(OPERATIONS.split(", ")),
    ("flowforge_db_run_lock_held_seconds", "operation"): set(LOCKING),  # "the same"
    # Alembic's own table is in no class.
    ("flowforge_db_size_bytes", "table"): {*Base.metadata.tables, "alembic_version"},
    ("flowforge_loop_last_success_seconds", "loop"): {
        "orchestrator", "recovery", "dispatcher", "worker",
    },
    ("flowforge_gc_pause_seconds", "generation"): {"0", "1", "2"},
    ("flowforge_build_info", "role"): {"api", "all", "orchestrator", "worker"},
    # Open lists: the process says its version, and the API its routes.
    ("flowforge_build_info", "version"): set(),
    ("flowforge_http_request_seconds", "route"): set(),
    ("flowforge_http_request_seconds", "method"): {
        "GET", "POST", "PUT", "PATCH", "DELETE", OTHER,
    },
}  # fmt: skip


@pytest.mark.parametrize("name", OURS)
def test_a_metric_is_what_the_document_says(name: str) -> None:
    row, metric = ROWS[name], BY_NAME[name]
    assert metric.kind == row.kind
    assert set(metric.roles) == row.roles
    assert metric.source == COLLECTED[row.collected]
    assert metric.labels.keys() == row.labels.keys()
    for label, allowed in metric.labels.items():
        if label == "node_type":
            expected = NODE_TYPES | {OTHER}
        elif (name, label) in ELSEWHERE:
            expected = ELSEWHERE[name, label]
        else:
            expected = set(row.labels[label])
        assert set(allowed) == expected, label
        assert len(set(allowed)) == len(allowed)


def test_what_the_document_says_in_a_sentence() -> None:
    """So that ELSEWHERE doesn't become a second truth."""
    assert f"`operation` is one of {OPERATIONS}." in DOCUMENT
    assert "`code` is `none`, `step_failed` or `deadline_exceeded`" in DOCUMENT
    for name, label in (
        ("flowforge_claims_total", "result"),
        ("flowforge_step_phase_seconds", "phase"),
    ):
        assert all(value in ROWS[name].what for value in ELSEWHERE[name, label])


@pytest.mark.parametrize("name", OURS)
def test_a_name_has_its_unit(name: str) -> None:
    metric, unit = BY_NAME[name], ROWS[name].unit
    assert re.fullmatch(r"flowforge_[a-z]+(_[a-z]+)*", name)
    stem = name.removesuffix("_total")
    assert (metric.kind == "counter") == (stem != name)
    assert stem.endswith(UNITS.get(unit, ""))
    assert metric.kind != "histogram" or unit == "seconds"
    assert len(metric.help) > 5
    assert "\n" not in metric.help


def test_no_label_is_forbidden() -> None:
    labels = {label for metric in CATALOGUE for label in metric.labels}
    assert not labels & FORBIDDEN
    # A new label has to be thought about, so it has to be added here too.
    assert labels == {
        "kind", "state", "code", "reason", "node_type", "outcome", "phase", "step", "result",
        "command", "found", "dependency", "by", "end", "operation", "how", "table", "generation",
        "loop", "version", "role", "route", "method", "status",
    }  # fmt: skip


def test_the_buckets_are_those_of_the_document() -> None:
    said = re.search(
        r"the same for all durations: ([\d., ]+) ms, ([\d., ]+) and (\d+) sec", DOCUMENT
    )
    assert said
    small, large, last = said.groups()
    seconds = [float(n) / 1000 for n in small.split(", ")]
    seconds += [*(float(n) for n in large.split(", ")), float(last)]
    assert list(BUCKETS) == pytest.approx(seconds)
    assert max(RUN_BUCKETS) == 86_400
    for metric in CATALOGUE:
        whole_run = metric.name == "flowforge_run_duration_seconds"
        assert metric.buckets == (RUN_BUCKETS if whole_run else BUCKETS)
        assert len(metric.buckets) == 14
        assert list(metric.buckets) == sorted(set(metric.buckets))


# How many series


def test_the_sums_of_the_document_are_right() -> None:
    sums: dict[str, int] = {
        role: sum(row.series for row in ROWS.values() if role in row.roles) for role in ALL
    }
    assert all(number < MOST_SERIES for number in sums.values())
    for role, text in (
        ("api", "One API process"),
        ("orchestrator", "The orchestrator"),
        ("worker", "One worker"),
    ):
        assert f"| {text} | {sums[role]:,} |" in DOCUMENT
    api, orchestrator, worker = (sums[role] for role in ("api", "orchestrator", "worker"))
    both = sum(row.series for row in ROWS.values() if row.roles != {"api"})
    for text, number in (
        ("One engine with both roles", both),
        ("Development: API, orchestrator, 4 workers", api + orchestrator + 4 * worker),
        (
            "Two API processes, two orchestrators, 10 workers",
            2 * (api + orchestrator) + 10 * worker,
        ),
    ):
        assert f"| {text} | {number:,} |" in DOCUMENT


def reasons_for(code: FailureCode, *, repeatable: bool) -> set[FinalReason]:
    """Every reason that the core can give for good after this code."""
    if code is FailureCode.LEASE_LOST:
        return set()  # Such a step is repeated.
    policy = RetryPolicy(max_retries=1, on=tuple(FAILURE_RULES))
    possible = {why_not_retryable(p, code, repeatable=repeatable) for p in (None, policy)}
    if None in possible:  # It depends on the counters.
        possible |= {
            FinalReason.RETRIES_EXHAUSTED,
            FinalReason.TIME_EXHAUSTED,
            FinalReason.RUN_ALREADY_FAILED,
        }
    return {reason for reason in possible if reason}


def possible(metric: Metric, allowed: Mapping[str, tuple[str, ...]]) -> set[tuple[str, ...]]:
    """The combinations that can occur, in the order of the labels. Rather too many than too few."""
    contracts = {
        f"{t.name}@{t.version}": t.repeatable
        for name in BUILTIN_TYPES.names
        for t in BUILTIN_TYPES.versions(name).values()
    }
    kinds = [*contracts.items(), (OTHER, True), (OTHER, False)]
    match metric.name:
        case "flowforge_runs_finished_total":
            return {
                ("succeeded", "none"),
                ("cancelled", "none"),
                ("failed", "step_failed"),
                ("failed", "deadline_exceeded"),
            }
        case "flowforge_steps_failed_total":
            return {
                (kind, code.value, reason.value)
                for kind, repeatable in kinds
                for code in FailureCode
                for reason in reasons_for(code, repeatable=repeatable)
            }
        case "flowforge_step_retries_total":
            return {
                (kind, code.value)
                for kind, repeatable in kinds
                for code in FailureCode
                if is_retryable(code, repeatable=repeatable)
            }
        case "flowforge_http_request_seconds":
            # A method that a path doesn't have counts as an unknown path.
            return {
                (route, method, status)
                for route, method, status in product(*allowed.values())
                if route == OTHER or method in ROUTES[route]
            }
        case "flowforge_build_info":
            return {(*allowed["version"], "worker")}  # A process has one role.
    return set(product(*allowed.values()))


def series_of(metric: Metric) -> int:
    return len(metric.buckets) + 3 if metric.kind == "histogram" else 1


def most_series(name: str) -> int:
    metric = BY_NAME[name]
    values = Metrics("api" if "api" in metric.roles else "all", "1", ROUTES).values[name]
    return series_of(metric) * len(possible(metric, values))


@pytest.mark.parametrize("name", ROWS)
def test_the_document_says_how_many_series_there_are(name: str) -> None:
    assert ROWS[name].series == (1 if name in LIBRARY else most_series(name))


def test_the_limit_of_node_types() -> None:
    """Every connector of a later phase adds some. The document says how many there may be."""
    said = re.search(r"about (\d+) series to each worker.*?\*\*Limit: (\d+) types", DOCUMENT, re.S)
    assert said
    each, most = map(int, said.groups())
    of_types = sum(
        most_series(name)
        for name, metric in BY_NAME.items()
        if "node_type" in metric.labels and "worker" in metric.roles
    )
    # An engine with both roles has the most.
    engine = sum(row.series for row in ROWS.values() if row.roles != {"api"})
    of_one = of_types / (len(NODE_TYPES) + 1)  # And `other`.
    assert each == pytest.approx(of_one, abs=5)
    assert engine + (most - len(NODE_TYPES)) * of_one <= MOST_SERIES


PROCESSES = ("api", "all", "orchestrator", "worker")


def full(process: str) -> Metrics:
    """The registry of a process in which everything has happened that can happen."""
    metrics = Metrics(process, "1.2.3", ROUTES if process == "api" else ())  # type: ignore[arg-type]
    metrics.leading_since, metrics.is_leading = 0.0, lambda: True
    for name, metric in metrics.metrics.items():
        if name in ("flowforge_build_info", "flowforge_leader", "flowforge_snapshot_age_seconds"):
            continue  # The registry says them by itself.
        combinations = possible(metric, metrics.values[name])
        if metric.source == "event":
            for values in combinations:
                metrics.child(name, dict(zip(metric.labels, values, strict=True)))
            continue
        value = {value: 1.0 for (value,) in combinations} if metric.labels else 1.0
        if metric.source == "read":
            metrics.sources[name] = [lambda value=value: value]  # type: ignore[misc]
        else:
            metrics.snapshot[name] = value
    return metrics


@pytest.mark.parametrize("process", PROCESSES)
def test_a_process_stays_below_the_limit(process: str) -> None:
    metrics = full(process)
    text = metrics.text().decode()
    lines = [line for line in text.splitlines() if not line.startswith("#")]
    expected = sum(
        series_of(metric) * len(possible(metric, metrics.values[name]))
        for name, metric in metrics.metrics.items()
    )
    assert len(lines) == expected + len(LIBRARY), "something is missing in the answer"
    assert len(lines) <= MOST_SERIES, f"{process} can have {len(lines)} series"

    # Every label and value that anybody can read is in a list.
    names = set()
    for family in text_string_to_metric_families(text):
        name = f"{family.name}_total" if family.type == "counter" else family.name
        names.add(name)
        assert family.documentation
        for sample in family.samples:
            labels = {label: value for label, value in sample.labels.items() if label != "le"}
            if name in LIBRARY:
                assert not labels
            elif name == "flowforge_build_info":
                assert labels == {"version": "1.2.3", "role": process}
            else:
                assert labels.keys() == BY_NAME[name].labels.keys()
                assert all(v in metrics.values[name][label] for label, v in labels.items())
    assert names == metrics.metrics.keys() | set(LIBRARY)


@pytest.mark.parametrize("process", ["all", "orchestrator", "worker"])
def test_not_even_impossible_combinations_reach_the_limit(process: str) -> None:
    """Of an engine. In the API, each route with each method and status would be 7,000 series."""
    metrics = Metrics(process, "1")  # type: ignore[arg-type]
    most = len(LIBRARY) + sum(
        series_of(metric) * prod(map(len, metrics.values[name].values()))
        for name, metric in metrics.metrics.items()
    )
    assert most < MOST_SERIES
