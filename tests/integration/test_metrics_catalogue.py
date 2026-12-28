"""Do the numbers mean what docs/architecture/metrics-catalogue.md says?

Real processes do everything that FlowForge can do, and PostgreSQL knows what happened. Every metric
of the catalogue has a check here: either PostgreSQL has the same number, or it has to be plausible.
"""

# ruff: noqa: S608 - the queries are made of constants of this file only.

import asyncio
import re
import socket
import subprocess
import sys
import urllib.request
from collections import Counter, defaultdict
from collections.abc import AsyncIterator, Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

import pytest
from engines import Parts, Runs, chain, node, workflow
from helpers import key, published
from httpx import ASGITransport, AsyncClient
from measured import measured as measured_here
from nodes import Outside, call
from outages import Gate, OwnRedis
from processes import Cluster, Member
from prometheus_client.parser import text_string_to_metric_families

from flowforge_api.config import ApiSettings
from flowforge_api.main import create_app
from flowforge_engine.config import EngineSettings
from flowforge_engine.messages import StepMessage
from flowforge_shared import metrics
from flowforge_shared.metric_catalogue import CATALOGUE, LIBRARY, TABLES

if TYPE_CHECKING:
    from conftest import Stack

BY_NAME = {metric.name: metric for metric in CATALOGUE}
Labels = tuple[str, ...]  # The values, in the order of the catalogue.
Numbers = dict[Labels, float]

# In everything that somebody can enter, and never in a metric.
MARK = "zebra"
LATER: dict[str, Any] = {"max_retries": 3, "jitter": "none", "initial_delay_seconds": 600}
LATER["max_delay_seconds"] = 600
SOON: dict[str, Any] = {"max_retries": 1, "jitter": "none", "initial_delay_seconds": 1}


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def ask(port: int) -> str:
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/metrics", timeout=5) as answer:
        assert answer.status == 200
        return str(answer.read().decode())


@dataclass
class Watch:
    """Reads all processes again and again, and keeps the last answer of those that are gone."""

    processes: dict[str, tuple[str, int]] = field(default_factory=dict)  # Role and port.
    # Sample name and all labels, for each process.
    latest: dict[str, dict[tuple[str, Labels], float]] = field(default_factory=dict)
    highest: dict[tuple[str, str, Labels], float] = field(default_factory=dict)  # By role.
    seen: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))  # Metric: roles.
    texts: set[str] = field(default_factory=set)  # Every line, without its number.
    watching: asyncio.Task[None] | None = None
    # One at a time, so that an older answer never replaces a newer one.
    turn: asyncio.Lock = field(default_factory=asyncio.Lock)

    async def scrape(self, name: str) -> dict[tuple[str, Labels], float]:
        async with self.turn:
            role, port = self.processes[name]
            self.read(name, role, await asyncio.to_thread(ask, port))
            return self.latest[name]

    async def scrape_all(self) -> None:
        for name in list(self.processes):
            with suppress(OSError, KeyError):  # It has just stopped.
                await self.scrape(name)

    def read(self, name: str, role: str, text: str) -> None:
        """Nothing may be in an answer that the catalogue doesn't allow for this role."""
        numbers = {}
        for family in text_string_to_metric_families(text):
            metric = f"{family.name}_total" if family.type == "counter" else family.name
            if family.samples:
                self.seen[metric].add(role)
            for sample in family.samples:
                labels = dict(sample.labels)
                bucket = (labels.pop("le"),) if "le" in labels else ()
                if metric in LIBRARY:
                    assert not labels
                    order: tuple[str, ...] = ()
                else:
                    known = BY_NAME[metric]
                    assert role in known.roles, f"{metric} from {role}"
                    assert family.type == known.kind
                    assert labels.keys() == known.labels.keys(), metric
                    order = tuple(known.labels)
                    for label, value in labels.items():
                        allowed = known.labels[label]
                        assert not allowed or value in allowed, (metric, label, value)
                values = (*(labels[label] for label in order), *bucket)
                numbers[sample.name, values] = sample.value
                place = (role, sample.name, values)
                self.highest[place] = max(sample.value, self.highest.get(place, sample.value))
        assert len(numbers) <= 5_000
        self.latest[name] = numbers
        self.texts.update(line.rsplit(" ", 1)[0] for line in text.splitlines())

    @asynccontextmanager
    async def regularly(self) -> AsyncIterator[None]:
        async def again_and_again() -> None:
            while True:
                await self.scrape_all()
                await asyncio.sleep(0.2)

        self.watching = asyncio.create_task(again_and_again())
        try:
            yield
            assert not self.watching.done(), self.watching.exception()
        finally:
            self.watching.cancel()
            with suppress(asyncio.CancelledError):
                await self.watching

    def by(self, sample: str) -> Numbers:
        """The sum of all processes that ever were, without what never happened."""
        total: Counter[Labels] = Counter()
        for numbers in self.latest.values():
            for (name, labels), number in numbers.items():
                if name == sample:
                    total[labels] += number  # type: ignore[assignment]
        return {labels: number for labels, number in total.items() if number}

    def total(self, sample: str, *labels: str) -> float:
        found = self.by(sample)
        return found.get(labels, 0) if labels else sum(found.values())

    def peak(self, sample: str, *labels: str, role: str = "") -> float:
        """The highest number that any process ever had. Below 0: nobody had it."""
        return max(
            (
                number
                for (from_role, name, values), number in self.highest.items()
                if name == sample and values[: len(labels)] == labels and role in ("", from_role)
            ),
            default=-1,
        )

    async def until(self, condition: Callable[[], bool], what: str, seconds: float = 25) -> None:
        try:
            async with asyncio.timeout(seconds):
                while not condition():
                    assert self.watching
                    assert not self.watching.done(), self.watching.exception()
                    await asyncio.sleep(0.05)
        except TimeoutError:
            raise AssertionError(f"the metrics never showed: {what}") from None


# What PostgreSQL knows. Each query returns the labels and the number.

KINDS = """
    WITH kinds AS (
        SELECT runs.id AS run_id, node->>'id' AS node_id,
            CASE WHEN node->>'type' LIKE 'core.%'
                THEN (node->>'type') || '@' || (node->>'type_version') ELSE 'other' END AS kind
        FROM runs JOIN workflow_versions v
            ON (v.workflow_id, v.version) = (runs.workflow_id, runs.workflow_version)
        CROSS JOIN LATERAL json_array_elements(v.definition::json->'nodes') AS node
    )
"""
STEPS = f"{KINDS} SELECT {{}}, count(*) FROM steps JOIN kinds USING (run_id, node_id)"
ATTEMPTS = f"{KINDS} SELECT {{}}, count(*) FROM step_attempts JOIN kinds USING (run_id, node_id)"
# The orchestrator alone gives these codes.
LOST = """(outcome = 'lost' OR outcome = 'failed'
    AND error_code IN ('recovery_limit_exceeded', 'outcome_unknown'))"""
RUN_CODE = (
    """CASE WHEN state <> 'failed' THEN 'none' ELSE coalesce(error_code, 'step_failed') END"""
)

SAME_IN_POSTGRES: Mapping[str, str] = {
    "flowforge_runs_created_total": """
        SELECT CASE WHEN recovers_run_id IS NULL THEN 'new' ELSE 'recovery' END, count(*)
        FROM runs GROUP BY 1""",
    "flowforge_runs_started_total": "SELECT count(started_at) FROM runs",
    "flowforge_runs_finished_total": f"""
        SELECT state, {RUN_CODE}, count(*) FROM runs WHERE finished_at IS NOT NULL
        GROUP BY 1, 2""",
    "flowforge_run_queue_seconds": "SELECT count(started_at) FROM runs",
    "flowforge_run_duration_seconds": """
        SELECT state, count(*) FROM runs
        WHERE finished_at IS NOT NULL AND started_at IS NOT NULL GROUP BY 1""",
    "flowforge_recovery_runs_finished_total": """
        SELECT state, count(*) FROM runs
        WHERE finished_at IS NOT NULL AND recovers_run_id IS NOT NULL GROUP BY 1""",
    "flowforge_steps_finished_total": STEPS.format("kind, state")
    + " WHERE state IN ('succeeded', 'failed', 'skipped', 'cancelled', 'reused') GROUP BY 1, 2",
    "flowforge_steps_failed_total": ATTEMPTS.format("kind, error_code, final_reason")
    + " WHERE outcome = 'failed' GROUP BY 1, 2, 3",
    "flowforge_step_attempts_total": ATTEMPTS.format("kind, outcome")
    + " WHERE outcome IS NOT NULL GROUP BY 1, 2",
    "flowforge_step_retries_total": ATTEMPTS.format("kind, error_code")
    + " WHERE outcome = 'retry_scheduled' GROUP BY 1, 2",
    "flowforge_step_retries_due_total": """
        SELECT count(*) FROM run_events WHERE type = 'step_retry_due'""",
    "flowforge_retry_lag_seconds": """
        SELECT count(*) FROM run_events WHERE type = 'step_retry_due'""",
    "flowforge_retried_steps_total": STEPS.format("kind, state")
    + " WHERE retries > 0 AND state IN ('succeeded', 'failed') GROUP BY 1, 2",
    "flowforge_attempts_lost_total": ATTEMPTS.format("kind") + f" WHERE {LOST} GROUP BY 1",
    "flowforge_loss_detection_seconds": f"SELECT count(*) FROM step_attempts WHERE {LOST}",
}
# The same for the sum of a histogram: the seconds have to be right too, not only their number.
SECONDS_IN_POSTGRES: Mapping[str, str] = {
    "flowforge_run_queue_seconds": """
        SELECT coalesce(sum(extract(epoch FROM started_at - created_at)), 0)::float FROM runs""",
    "flowforge_run_duration_seconds": """
        SELECT state, sum(extract(epoch FROM finished_at - started_at))::float FROM runs
        WHERE finished_at IS NOT NULL AND started_at IS NOT NULL GROUP BY 1""",
    "flowforge_loss_detection_seconds": f"""
        SELECT coalesce(sum(extract(epoch FROM finished_at - lease_expires_at)), 0)::float
        FROM step_attempts WHERE {LOST}""",
}


async def differences(watch: Watch, runs: Runs) -> list[str]:
    found = []
    for name, query in SAME_IN_POSTGRES.items():
        rows = {tuple(labels): float(number) for *labels, number in await runs.rows(query)}
        saved = {labels: number for labels, number in rows.items() if number}
        histogram = BY_NAME[name].kind == "histogram"
        shown = watch.by(f"{name}_count" if histogram else name)
        if shown != saved:
            found.append(f"{name}: shown {shown}, saved {saved}")
    for name, query in SECONDS_IN_POSTGRES.items():
        number_of = watch.by(f"{name}_count")
        for *labels, seconds in await runs.rows(query):
            shown_seconds = watch.total(f"{name}_sum", *labels)
            # A few milliseconds each, if it isn't PostgreSQL that subtracts.
            if abs(shown_seconds - seconds) > 0.05 * number_of.get(tuple(labels), 1):
                found.append(f"{name}{labels}: shown {shown_seconds} s, saved {seconds} s")
    return found


async def agree(watch: Watch, runs: Runs) -> None:
    """What was committed a moment ago may not be counted yet."""
    async with asyncio.timeout(30):
        for _ in range(20):
            await watch.scrape_all()
            if not (found := await differences(watch, runs)):
                return
            await asyncio.sleep(0.1)
    raise AssertionError("\n".join(found))


# The others can't be compared exactly. Each has to have happened, from the right role.


def happened(name: str, *expected: Labels) -> Callable[[Watch], bool]:
    return lambda watch: all(watch.total(name, *labels) > 0 for labels in expected or ((),))


def between(
    low: float, high: float, name: str, *labels: str, role: str = ""
) -> Callable[[Watch], bool]:
    return lambda watch: low <= watch.peak(name, *labels, role=role) <= high


def measured(
    name: str, *values: Labels, mean: float = 1, roles: tuple[str, ...] = ()
) -> Callable[[Watch], bool]:
    """A histogram has these labels, and its mean is below so many seconds."""

    def check(watch: Watch) -> bool:
        numbers = [watch.total(f"{name}_count", *labels) for labels in values or ((),)]
        seconds, number = watch.total(f"{name}_sum"), watch.total(f"{name}_count")
        everybody = roles or BY_NAME[name].roles
        return (
            min(numbers) > 0
            and 0 < seconds / number < mean
            and all(watch.peak(f"{name}_count", role=role) > 0 for role in everybody)
        )

    return check


def all_of(*checks: Callable[[Watch], bool]) -> Callable[[Watch], bool]:
    return lambda watch: all(check(watch) for check in checks)


def pairs(name: str, first: str, second: str) -> Callable[[Watch], bool]:
    """The first number is never above the second in any answer that we still have."""
    return lambda watch: all(
        numbers[name, (first,)] <= numbers[name, (second,)]
        for numbers in watch.latest.values()
        if (name, (first,)) in numbers
    )


def each_role(name: str, low: float, high: float) -> Callable[[Watch], bool]:
    roles = BY_NAME[name].roles if name in BY_NAME else ("api", "orchestrator", "worker")
    return lambda watch: all(low <= watch.peak(name, role=role) <= high for role in roles)


def claims_add_up(watch: Watch) -> bool:
    accepted = watch.total("flowforge_claims_total", "accepted")
    # Each claim that was accepted has its place in the phases, and was saved or lost.
    saved = watch.total("flowforge_step_phase_seconds_count", "save")
    return accepted == watch.total("flowforge_step_phase_seconds_count", "claim") >= saved > 0


LOOPS = ("orchestrator", "recovery", "dispatcher", "worker")
YEAR_2026 = 1_767_225_600
PLACES = 3
EXECUTION = "flowforge_node_execution_seconds"
FAILED = "flowforge_messages_failed_total"
TRANSACTIONS = "flowforge_db_transaction_seconds_count"
STATEMENTS = "flowforge_db_statement_seconds"
OUTAGE = "flowforge_dependency_outage_seconds"
REPORTED = "flowforge_worker_heartbeat_age_seconds"
REQUESTS = "flowforge_http_request_seconds"

PLAUSIBLE: Mapping[str, Callable[[Watch], bool]] = {
    "flowforge_runs": all_of(
        between(1, 50, "flowforge_runs", "parked"), between(0, 50, "flowforge_runs", "running"),
        between(0, 50, "flowforge_runs", "pending"),
    ),
    "flowforge_runs_limit": between(77, 77, "flowforge_runs_limit"),
    "flowforge_oldest_pending_run_seconds": between(0, 120, "flowforge_oldest_pending_run_seconds"),
    "flowforge_workflow_versions_published_total": happened(
        "flowforge_workflow_versions_published_total"
    ),
    "flowforge_steps": all_of(
        between(1, 50, "flowforge_steps", "waiting"), between(0, 50, "flowforge_steps", "ready"),
        between(0, 50, "flowforge_steps", "running"),
    ),
    "flowforge_oldest_ready_step_seconds": between(0, 120, "flowforge_oldest_ready_step_seconds"),
    "flowforge_node_execution_seconds": all_of(
        measured("flowforge_node_execution_seconds", ("other", "succeeded"), ("other", "failed"),
                 ("other", "timeout"), ("core.merge@1", "succeeded")),
        # Without the time around it, which a handler that does nothing would show.
        lambda w: w.total(f"{EXECUTION}_sum", "core.merge@1", "succeeded") < 0.1,
    ),
    "flowforge_step_phase_seconds": all_of(
        measured("flowforge_step_phase_seconds", ("dispatch",), ("delivery",), ("local",),
                 ("claim",), ("load",), ("execute",), ("save",), mean=5),
        claims_add_up,
    ),
    # Nobody received the first messages, so they were sent again, and removed later.
    "flowforge_messages_sent_total": happened(
        "flowforge_messages_sent_total", ("first",), ("again",)
    ),
    "flowforge_messages_failed_total": lambda w: (
        sum(n for (step, _), n in w.by(FAILED).items() if step == "read") > 0
    ),
    "flowforge_messages_reclaimed_total": happened("flowforge_messages_reclaimed_total"),
    "flowforge_messages_expired_total": happened("flowforge_messages_expired_total"),
    "flowforge_claims_total": happened("flowforge_claims_total", *(
        (result,) for result in (
            "accepted", "declined", "duplicate", "outdated", "run_not_running", "unknown_step",
            "unknown_attempt", "step_not_ready",
        )
    )),
    "flowforge_stream_messages": pairs("flowforge_stream_messages", "pending", "all"),
    "flowforge_redis_command_seconds": measured(
        "flowforge_redis_command_seconds", ("send",), ("acknowledge",)
    ),
    "flowforge_reconciliations_total": happened(
        "flowforge_reconciliations_total", ("nothing",), ("no_group",)
    ),
    "flowforge_dependency_up": all_of(
        each_role("flowforge_dependency_up", 1, 1),
        lambda w: all(n == 1 for ((name, _), n) in w.latest["able"].items()
                      if name == "flowforge_dependency_up"),
    ),
    "flowforge_dependency_outage_seconds": all_of(
        happened("flowforge_dependency_outage_seconds_count", ("postgres",), ("redis",)),
        lambda w: 1 < w.latest["picky"][f"{OUTAGE}_sum", ("postgres",)] < 30,
    ),
    "flowforge_workers": all_of(
        between(1, 3, "flowforge_workers", "healthy"),
        between(1, 3, "flowforge_workers", "offline"),
        between(0, 3, "flowforge_workers", "starting"),
        between(0, 3, "flowforge_workers", "draining"),
    ),
    # A worker is offline after 0.6 seconds, but the orchestrator has to notice that first.
    REPORTED: between(0, 5, REPORTED),
    "flowforge_worker_places": between(PLACES, PLACES, "flowforge_worker_places"),
    "flowforge_worker_places_used": all_of(
        between(1, PLACES, "flowforge_worker_places_used", "step"),
        between(1, PLACES, "flowforge_worker_places_used", "abandoned"),
    ),
    "flowforge_worker_messages_received": between(0, PLACES, "flowforge_worker_messages_received"),
    "flowforge_handlers_abandoned_total": happened(
        "flowforge_handlers_abandoned_total", ("other",)
    ),
    "flowforge_worker_ends_total": happened("flowforge_worker_ends_total", ("silent",)),
    "flowforge_lease_renewals_total": happened(
        "flowforge_lease_renewals_total", ("renewed",), ("gone",)
    ),
    "flowforge_leases": all_of(
        between(0, 10, "flowforge_leases", "active"), between(0, 10, "flowforge_leases", "expired")
    ),
    "flowforge_db_pool_connections": all_of(
        pairs("flowforge_db_pool_connections", "used", "limit"),
        pairs("flowforge_db_pool_connections", "idle", "limit"),
        # One of the orchestrator is for the leadership, and in no pool.
        between(3, 3, "flowforge_db_pool_connections", "limit", role="orchestrator"),
        between(7, 7, "flowforge_db_pool_connections", "limit", role="worker"),
        between(15, 15, "flowforge_db_pool_connections", "limit", role="api"),
    ),
    "flowforge_db_checkout_seconds": measured("flowforge_db_checkout_seconds"),
    "flowforge_db_transaction_seconds": all_of(
        measured("flowforge_db_transaction_seconds", *(
            (operation, "committed") for operation in (
                "claim", "load", "save", "renew", "report", "search", "record", "start", "wake",
                "recover", "expire", "snapshot", "request",
            )
        )),
        lambda w: sum(n for (_, result), n in w.by(TRANSACTIONS).items()
                      if result == "failed") > 0,
    ),
    "flowforge_db_statement_seconds": all_of(
        measured(STATEMENTS, ("claim",), ("save",), ("search",), ("request",)),
        lambda w: w.total(f"{STATEMENTS}_count", "claim")
        >= w.total(TRANSACTIONS, "claim", "committed"),
    ),
    "flowforge_db_run_lock_wait_seconds": measured(
        "flowforge_db_run_lock_wait_seconds",
        ("claim",), ("save",), ("recover",), ("cancel",),
    ),
    "flowforge_db_run_lock_held_seconds": measured(
        "flowforge_db_run_lock_held_seconds",
        ("claim",), ("save",), ("recover",), ("cancel",),
    ),
    "flowforge_state_loads_total": happened(
        "flowforge_state_loads_total", ("remembered",), ("caught_up",), ("complete",)
    ),
    "flowforge_db_server_connections": all_of(
        between(100, 100, "flowforge_db_server_connections", "limit"),
        between(1, 100, "flowforge_db_server_connections", "active"),  # Itself.
        between(1, 100, "flowforge_db_server_connections", "idle"),
        between(0, 100, "flowforge_db_server_connections", "idle_in_transaction"),
    ),
    "flowforge_db_server_waiting": between(0, 20, "flowforge_db_server_waiting"),
    "flowforge_db_oldest_transaction_seconds": between(
        0, 60, "flowforge_db_oldest_transaction_seconds"
    ),
    "flowforge_db_deadlocks_total": between(0, 0, "flowforge_db_deadlocks_total"),
    "flowforge_db_rollbacks_total": between(1, 10**6, "flowforge_db_rollbacks_total"),
    "flowforge_db_size_bytes": all_of(
        between(8192, 10**9, "flowforge_db_size_bytes", "runs"),
        between(8192, 10**9, "flowforge_db_size_bytes", "steps"),
        lambda w: len(w.by("flowforge_db_size_bytes")) == len(TABLES),
    ),
    "flowforge_steps_overdue": between(0, 50, "flowforge_steps_overdue"),
    "flowforge_oldest_overdue_step_seconds": between(
        0, 60, "flowforge_oldest_overdue_step_seconds"
    ),
    "flowforge_failures_open": between(1, 50, "flowforge_failures_open"),
    "flowforge_process_threads": each_role("flowforge_process_threads", 2, 100),
    "flowforge_event_loop_delay_seconds": measured("flowforge_event_loop_delay_seconds", mean=0.5),
    "flowforge_gc_pause_seconds": measured("flowforge_gc_pause_seconds", mean=0.5),
    "flowforge_loop_pass_seconds": measured(
        "flowforge_loop_pass_seconds", *((loop,) for loop in LOOPS), mean=3
    ),
    "flowforge_loop_last_success_seconds": all_of(*(
        between(YEAR_2026, 2 * YEAR_2026, "flowforge_loop_last_success_seconds", loop)
        for loop in LOOPS
    )),
    "flowforge_snapshot_age_seconds": between(0, 20, "flowforge_snapshot_age_seconds"),
    "flowforge_leader": between(1, 1, "flowforge_leader"),
    "flowforge_build_info": all_of(
        each_role("flowforge_build_info", 1, 1),
        lambda w: {role for (_, role) in w.by("flowforge_build_info")}
        == {"api", "orchestrator", "worker"},
    ),
    "flowforge_http_request_seconds": all_of(
        lambda w: any(r.endswith("/workflows/{workflow_id}/publish") and (m, s) == ("POST", "2xx")
                      for r, m, s in w.by(f"{REQUESTS}_count")),
        lambda w: any(r.endswith("/runs/{run_id}") and (m, s) == ("GET", "4xx")
                      for r, m, s in w.by(f"{REQUESTS}_count")),
        happened(f"{REQUESTS}_count", ("other", "GET", "4xx")),
        measured("flowforge_http_request_seconds"),
    ),
    "flowforge_http_requests_in_progress": between(0, 50, "flowforge_http_requests_in_progress"),
    "process_cpu_seconds_total": each_role("process_cpu_seconds_total", 0.1, 1000),
    "process_resident_memory_bytes": each_role("process_resident_memory_bytes", 10**7, 10**9),
    "process_open_fds": each_role("process_open_fds", 5, 500),
    "process_start_time_seconds": each_role("process_start_time_seconds", YEAR_2026, 2 * YEAR_2026),
}  # fmt: skip


def test_every_metric_has_a_check() -> None:
    assert len(BY_NAME) + len(LIBRARY) == 72
    assert not SAME_IN_POSTGRES.keys() & PLAUSIBLE.keys()
    assert SAME_IN_POSTGRES.keys() | PLAUSIBLE.keys() == BY_NAME.keys() | set(LIBRARY)
    assert SECONDS_IN_POSTGRES.keys() <= SAME_IN_POSTGRES.keys()


# The processes


@pytest.fixture
def api_port(stack: "Stack", monkeypatch: pytest.MonkeyPatch) -> int:
    """Before `runs`, so that the API in this process measures too."""
    port = free_port()
    monkeypatch.setitem(stack.environment, "METRICS_PORT", str(port))
    return port


@dataclass
class Fleet:
    cluster: Cluster
    watch: Watch
    shared: dict[str, str]

    async def orchestrator(self, name: str, **settings: str) -> Member:
        return await self._begin("orchestrator", name, settings)

    async def worker(self, name: str, **settings: str) -> Member:
        return await self._begin("worker", name, settings)

    async def _begin(self, role: str, name: str, settings: dict[str, str]) -> Member:
        port = free_port()
        settings = {**self.shared, "METRICS_PORT": str(port), **settings}
        # The name of a worker is no label either.
        method = self.cluster.orchestrator if role == "orchestrator" else self.cluster.worker
        member = await method(name, **settings, ENGINE_WORKER_NAME=f"{MARK}-{name}")
        self.watch.processes[name] = (role, port)
        await self.watch.scrape(name)
        return member

    async def kill(self, member: Member) -> None:
        """Only when nothing happens there, so that the last answer has everything."""
        await self.watch.scrape(member.name)
        async with self.watch.turn:
            del self.watch.processes[member.name]
        await member.kill()


def one(*starts: str, kind: str = "call", more: Mapping[str, Any] | None = None, seconds: float = 0,
        **retry: Any) -> dict[str, Any]:  # fmt: skip
    failing = call(f"{MARK}-call", *starts, kind=kind, seconds=seconds, **retry)
    return named(workflow(failing, edges=[f"start {MARK}-call"], **(more or {})))


def named(body: dict[str, Any]) -> dict[str, Any]:
    nodes = [described | {"name": f"{MARK} {described['name']}"} for described in body["nodes"]]
    return body | {"name": f"{MARK} workflow", "nodes": nodes}


def branches() -> dict[str, Any]:
    """Each of the built-in types, and one branch that isn't taken."""
    constant = node("constant", "constant", value=f"{MARK}-output")
    chosen = node("chosen", "map_fields", fields={"new": f"{MARK}-field"})
    condition = node("condition", "condition", field="new", operator="exists")
    body = workflow(
        constant, chosen, condition, node("yes"), node("no"), node("both", "merge"),
        edges=[
            "start constant", "start chosen", "chosen condition", "condition:true yes",
            "condition:false no", "constant both", "yes both",
        ],
    )  # fmt: skip
    return named(body)


@pytest.mark.usefixtures("nothing_remains", "retries_enabled")
async def test_every_number_is_right(  # noqa: PLR0913, PLR0915, PLR0917 - one story, from the start to the end
    api_port: int,
    cluster: Cluster,
    runs: Runs,
    outside: Outside,
    own_redis: OwnRedis,
    postgres_gate: Gate,
    engine_settings: EngineSettings,
) -> None:
    ((published_before,),) = await runs.rows("SELECT count(*) FROM workflow_versions")
    watch = Watch({"api": ("api", api_port)})
    fleet = Fleet(
        cluster,
        watch,
        {
            "REDIS_PORT": str(own_redis.port),
            "ENGINE_CONCURRENCY": str(PLACES),
            "ENGINE_MAX_ACTIVE_RUNS": "77",
        },
    )
    stream, redis = engine_settings.engine_stream, own_redis.client
    run_input = {f"{MARK}-field": f"{MARK}-input"}
    submit = partial(runs.submit, run_input=run_input)
    count = watch.total

    async def is_state(run_id: str, *states: str) -> bool:
        return (await runs.read(run_id))["state"] in states

    async with watch.regularly():
        # Before anybody could begin it. The second request with the same key creates nothing.
        first_workflow = await published(runs.api, branches())
        repeated = key(f"{MARK}-idempotency-key")
        path = f"/workflows/{first_workflow}/runs"
        answers = [
            await runs.api.post(path, json={"input": run_input}, headers=repeated) for _ in "12"
        ]
        assert [answer.status_code for answer in answers] == [201, 200]
        everything = answers[0].json()["id"]

        # Two orchestrators and no worker: the message is sent again, and the first one expires.
        leader = await fleet.orchestrator("first")
        await fleet.orchestrator("second")
        await watch.until(lambda: count("flowforge_leader") == 1, "an active orchestrator")
        await watch.until(
            lambda: count("flowforge_messages_expired_total") > 0, "an expired message"
        )
        standby = watch.latest["second"]
        snapshots = {metric.name for metric in CATALOGUE if metric.source == "snapshot"}
        assert not {name for name, _ in standby} & snapshots, "a standby has a state"
        assert standby["flowforge_leader", ()] == 0

        # A worker executes the first run, and disappears in the middle of two steps. One of them
        # may be repeated. The other had a retry already, and may have done something.
        victim = await fleet.worker(
            "victim", ENGINE_STEP_TIMEOUT_SECONDS="60", ENGINE_CONCURRENCY="2"
        )
        assert await runs.finish(everything) == "succeeded"
        lost = await submit(one("hang"))
        unknown = await submit(one("rate_limited", "hang", kind="charge", **SOON))
        await runs.wait_for_step(lost, f"{MARK}-call", "running")

        async def is_second_start() -> bool:
            return outside.of(unknown, f"{MARK}-call") == 2

        await runs.wait(is_second_start)  # From now on, the victim has no place left.
        # One that doesn't know a node, while another one does. Its PostgreSQL will be away later.
        short = {"ENGINE_STEP_TIMEOUT_SECONDS": "2"}
        await fleet.worker(
            "picky", WITHOUT_PASS_THROUGH="yes", POSTGRES_PORT=str(postgres_gate.port), **short
        )
        passing = await submit(
            named(workflow(node("pass"), node("on"), edges=["start pass", "pass on"]))
        )
        await watch.until(lambda: count("flowforge_claims_total", "declined") > 0, "a refusal")
        await fleet.kill(victim)
        await fleet.worker("able", **short)
        assert await runs.finish(lost) == "succeeded"
        assert await runs.finish(unknown) == "failed"
        assert await runs.finish(passing) == "succeeded"

        # Everything else that can become of a step or a run.
        with_deadline = {"limits": {"deadline_seconds": 1}}
        bodies = {
            "refused": one("authentication_failed"),
            "again": one("service_failed", **SOON),
            "exhausted": one("service_failed", "service_failed", **SOON),
            "broken": one("break"),
            "too slow": one("hang"),
            "expired": one("service_failed", more=with_deadline, **LATER),
            "not wanted": one(seconds=5),
            "waiting": one("service_failed", "service_failed", **LATER),
        }
        ids = {name: await submit(body) for name, body in bodies.items()}
        ids["no input"] = await runs.submit(branches())  # Without the field that a node needs.
        await runs.wait_for_step(ids["not wanted"], f"{MARK}-call", "running")
        assert (await runs.api.post(f"/runs/{ids['not wanted']}/cancel")).status_code == 200
        expected = {name: "failed" for name in ids} | {
            "again": "succeeded",
            "not wanted": "cancelled",
        }
        del expected["waiting"]
        for name, state in expected.items():
            assert await runs.finish(ids[name]) == state, name
        response = await runs.api.post(f"/runs/{ids['refused']}/recovery", json={"confirm": []})
        assert response.status_code == 201, response.text
        assert await runs.finish(response.json()["id"]) == "succeeded"
        await watch.until(
            lambda: count("flowforge_lease_renewals_total", "gone") > 0, "a lease that is gone"
        )

        # Messages that nobody should have sent. The step waits after its second attempt.
        waiting, name = ids["waiting"], f"{MARK}-call"
        await runs.wait_for_step(waiting, name, "waiting")
        await runs.rows(
            "UPDATE steps SET retry_at = now() WHERE state = 'waiting' AND run_id = :id",
            id=UUID(waiting),
        )

        async def waits_again() -> bool:
            return (await runs.steps(waiting))[name] == ("waiting", 2)

        await runs.wait(waits_again)
        claims = "flowforge_claims_total"
        for run_id, step, attempt, result in (
            (waiting, name, 1, "outdated"),
            (waiting, name, 2, "duplicate"),
            (waiting, name, 3, "step_not_ready"),
            (waiting, name, 9, "unknown_attempt"),
            (waiting, f"{MARK}-nowhere", 1, "unknown_step"),
            (everything, "yes", 1, "run_not_running"),
        ):
            before = count(claims, result)
            message = StepMessage(run_id=UUID(run_id), node_id=step, attempt=attempt)
            await redis.xadd(stream, message.encode())  # type: ignore[arg-type]
            await watch.until(lambda b=before, r=result: count(claims, r) > b, result)  # type: ignore[misc]
        await agree(watch, runs)

        # Another orchestrator takes over. Now everything stands still, so that the state that it
        # reports first can be compared with PostgreSQL too.
        await fleet.kill(leader)
        await watch.until(
            lambda: watch.latest["second"].get(("flowforge_leader", ())) == 1, "a new leader"
        )
        await watch.until(  # The failures are the last part of a snapshot.
            lambda: ("flowforge_failures_open", ()) in watch.latest["second"], "its first state"
        )
        second = watch.latest["second"]
        ((failures,),) = await runs.rows(
            "SELECT count(*) FROM runs WHERE state = 'failed' "
            "AND NOT EXISTS (SELECT 1 FROM run_reviews WHERE run_id = runs.id)"
        )
        assert {
            what: second.get(what)
            for what in (
                ("flowforge_runs", ("parked",)),
                ("flowforge_runs", ("running",)),
                ("flowforge_runs", ("pending",)),
                ("flowforge_steps", ("waiting",)),
                ("flowforge_steps", ("ready",)),
                ("flowforge_steps", ("running",)),
                ("flowforge_workers", ("healthy",)),
                ("flowforge_failures_open", ()),
                ("flowforge_leases", ("active",)),
                ("flowforge_leases", ("expired",)),
                ("flowforge_steps_overdue", ()),
                ("flowforge_oldest_pending_run_seconds", ()),
            )
        } == {
            ("flowforge_runs", ("parked",)): 1,
            ("flowforge_runs", ("running",)): 0,
            ("flowforge_runs", ("pending",)): 0,
            ("flowforge_steps", ("waiting",)): 1,
            ("flowforge_steps", ("ready",)): 0,
            ("flowforge_steps", ("running",)): 0,
            ("flowforge_workers", ("healthy",)): 2,
            ("flowforge_failures_open", ()): failures,
            ("flowforge_leases", ("active",)): 0,
            ("flowforge_leases", ("expired",)): 0,
            ("flowforge_steps_overdue", ()): 0,
            ("flowforge_oldest_pending_run_seconds", ()): 0,
        }

        # PostgreSQL is away for one worker. It still answers, and says so.
        postgres_gate.close()
        await watch.until(
            lambda: watch.latest["picky"].get(("flowforge_dependency_up", ("postgres",))) == 0,
            "that PostgreSQL is away",
        )
        await asyncio.sleep(1)
        assert await watch.scrape("picky")
        postgres_gate.open()
        await watch.until(
            lambda: watch.latest["picky"].get(("flowforge_dependency_up", ("postgres",))) == 1,
            "that PostgreSQL is back",
        )

        # Redis loses its group, and then everything. Many people read the numbers meanwhile.
        await redis.xgroup_destroy(stream, "workers")
        reconciled = "flowforge_reconciliations_total"
        await watch.until(lambda: count(reconciled, "no_group") > 0, "a missing group")
        nothing = count(reconciled, "nothing")
        ids_during = [await submit(branches()) for _ in range(5)]
        ports = [port for role, port in watch.processes.values() if role != "api"]
        with ThreadPoolExecutor(20) as readers:
            texts = [readers.submit(ask, ports[number % len(ports)]) for number in range(200)]
            await asyncio.to_thread(own_redis.stop)
            for text in texts:
                assert "flowforge_build_info" in await asyncio.wrap_future(text)
        await watch.until(
            lambda: watch.latest["second"].get(("flowforge_dependency_up", ("redis",))) == 0,
            "that Redis is away",
        )
        await asyncio.to_thread(own_redis.start)
        await watch.until(lambda: count(reconciled, "nothing") > nothing, "a new stream")
        for run_id in ids_during:
            assert await runs.finish(run_id) == "succeeded"

        # The API ends the last one, and answers a few questions that make no sense.
        assert (await runs.api.post(f"/runs/{waiting}/cancel")).status_code == 200
        assert await runs.finish(waiting) == "cancelled"
        for strange in (f"/runs/{uuid4()}", f"/{MARK}/{uuid4()}"):
            assert (await runs.api.get(strange)).status_code == 404
        assert (await runs.api.get("/ready")).status_code == 200
        await agree(watch, runs)

    ((published_now,),) = await runs.rows("SELECT count(*) FROM workflow_versions")
    published_metric = "flowforge_workflow_versions_published_total"
    assert count(published_metric) == published_now - published_before
    problems = [name for name, check in PLAUSIBLE.items() if not check(watch)]
    assert not problems, {
        name: {
            k: v
            for k, v in watch.highest.items()
            if k[1].startswith(name) and "_bucket" not in k[1]
        }
        for name in problems
    }
    for name in BY_NAME.keys() | set(LIBRARY):
        roles = BY_NAME[name].roles if name in BY_NAME else ("api", "orchestrator", "worker")
        # The API never lost a server here.
        assert watch.seen[name] | ({"api"} if name == OUTAGE else set()) == set(roles), name

    # Nothing that identifies a run or that somebody has entered.
    secrets = [
        MARK,
        "The service said no",
        "private",
        engine_settings.postgres_password.get_secret_value(),
    ]
    secrets += [str(id_) for table in ("runs", "workers", "workflows")
                for (id_,) in await runs.rows(f"SELECT id FROM {table}")]  # fmt: skip
    everything_said = "\n".join(watch.texts)
    assert [secret for secret in secrets if secret in everything_said] == []
    assert not re.search(r"[0-9a-f]{8}-[0-9a-f]{4}-", everything_said), "something like an ID"


def listening(process: int) -> int:
    """How many ports a process has opened."""
    sockets = set()
    for descriptor in Path(f"/proc/{process}/fd").iterdir():
        with suppress(FileNotFoundError):
            sockets.add(str(descriptor.readlink()).removeprefix("socket:[").removesuffix("]"))
    tables = [Path(f"/proc/{process}/net/{table}") for table in ("tcp", "tcp6")]
    lines = [
        line.split()
        for table in tables
        if table.exists()  # Not every machine has IPv6.
        for line in table.read_text().splitlines()[1:]
    ]
    return sum(fields[3] == "0A" and fields[9] in sockets for fields in lines)


@pytest.mark.usefixtures("nothing_remains")
async def test_a_message_that_waits_for_the_worker_is_seen(
    runs: Runs, engine_settings: EngineSettings
) -> None:
    settings = engine_settings.model_copy(update={"engine_concurrency": 2})
    with measured_here() as numbers:
        parts = Parts(runs.database, settings)
        for _ in range(2):  # Two runs, because steps of the same one are claimed together.
            await runs.submit(chain(1))
            await parts.orchestrator.start_next_run()
        while await parts.dispatcher.work():
            pass
        seen: list[dict[Labels, float]] = []
        while len(seen) < 3:  # Both are received, and then one after the other is claimed.
            if await parts.worker.work():
                seen.append(numbers["worker_messages_received"])
        assert seen == [{(): 2}, {(): 1}, {}]
        await parts.worker.finish(5)
    await parts.close()


async def test_the_api_measures_an_outage(settings: ApiSettings, postgres_gate: Gate) -> None:
    port = free_port()
    changes = {"postgres_port": postgres_gate.port, "metrics_port": port}
    app = create_app(settings.model_copy(update=changes))

    async def seen() -> tuple[float, float]:
        found = {
            (sample.name, sample.labels.get("dependency")): sample.value
            for family in text_string_to_metric_families(await asyncio.to_thread(ask, port))
            for sample in family.samples
        }
        names = ("flowforge_dependency_up", "flowforge_dependency_outage_seconds_count")
        up, outages = (found.get((name, "postgres"), 0) for name in names)
        return up, outages

    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test/api/v1") as http,
    ):
        assert (await http.get("/runs")).status_code == 200
        assert await seen() == (1, 0)
        postgres_gate.close()
        for _ in range(2):
            assert (await http.get("/runs")).status_code == 503
        assert await seen() == (0, 0)
        postgres_gate.open()
        assert (await http.get("/runs")).status_code == 200
        assert await seen() == (1, 1)


async def test_without_a_port_nothing_is_there(cluster: Cluster, runs: Runs) -> None:
    members = [await cluster.orchestrator(), await cluster.worker("worker")]
    measuring = await cluster.worker("measuring", METRICS_PORT=str(free_port()))
    assert (
        await runs.finish(await runs.submit(workflow(node("a"), edges=["start a"]))) == "succeeded"
    )
    assert not metrics.is_on(), "the API of this process"
    assert [listening(member.process.pid) for member in members] == [0, 0]
    assert listening(measuring.process.pid) == 1  # So this would have seen one.
    code = (
        "import sys, flowforge_api.main, flowforge_engine.main;"
        "sys.exit('prometheus_client' in sys.modules)"
    )
    await asyncio.to_thread(subprocess.run, [sys.executable, "-c", code], check=True)
