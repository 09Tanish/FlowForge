"""The tables. docs/architecture/database-schema.md explains them.

Migrations are written by hand, and a test compares them with this file.
"""

from collections.abc import Iterable
from datetime import datetime
from enum import StrEnum
from typing import Any
from uuid import UUID

from sqlalchemy import (
    ARRAY,
    JSON,
    BigInteger,
    CheckConstraint,
    Computed,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    SmallInteger,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from flowforge_core.failures import FailureCode, RunFailureCode
from flowforge_core.retries import FinalReason
from flowforge_core.states import RunState, StepState
from flowforge_shared.database import Base

EVENT_TYPES = (
    "run_created",
    "run_started",
    "run_recovered",
    "run_cancelled",
    "run_expired",
    "step_started",
    "step_succeeded",
    "step_failed",
    "step_retry_scheduled",
    "step_retry_due",
    "step_lost",
)
ATTEMPT_OUTCOMES = ("succeeded", "failed", "retry_scheduled", "lost", "cancelled")
ERROR_CODES = tuple(FailureCode)

Timestamp = DateTime(timezone=True)
# Sorted by bytes, so that the order never depends on the language settings of the server.
Key = Text(collation="C")


def _one_of(column: str, values: Iterable[str]) -> str:
    return f"{column} IN ({', '.join(f"'{value}'" for value in values)})"


class WorkerState(StrEnum):
    STARTING = "starting"  # It hasn't reached the queue yet.
    HEALTHY = "healthy"
    DRAINING = "draining"  # It finishes its steps, and takes no new ones.
    OFFLINE = "offline"


class WorkerEnd(StrEnum):
    STOPPED = "stopped"  # It said goodbye.
    SILENT = "silent"  # It was killed, or can't reach PostgreSQL.


class ReviewStatus(StrEnum):
    """What a person did about a failed run."""

    OPEN = "open"  # Nobody has looked at it. That is never saved.
    INVESTIGATING = "investigating"
    RESOLVED = "resolved"
    IGNORED = "ignored"


MAX_NOTE_CHARACTERS = 2_000


class Missed(StrEnum):
    """What a schedule does with occurrences that are too late."""

    SKIP = "skip"
    LATEST = "latest"


class Overlap(StrEnum):
    """What a schedule does while one of its runs hasn't ended."""

    ALLOW = "allow"
    SKIP = "skip"


class PausedReason(StrEnum):
    BY_PERSON = "by_person"
    WORKFLOW_ARCHIVED = "workflow_archived"
    INVALID_VERSION = "invalid_version"


class Outcome(StrEnum):
    """What happened to one occurrence of a schedule."""

    RUN_CREATED = "run_created"
    SKIPPED_MISSED = "skipped_missed"
    SKIPPED_OVERLAP = "skipped_overlap"
    REFUSED = "refused"
    WORKFLOW_ARCHIVED = "workflow_archived"


class Refusal(StrEnum):
    """Why an occurrence was refused."""

    RETRIES_NOT_ENABLED = "retries_not_enabled"
    WORKERS_OUTDATED = "workers_outdated"
    VERSION_NOT_RUNNABLE = "version_not_runnable"
    KEY_TAKEN = "key_taken"


class Workflow(Base):
    """A workflow with its draft. The draft is a complete definition with the next version."""

    __tablename__ = "workflows"
    __table_args__ = (
        CheckConstraint("draft ->> 'id' = id::text", "draft_id"),
        CheckConstraint("revision >= 1", "revision"),
        Index("ix_workflows_created_at_id", "created_at", "id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    # JSON and not JSONB, which would change numbers such as 1e23 and the text.
    draft: Mapped[dict[str, Any]] = mapped_column(JSON)
    name: Mapped[str] = mapped_column(Text, Computed("draft ->> 'name'", persisted=True))
    revision: Mapped[int] = mapped_column(server_default=text("1"))
    created_at: Mapped[datetime] = mapped_column(Timestamp, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(Timestamp, server_default=func.now())
    archived_at: Mapped[datetime | None] = mapped_column(Timestamp)


class WorkflowVersion(Base):
    """A published version. A trigger refuses every change."""

    __tablename__ = "workflow_versions"
    __table_args__ = (
        CheckConstraint("version >= 1", "version"),
        CheckConstraint(
            "definition ->> 'id' = workflow_id::text "
            "AND (definition ->> 'version')::integer = version",
            "definition_identity",
        ),
    )

    workflow_id: Mapped[UUID] = mapped_column(
        ForeignKey("workflows.id", ondelete="RESTRICT"), primary_key=True
    )
    version: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    definition: Mapped[dict[str, Any]] = mapped_column(JSON)
    name: Mapped[str] = mapped_column(Text, Computed("definition ->> 'name'", persisted=True))
    published_at: Mapped[datetime] = mapped_column(Timestamp, server_default=func.now())


class Run(Base):
    """One execution of a published version."""

    __tablename__ = "runs"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workflow_id", "workflow_version"],
            ["workflow_versions.workflow_id", "workflow_versions.version"],
            ondelete="RESTRICT",
        ),
        UniqueConstraint("workflow_id", "idempotency_key"),
        CheckConstraint(_one_of("state", RunState), "state"),
        CheckConstraint(
            "(state IN ('succeeded', 'failed', 'cancelled')) = (finished_at IS NOT NULL)",
            "finished_at",
        ),
        CheckConstraint("NOT parked OR state = 'running'", "parked"),
        CheckConstraint(
            f"error_code IS NULL OR ({_one_of('error_code', RunFailureCode)} AND state = 'failed')",
            "error_code",
        ),
        CheckConstraint(
            "(recovers_run_id IS NULL) = (origin_run_id IS NULL) "
            "AND (recovers_run_id IS NULL) = (idempotency_key IS NOT NULL)",
            "recovery",
        ),
        CheckConstraint("emptied_at IS NULL OR finished_at IS NOT NULL", "emptied_at"),
        # Each run is continued at most once, so that recovery runs form a chain.
        Index(
            "uq_runs_recovers_run_id",
            "recovers_run_id",
            unique=True,
            postgresql_where=text("recovers_run_id IS NOT NULL"),
        ),
        Index(
            "ix_runs_origin",
            "origin_run_id",
            "created_at",
            "id",
            postgresql_where=text("origin_run_id IS NOT NULL"),
        ),
        Index("ix_runs_created_at_id", "created_at", "id"),
        Index("ix_runs_workflow_id_created_at_id", "workflow_id", "created_at", "id"),
        Index("ix_runs_state_created_at_id", "state", "created_at", "id"),
        Index(
            "ix_runs_claim",
            text("claimed_at NULLS FIRST"),
            "created_at",
            "id",
            postgresql_where=text("state = 'running' AND NOT parked"),
        ),
        Index(
            "ix_runs_deadline",
            "deadline_at",
            postgresql_where=text("state = 'running' AND deadline_at IS NOT NULL"),
        ),
        # For the deletion of old runs.
        Index(
            "ix_runs_finished_at",
            "finished_at",
            "id",
            postgresql_where=text("finished_at IS NOT NULL"),
        ),
        Index("ix_runs_failed", "finished_at", "id", postgresql_where=text("state = 'failed'")),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    workflow_id: Mapped[UUID]
    workflow_version: Mapped[int]
    state: Mapped[str] = mapped_column(Text)
    input: Mapped[dict[str, Any]] = mapped_column(JSON)
    # A recovery run has none, because the run that it continues identifies it.
    idempotency_key: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(Timestamp, server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(Timestamp)
    finished_at: Mapped[datetime | None] = mapped_column(Timestamp)
    # When a step of this run was last claimed. The run that waited longest goes next.
    claimed_at: Mapped[datetime | None] = mapped_column(Timestamp)
    # It only waits for the next attempt of a step, so nobody has to look at it before that time.
    parked: Mapped[bool] = mapped_column(server_default=text("false"))
    # Until when it has to end, if its workflow has a limit. By the clock of PostgreSQL.
    deadline_at: Mapped[datetime | None] = mapped_column(Timestamp)
    # Why it failed, if that wasn't because of a step.
    error_code: Mapped[str | None] = mapped_column(Text)
    # The run that this one continues, and the first run of that chain. A trigger checks them.
    recovers_run_id: Mapped[UUID | None] = mapped_column(ForeignKey("runs.id"))
    origin_run_id: Mapped[UUID | None] = mapped_column(ForeignKey("runs.id"))
    # When an administrator removed its input and its outputs.
    emptied_at: Mapped[datetime | None] = mapped_column(Timestamp)


class Step(Base):
    """The current state of one node in one run."""

    __tablename__ = "steps"
    __table_args__ = (
        CheckConstraint(_one_of("state", StepState), "state"),
        CheckConstraint("attempt >= 0", "attempt"),
        CheckConstraint("retries >= 0 AND retries <= attempt", "retries"),
        CheckConstraint("(state = 'waiting') = (retry_at IS NOT NULL)", "retry_at"),
        CheckConstraint(
            "(state = 'reused') = (reused_from_run_id IS NOT NULL)", "reused_from_run_id"
        ),
        # Without CASCADE, so that a result can't disappear while another run needs it.
        ForeignKeyConstraint(
            ["reused_from_run_id", "node_id"],
            ["steps.run_id", "steps.node_id"],
            name="fk_steps_reused_from",
        ),
        # Only for that check, when somebody deletes the run that has the result.
        Index(
            "ix_steps_reused_from",
            "reused_from_run_id",
            "node_id",
            postgresql_where=text("reused_from_run_id IS NOT NULL"),
        ),
        # Only what was sent. With all ready steps in it, PostgreSQL sometimes used it to look at
        # the steps of one run, and read those of all runs.
        Index(
            "ix_steps_ready",
            "dispatched_at",
            postgresql_where=text("state = 'ready' AND dispatched_at IS NOT NULL"),
        ),
        Index("ix_steps_claim", "run_id", "node_id", postgresql_where=text("state = 'ready'")),
        Index(
            "ix_steps_retry_at",
            "retry_at",
            "run_id",
            "node_id",
            postgresql_where=text("state = 'waiting'"),
        ),
    )

    run_id: Mapped[UUID] = mapped_column(
        ForeignKey("runs.id", ondelete="CASCADE"), primary_key=True
    )
    node_id: Mapped[str] = mapped_column(Key, primary_key=True)
    state: Mapped[str] = mapped_column(Text)
    attempt: Mapped[int] = mapped_column(server_default=text("0"))
    # When the step was last sent to a worker: decision 0003.
    dispatched_at: Mapped[datetime | None] = mapped_column(Timestamp)
    # When it became ready for its current or next attempt. Only for people.
    ready_at: Mapped[datetime | None] = mapped_column(Timestamp)
    # How many reported failures were followed by another attempt. The other attempts got lost.
    retries: Mapped[int] = mapped_column(SmallInteger, server_default=text("0"))
    # When the next attempt may start, by the clock of PostgreSQL. Only while the step waits.
    retry_at: Mapped[datetime | None] = mapped_column(Timestamp)
    # The run that has the result, if this one only uses it. Never a run that reused it itself.
    reused_from_run_id: Mapped[UUID | None]


class StepAttempt(Base):
    """One try to execute a step. Without an outcome it is still open."""

    __tablename__ = "step_attempts"
    __table_args__ = (
        ForeignKeyConstraint(
            ["run_id", "node_id"], ["steps.run_id", "steps.node_id"], ondelete="CASCADE"
        ),
        CheckConstraint("attempt >= 1", "attempt"),
        CheckConstraint(_one_of("outcome", ATTEMPT_OUTCOMES), "outcome"),
        CheckConstraint("(outcome IS NULL) = (finished_at IS NULL)", "finished_at"),
        CheckConstraint(_one_of("error_code", ERROR_CODES), "error_code"),
        CheckConstraint(
            "(error_code IS NOT NULL) "
            "= coalesce(outcome IN ('failed', 'retry_scheduled', 'lost'), false) "
            "AND (error_code IS NULL) = (error_message IS NULL)",
            "error",
        ),
        CheckConstraint(
            f"final_reason IS NULL OR ({_one_of('final_reason', FinalReason)} "
            "AND coalesce(outcome = 'failed', false))",
            "final_reason",
        ),
        Index(
            "ix_step_attempts_lease", "lease_expires_at", postgresql_where=text("outcome IS NULL")
        ),
        # At most one open attempt for each step, whatever the code does.
        Index(
            "uq_step_attempts_open",
            "run_id",
            "node_id",
            unique=True,
            postgresql_where=text("outcome IS NULL"),
        ),
        # For the number of recovered attempts. There are few.
        Index("ix_step_attempts_lost", "finished_at", postgresql_where=text("outcome = 'lost'")),
        # For the list of failures: the failed steps of a run, and the runs with a certain code.
        Index(
            "ix_step_attempts_failed",
            "run_id",
            "node_id",
            postgresql_where=text("outcome = 'failed'"),
        ),
        Index(
            "ix_step_attempts_failed_code",
            "error_code",
            "run_id",
            postgresql_where=text("outcome = 'failed'"),
        ),
    )

    run_id: Mapped[UUID] = mapped_column(primary_key=True)
    node_id: Mapped[str] = mapped_column(Key, primary_key=True)
    attempt: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    outcome: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime] = mapped_column(Timestamp)
    finished_at: Mapped[datetime | None] = mapped_column(Timestamp)
    # The engine process that executes it, and until when. By the clock of PostgreSQL.
    lease_owner: Mapped[UUID]
    lease_expires_at: Mapped[datetime] = mapped_column(Timestamp)
    error_code: Mapped[str | None] = mapped_column(Text)
    error_message: Mapped[str | None] = mapped_column(Text)
    # Also in the log entry with the technical details, if there is one.
    error_reference: Mapped[UUID | None]
    # Why there is no further attempt. Missing for failures from before milestone 2C.2.
    final_reason: Mapped[str | None] = mapped_column(Text)


class StepOutput(Base):
    """What a successful step sent to one output port. No row: the port wasn't used."""

    __tablename__ = "step_outputs"
    __table_args__ = (
        ForeignKeyConstraint(
            ["run_id", "node_id"], ["steps.run_id", "steps.node_id"], ondelete="CASCADE"
        ),
    )

    run_id: Mapped[UUID] = mapped_column(primary_key=True)
    node_id: Mapped[str] = mapped_column(Key, primary_key=True)
    port: Mapped[str] = mapped_column(Key, primary_key=True)
    data: Mapped[Any] = mapped_column(JSON, nullable=False)


class RunEvent(Base):
    """What happened in a run, in order. History only: the state is in the other tables."""

    __tablename__ = "run_events"
    __table_args__ = (
        ForeignKeyConstraint(["run_id"], ["runs.id"], ondelete="CASCADE"),
        ForeignKeyConstraint(
            ["run_id", "node_id"],
            ["steps.run_id", "steps.node_id"],
            name="fk_run_events_step",
            ondelete="CASCADE",
        ),
        CheckConstraint("sequence >= 1", "sequence"),
        CheckConstraint(_one_of("type", EVENT_TYPES), "type"),
        CheckConstraint(
            "(type LIKE 'step%') = (node_id IS NOT NULL) AND (node_id IS NULL) = (attempt IS NULL)",
            "step",
        ),
    )

    run_id: Mapped[UUID] = mapped_column(primary_key=True)
    sequence: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    type: Mapped[str] = mapped_column(Text)
    node_id: Mapped[str | None] = mapped_column(Key)
    attempt: Mapped[int | None]
    occurred_at: Mapped[datetime] = mapped_column(Timestamp)


class RunReview(Base):
    """What people found out about a failed run. It never changes the run. No row: open."""

    __tablename__ = "run_reviews"
    __table_args__ = (
        CheckConstraint(
            _one_of("status", (s for s in ReviewStatus if s is not ReviewStatus.OPEN)), "status"
        ),
        CheckConstraint(f"char_length(note) <= {MAX_NOTE_CHARACTERS}", "note"),
    )

    run_id: Mapped[UUID] = mapped_column(
        ForeignKey("runs.id", ondelete="CASCADE"), primary_key=True
    )
    status: Mapped[str] = mapped_column(Text)
    note: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(Timestamp, server_default=func.now())


class Worker(Base):
    """A worker process, as it described itself lately. Only for people and for planning.

    Nothing decides about steps with it. A worker may be missing here and still hold leases, and
    one that is shown as offline may still finish its work.
    """

    __tablename__ = "workers"
    __table_args__ = (
        CheckConstraint(_one_of("state", WorkerState), "state"),
        CheckConstraint(_one_of("ended", WorkerEnd), "ended"),
        CheckConstraint("(state = 'offline') = (ended IS NOT NULL)", "offline"),
        CheckConstraint("capacity >= 1 AND busy >= 0", "capacity"),
    )

    # Of the process, so every start has another one. The same as lease_owner in step_attempts.
    id: Mapped[UUID] = mapped_column(primary_key=True)
    # Of the place where it runs. Several processes in a row can have the same one.
    name: Mapped[str] = mapped_column(Text)
    version: Mapped[str] = mapped_column(Text)
    node_types: Mapped[list[str]] = mapped_column(ARRAY(Text))  # Such as core.merge@1.
    # The versions of the workflow format that it can read. Older workers don't say it.
    schema_versions: Mapped[list[int]] = mapped_column(ARRAY(Integer), server_default=text("'{1}'"))
    # Whether it can execute recovery runs. Workers from before milestone 2C.4 don't say it.
    recovers_runs: Mapped[bool] = mapped_column(server_default=text("false"))
    capacity: Mapped[int]  # Steps that it executes at the same time.
    busy: Mapped[int]  # Places in use, also by handlers that nobody waits for any more.
    state: Mapped[str] = mapped_column(Text)
    ended: Mapped[str | None] = mapped_column(Text)
    # Since the start of the process, such as {"claim_refused.duplicate": 3}.
    counts: Mapped[dict[str, int]] = mapped_column(JSON)
    started_at: Mapped[datetime] = mapped_column(Timestamp)
    heartbeat_at: Mapped[datetime] = mapped_column(Timestamp)
    # From then on it counts as offline, whatever the state says.
    expires_at: Mapped[datetime] = mapped_column(Timestamp)


class Schedule(Base):
    """When a published version runs by itself. Only the scheduler creates those runs."""

    __tablename__ = "schedules"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workflow_id", "workflow_version"],
            ["workflow_versions.workflow_id", "workflow_versions.version"],
            ondelete="RESTRICT",
        ),
        CheckConstraint("(cron IS NULL) <> (interval_seconds IS NULL)", "cadence"),
        CheckConstraint("interval_seconds >= 60", "interval_seconds"),
        CheckConstraint(_one_of("missed", Missed), "missed"),
        CheckConstraint(_one_of("overlap", Overlap), "overlap"),
        CheckConstraint(_one_of("paused_reason", PausedReason), "paused_reason"),
        CheckConstraint("enabled = (paused_reason IS NULL)", "enabled"),
        CheckConstraint("enabled = (next_at IS NOT NULL)", "next_at"),
        CheckConstraint("deleted_at IS NULL OR NOT enabled", "deleted"),
        CheckConstraint("revision >= 1", "revision"),
        Index("ix_schedules_due", "next_at", postgresql_where=text("enabled")),
        Index("ix_schedules_created_at_id", "created_at", "id"),
        Index("ix_schedules_workflow_id_created_at_id", "workflow_id", "created_at", "id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    workflow_id: Mapped[UUID]
    workflow_version: Mapped[int]
    cron: Mapped[str | None] = mapped_column(Text)
    interval_seconds: Mapped[int | None]
    # An interval counts from here.
    anchor_at: Mapped[datetime] = mapped_column(Timestamp)
    time_zone: Mapped[str] = mapped_column(Text)
    input: Mapped[dict[str, Any]] = mapped_column(JSON)
    missed: Mapped[str] = mapped_column(Text)
    overlap: Mapped[str] = mapped_column(Text)
    enabled: Mapped[bool]
    paused_reason: Mapped[str | None] = mapped_column(Text)
    next_at: Mapped[datetime | None] = mapped_column(Timestamp)
    # Changes only when a person, or a pause, changes the schedule. Not with next_at.
    revision: Mapped[int] = mapped_column(server_default=text("1"))
    created_at: Mapped[datetime] = mapped_column(Timestamp, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(Timestamp, server_default=func.now())
    # The history stays, so a deleted schedule is only hidden.
    deleted_at: Mapped[datetime | None] = mapped_column(Timestamp)


class ScheduleOccurrence(Base):
    """One occurrence that was handled. Its key makes sure that it is handled only once."""

    __tablename__ = "schedule_occurrences"
    __table_args__ = (
        CheckConstraint(_one_of("outcome", Outcome), "outcome"),
        CheckConstraint("(outcome = 'run_created') = (run_id IS NOT NULL)", "run_id"),
        CheckConstraint(
            f"(outcome = 'refused') = (reason IS NOT NULL) AND {_one_of('reason', Refusal)}",
            "reason",
        ),
        CheckConstraint("missed >= 0", "missed"),
        Index(
            "uq_schedule_occurrences_run_id",
            "run_id",
            unique=True,
            postgresql_where=text("run_id IS NOT NULL"),
        ),
    )

    schedule_id: Mapped[UUID] = mapped_column(
        ForeignKey("schedules.id", ondelete="CASCADE"), primary_key=True
    )
    due_at: Mapped[datetime] = mapped_column(Timestamp, primary_key=True)
    outcome: Mapped[str] = mapped_column(Text)
    run_id: Mapped[UUID | None] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"))
    reason: Mapped[str | None] = mapped_column(Text)
    # Occurrences that were left out before this one, or with it, and never ran.
    missed: Mapped[int] = mapped_column(server_default=text("0"))
    missed_at_least: Mapped[bool] = mapped_column(server_default=text("false"))
    created_at: Mapped[datetime] = mapped_column(Timestamp, server_default=func.now())


class CredentialKind(StrEnum):
    BEARER = "bearer"
    BASIC = "basic"
    API_KEY = "api_key"


class Credential(Base):
    """A secret for a service outside. Workflows only have its ID."""

    __tablename__ = "credentials"
    __table_args__ = (
        CheckConstraint(_one_of("kind", CredentialKind), "kind"),
        CheckConstraint("(kind = 'api_key') = (header IS NOT NULL)", "header"),
        CheckConstraint("(disabled_at IS NULL) = (secret IS NOT NULL)", "secret"),
        Index("ix_credentials_created_at_id", "created_at", "id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(Text)
    header: Mapped[str | None] = mapped_column(Text)
    # Encrypted: vault.py. Erased when the credential is disabled.
    secret: Mapped[str | None] = mapped_column(Text)
    allowed_hosts: Mapped[list[str]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(Timestamp, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(Timestamp, server_default=func.now())
    disabled_at: Mapped[datetime | None] = mapped_column(Timestamp)


class Webhook(Base):
    """An address at which signed requests start runs of a workflow."""

    __tablename__ = "webhooks"
    __table_args__ = (
        CheckConstraint("max_body_bytes BETWEEN 1 AND 1048576", "max_body_bytes"),
        Index("ix_webhooks_created_at_id", "created_at", "id"),
        Index("ix_webhooks_workflow_id", "workflow_id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    workflow_id: Mapped[UUID] = mapped_column(ForeignKey("workflows.id", ondelete="RESTRICT"))
    name: Mapped[str] = mapped_column(Text)
    secret: Mapped[str] = mapped_column(Text)  # Encrypted: vault.py.
    enabled: Mapped[bool]
    max_body_bytes: Mapped[int]
    created_at: Mapped[datetime] = mapped_column(Timestamp, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(Timestamp, server_default=func.now())
    last_received_at: Mapped[datetime | None] = mapped_column(Timestamp)


class Role(StrEnum):
    """Each one may also do what those before it may."""

    VIEWER = "viewer"
    OPERATOR = "operator"
    EDITOR = "editor"
    ADMIN = "admin"


class User(Base):
    """Somebody who may sign in. A user is disabled and never deleted, because the log names it."""

    __tablename__ = "users"
    __table_args__ = (
        UniqueConstraint("name"),
        CheckConstraint("name = lower(name) AND length(name) BETWEEN 2 AND 64", "name"),
        CheckConstraint(_one_of("role", Role), "role"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(Text)
    password_hash: Mapped[str] = mapped_column(Text)
    # Somebody else has chosen the password, so it has to be replaced before anything else.
    must_change_password: Mapped[bool]
    role: Mapped[str] = mapped_column(Text)
    disabled_at: Mapped[datetime | None] = mapped_column(Timestamp)
    signed_in_at: Mapped[datetime | None] = mapped_column(Timestamp)
    created_at: Mapped[datetime] = mapped_column(Timestamp, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(Timestamp, server_default=func.now())


class UserSession(Base):
    """One browser in which somebody signed in. The token itself isn't saved, only its SHA-256."""

    __tablename__ = "user_sessions"
    __table_args__ = (Index("ix_user_sessions_user_id", "user_id"),)

    id: Mapped[UUID] = mapped_column(primary_key=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    token_hash: Mapped[str] = mapped_column(Text)
    # Accepted for a moment longer, because two tabs may ask at the same time.
    previous_hash: Mapped[str | None] = mapped_column(Text)
    renewed_at: Mapped[datetime] = mapped_column(Timestamp, server_default=func.now())
    created_at: Mapped[datetime] = mapped_column(Timestamp, server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(Timestamp)
    ended_at: Mapped[datetime | None] = mapped_column(Timestamp)


class AuditEntry(Base):
    """Who changed what. Never what the content was."""

    __tablename__ = "audit_log"
    __table_args__ = (
        Index("ix_audit_log_user_id_id", "user_id", "id"),
        Index("ix_audit_log_target_id", "target_id", "id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    at: Mapped[datetime] = mapped_column(Timestamp, server_default=func.now())
    # None if nobody was signed in.
    user_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    action: Mapped[str] = mapped_column(Text)  # The name of the request, such as cancel_run.
    target_id: Mapped[str | None] = mapped_column(Text)
    about: Mapped[dict[str, Any] | None] = mapped_column(JSON(none_as_null=True))
    request_id: Mapped[str | None] = mapped_column(Text)
