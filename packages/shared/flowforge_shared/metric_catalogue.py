"""Every metric that FlowForge has: docs/architecture/metrics-catalogue.md, as data.

A label has a fixed list of values. That keeps the number of series small, and makes it impossible
that an ID, a name or a message of somebody ever becomes one.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Literal

from flowforge_core.builtin import BUILTIN_TYPES
from flowforge_core.failures import FailureCode
from flowforge_core.retries import FinalReason

Role = Literal["api", "orchestrator", "worker"]
API: Role = "api"
ORCHESTRATOR: Role = "orchestrator"
WORKER: Role = "worker"
ENGINE = (ORCHESTRATOR, WORKER)
ALL = (API, *ENGINE)

# Whatever isn't in a list that allows it becomes this.
OTHER = "other"

# Seconds. The same for all durations, except those of whole runs.
BUCKETS = (0.001, 0.0025, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0)
RUN_BUCKETS = (0.05, 0.1, 0.5, 1, 5, 15, 60, 300, 900, 3600, 10_800, 21_600, 43_200, 86_400)

NODE_TYPES = (
    *(
        f"{name}@{version}"
        for name in BUILTIN_TYPES.names
        for version in BUILTIN_TYPES.versions(name)
    ),
    OTHER,
)
CODES = tuple(code.value for code in FailureCode)
REASONS = tuple(reason.value for reason in FinalReason)
OPERATIONS = (
    "claim",
    "load",
    "save",
    "renew",
    "report",
    "search",
    "record",
    "start",
    "wake",
    "recover",
    "expire",
    "snapshot",
    "request",
)
LOCKING = ("claim", "save", "recover", "wake", "cancel")
DEPENDENCIES = ("postgres", "redis")
LOOPS = ("orchestrator", "recovery", "dispatcher", "worker")
TABLES = (
    "alembic_version",
    "audit_log",
    "credentials",
    "run_events",
    "run_reviews",
    "runs",
    "schedule_occurrences",
    "schedules",
    "step_attempts",
    "step_outputs",
    "steps",
    "user_sessions",
    "users",
    "webhooks",
    "workers",
    "workflow_versions",
    "workflows",
)
METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE", OTHER)


@dataclass(frozen=True)
class Metric:
    name: str
    kind: Literal["counter", "gauge", "histogram"]
    help: str
    roles: tuple[Role, ...]
    labels: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    # event: counted when it happens. read: asked for by each scrape. snapshot: collected from
    # PostgreSQL by the active orchestrator, and gone when it isn't active any more.
    source: Literal["event", "read", "snapshot"] = "event"
    buckets: tuple[float, ...] = BUCKETS


CATALOGUE = (
    # Runs
    Metric(
        "flowforge_runs_created_total",
        "counter",
        "Runs that were accepted",
        (API,),
        {"kind": ("new", "recovery")},
    ),
    Metric("flowforge_runs_started_total", "counter", "Runs that began", (ORCHESTRATOR,)),
    Metric(
        "flowforge_runs_finished_total",
        "counter",
        "Runs that ended",
        ALL,
        {
            "state": ("succeeded", "failed", "cancelled"),
            "code": ("none", "step_failed", "deadline_exceeded"),
        },
    ),
    Metric(
        "flowforge_runs",
        "gauge",
        "Runs that haven't ended",
        (ORCHESTRATOR,),
        {"state": ("pending", "running", "parked")},
        "snapshot",
    ),
    Metric(
        "flowforge_runs_limit",
        "gauge",
        "Runs that may be in progress at the same time",
        (ORCHESTRATOR,),
        source="read",
    ),
    Metric(
        "flowforge_oldest_pending_run_seconds",
        "gauge",
        "Age of the oldest run that hasn't started, 0 without one",
        (ORCHESTRATOR,),
        source="snapshot",
    ),
    Metric(
        "flowforge_run_queue_seconds",
        "histogram",
        "From creating a run to its start",
        (ORCHESTRATOR,),
    ),
    Metric(
        "flowforge_run_duration_seconds",
        "histogram",
        "From the start of a run to its end, including waiting for retries",
        ALL,
        {"state": ("succeeded", "failed", "cancelled")},
        buckets=RUN_BUCKETS,
    ),
    Metric("flowforge_workflow_versions_published_total", "counter", "Published versions", (API,)),
    # Steps
    Metric(
        "flowforge_steps",
        "gauge",
        "Steps that are in progress or could be",
        (ORCHESTRATOR,),
        {"state": ("ready", "running", "waiting")},
        "snapshot",
    ),
    Metric(
        "flowforge_oldest_ready_step_seconds",
        "gauge",
        "Since when the oldest ready step could have been claimed, 0 without one",
        (ORCHESTRATOR,),
        source="snapshot",
    ),
    Metric(
        "flowforge_steps_finished_total",
        "counter",
        "Steps that ended",
        ALL,
        {
            "node_type": NODE_TYPES,
            "state": ("succeeded", "failed", "skipped", "cancelled", "reused"),
        },
    ),
    Metric(
        "flowforge_steps_failed_total",
        "counter",
        "Steps that failed for good",
        ENGINE,
        {"node_type": NODE_TYPES, "code": CODES, "reason": REASONS},
    ),
    Metric(
        "flowforge_step_attempts_total",
        "counter",
        "Attempts that ended",
        ALL,
        {
            "node_type": NODE_TYPES,
            "outcome": ("succeeded", "failed", "retry_scheduled", "lost", "cancelled"),
        },
    ),
    Metric(
        "flowforge_node_execution_seconds",
        "histogram",
        "Only the handler of the node, without FlowForge around it",
        (WORKER,),
        {"node_type": NODE_TYPES, "outcome": ("succeeded", "failed", "timeout")},
    ),
    Metric(
        "flowforge_step_phase_seconds",
        "histogram",
        "Where the time of a step goes",
        ENGINE,
        {"phase": ("dispatch", "delivery", "local", "claim", "load", "execute", "save")},
    ),
    # Delivery through Redis
    Metric(
        "flowforge_messages_sent_total",
        "counter",
        "Messages for the stream",
        (ORCHESTRATOR,),
        {"kind": ("first", "again")},
    ),
    Metric(
        "flowforge_messages_failed_total",
        "counter",
        "Messages that couldn't be sent, read or acknowledged",
        ENGINE,
        {
            "step": ("send", "read", "acknowledge", "signal"),
            "reason": ("unavailable", "refused", "missing"),
        },
    ),
    Metric(
        "flowforge_messages_reclaimed_total",
        "counter",
        "Taken over from a worker that neither used nor refused them",
        (WORKER,),
    ),
    Metric(
        "flowforge_messages_expired_total",
        "counter",
        "Removed because of their age",
        (ORCHESTRATOR,),
    ),
    Metric(
        "flowforge_claims_total",
        "counter",
        "What became of the messages",
        (WORKER,),
        {
            "result": (
                "accepted",
                "declined",
                "duplicate",
                "outdated",
                "run_not_running",
                "unknown_step",
                "unknown_attempt",
                "step_not_ready",
            )
        },
    ),
    Metric(
        "flowforge_stream_messages",
        "gauge",
        "Messages in the stream, and those received but not acknowledged",
        (ORCHESTRATOR,),
        {"state": ("all", "pending")},
        "snapshot",
    ),
    Metric(
        "flowforge_redis_command_seconds",
        "histogram",
        "Sending a batch, acknowledging one message",
        ENGINE,
        {"command": ("send", "acknowledge")},
    ),
    Metric(
        "flowforge_reconciliations_total",
        "counter",
        "The stream or its group was missing and was created again",
        (ORCHESTRATOR,),
        {"found": ("nothing", "no_group")},
    ),
    Metric(
        "flowforge_dependency_up",
        "gauge",
        "1 if the last use worked",
        ALL,
        {"dependency": DEPENDENCIES},
    ),
    Metric(
        "flowforge_dependency_outage_seconds",
        "histogram",
        "How long an outage lasted, noted at its end",
        ALL,
        {"dependency": DEPENDENCIES},
    ),
    # Workers
    Metric(
        "flowforge_workers",
        "gauge",
        "Workers in the registry",
        (ORCHESTRATOR,),
        {"state": ("starting", "healthy", "draining", "offline")},
        "snapshot",
    ),
    Metric(
        "flowforge_worker_heartbeat_age_seconds",
        "gauge",
        "The oldest report of a worker that isn't offline, 0 without one",
        (ORCHESTRATOR,),
        source="snapshot",
    ),
    Metric(
        "flowforge_worker_places",
        "gauge",
        "Steps that this worker may execute at the same time",
        (WORKER,),
        source="read",
    ),
    Metric(
        "flowforge_worker_places_used",
        "gauge",
        "Places with a step, and places that an abandoned handler still holds",
        (WORKER,),
        {"by": ("step", "abandoned")},
        "read",
    ),
    Metric(
        "flowforge_worker_messages_received",
        "gauge",
        "Received, and still waiting for this worker",
        (WORKER,),
        source="read",
    ),
    Metric(
        "flowforge_handlers_abandoned_total",
        "counter",
        "Handlers that went on after their time",
        (WORKER,),
        {"node_type": NODE_TYPES},
    ),
    Metric(
        "flowforge_worker_ends_total",
        "counter",
        "How workers went away",
        ENGINE,
        {"end": ("stopped", "silent", "stuck")},
    ),
    Metric(
        "flowforge_lease_renewals_total",
        "counter",
        "Extensions of leases",
        (WORKER,),
        {"result": ("renewed", "gone", "failed")},
    ),
    Metric(
        "flowforge_leases",
        "gauge",
        "Open attempts whose lease is valid, or over",
        (ORCHESTRATOR,),
        {"state": ("active", "expired")},
        "snapshot",
    ),
    Metric(
        "flowforge_attempts_lost_total",
        "counter",
        "Attempts whose worker disappeared",
        (ORCHESTRATOR,),
        {"node_type": NODE_TYPES},
    ),
    Metric(
        "flowforge_loss_detection_seconds",
        "histogram",
        "From the end of the lease until the loss was saved",
        (ORCHESTRATOR,),
    ),
    # PostgreSQL
    Metric(
        "flowforge_db_pool_connections",
        "gauge",
        "Connections of this process",
        ALL,
        {"state": ("used", "idle", "limit")},
        "read",
    ),
    Metric(
        "flowforge_db_checkout_seconds",
        "histogram",
        "Waiting for a free connection of the pool",
        ALL,
    ),
    Metric(
        "flowforge_db_transaction_seconds",
        "histogram",
        "From the first statement to the end",
        ALL,
        {"operation": OPERATIONS, "result": ("committed", "failed")},
    ),
    Metric(
        "flowforge_db_statement_seconds", "histogram", "Statements", ALL, {"operation": OPERATIONS}
    ),
    Metric(
        "flowforge_db_run_lock_wait_seconds",
        "histogram",
        "Waiting for the lock on a run",
        ALL,
        {"operation": LOCKING},
    ),
    Metric(
        "flowforge_db_run_lock_held_seconds",
        "histogram",
        "From getting the lock on a run to the commit",
        ALL,
        {"operation": LOCKING},
    ),
    Metric(
        "flowforge_state_loads_total",
        "counter",
        "How a process got the state of a run",
        ENGINE,
        {"how": ("remembered", "caught_up", "complete")},
    ),
    Metric(
        "flowforge_db_server_connections",
        "gauge",
        "Connections to the server, and its limit",
        (ORCHESTRATOR,),
        {"state": ("active", "idle", "idle_in_transaction", "limit")},
        "snapshot",
    ),
    Metric(
        "flowforge_db_server_waiting",
        "gauge",
        "Connections that wait for a lock",
        (ORCHESTRATOR,),
        source="snapshot",
    ),
    Metric(
        "flowforge_db_oldest_transaction_seconds",
        "gauge",
        "Age of the oldest open transaction, whoever it belongs to",
        (ORCHESTRATOR,),
        source="snapshot",
    ),
    Metric(
        "flowforge_db_deadlocks_total",
        "counter",
        "Deadlocks that PostgreSQL resolved",
        (ORCHESTRATOR,),
        source="snapshot",
    ),
    Metric(
        "flowforge_db_rollbacks_total",
        "counter",
        "Failed transactions, by the statistics of PostgreSQL",
        (ORCHESTRATOR,),
        source="snapshot",
    ),
    Metric(
        "flowforge_db_size_bytes",
        "gauge",
        "Size of each table with its indexes",
        (ORCHESTRATOR,),
        {"table": TABLES},
        "snapshot",
    ),
    # Retries and recovery
    Metric(
        "flowforge_step_retries_total",
        "counter",
        "Failures after which a retry was planned",
        (WORKER,),
        {"node_type": NODE_TYPES, "code": CODES},
    ),
    Metric(
        "flowforge_step_retries_due_total",
        "counter",
        "Retries whose time came and that became ready",
        (ORCHESTRATOR,),
    ),
    Metric(
        "flowforge_retried_steps_total",
        "counter",
        "Steps with at least one retry, when they ended",
        ENGINE,
        {"node_type": NODE_TYPES, "state": ("succeeded", "failed")},
    ),
    Metric(
        "flowforge_retry_lag_seconds",
        "histogram",
        "From the saved time of a retry to being ready",
        (ORCHESTRATOR,),
    ),
    Metric(
        "flowforge_steps_overdue",
        "gauge",
        "Waiting steps whose time has passed",
        (ORCHESTRATOR,),
        source="snapshot",
    ),
    Metric(
        "flowforge_oldest_overdue_step_seconds",
        "gauge",
        "How late the oldest of them is, 0 without one",
        (ORCHESTRATOR,),
        source="snapshot",
    ),
    Metric(
        "flowforge_recovery_runs_finished_total",
        "counter",
        "Ends of runs that continue another one",
        ALL,
        {"state": ("succeeded", "failed", "cancelled")},
    ),
    Metric(
        "flowforge_failures_open",
        "gauge",
        "Failed runs that nobody has reviewed",
        (ORCHESTRATOR,),
        source="snapshot",
    ),
    # Process and system. The library brings the four that begin with process_.
    Metric(
        "flowforge_process_threads",
        "gauge",
        "Threads, also those of abandoned handlers",
        ALL,
        source="read",
    ),
    Metric(
        "flowforge_event_loop_delay_seconds",
        "histogram",
        "How much later than asked a timer of 0.5 seconds ends",
        ALL,
    ),
    Metric(
        "flowforge_gc_pause_seconds",
        "histogram",
        "How long the garbage collection stopped everything",
        ALL,
        {"generation": ("0", "1", "2")},
    ),
    Metric(
        "flowforge_loop_pass_seconds",
        "histogram",
        "One pass of a loop of the engine, without its pause",
        ENGINE,
        {"loop": LOOPS},
    ),
    Metric(
        "flowforge_loop_last_success_seconds",
        "gauge",
        "When a loop last worked, in seconds since 1970",
        ENGINE,
        {"loop": LOOPS},
    ),
    Metric(
        "flowforge_snapshot_age_seconds",
        "gauge",
        "Age of all numbers that are collected every 15 seconds",
        (ORCHESTRATOR,),
        source="read",
    ),
    Metric(
        "flowforge_leader",
        "gauge",
        "1 in the active orchestrator",
        (ORCHESTRATOR,),
        source="read",
    ),
    Metric(
        "flowforge_build_info",
        "gauge",
        "Release and role of the process",
        ALL,
        {"version": (), "role": ("api", "all", "orchestrator", "worker")},
        "read",
    ),
    # API
    Metric(
        "flowforge_http_request_seconds",
        "histogram",
        "Requests by route, method and status",
        (API,),
        # The API says at its start which routes it has.
        {"route": (), "method": METHODS, "status": ("2xx", "4xx", "5xx")},
    ),
    Metric(
        "flowforge_http_requests_in_progress",
        "gauge",
        "Requests at this moment",
        (API,),
        source="read",
    ),
)
LIBRARY = (
    "process_cpu_seconds_total",
    "process_resident_memory_bytes",
    "process_open_fds",
    "process_start_time_seconds",
)
