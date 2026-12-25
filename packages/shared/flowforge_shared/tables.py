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
    CheckConstraint,
    Computed,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from flowforge_core.failures import FailureCode
from flowforge_core.states import RunState, StepState
from flowforge_shared.database import Base

EVENT_TYPES = (
    "run_created",
    "run_started",
    "run_recovered",
    "run_cancelled",
    "step_started",
    "step_succeeded",
    "step_failed",
    "step_lost",
)
ATTEMPT_OUTCOMES = ("succeeded", "failed", "lost", "cancelled")
# The core already knows more. Only format 2 uses the rest, and a migration has to allow it first.
STEP_STATES = tuple(
    state for state in StepState if state not in (StepState.WAITING, StepState.REUSED)
)
ERROR_CODES = tuple(
    code
    for code in FailureCode
    if code
    not in (
        FailureCode.DEPENDENCY_UNAVAILABLE,
        FailureCode.RATE_LIMITED,
        FailureCode.SERVICE_FAILED,
        FailureCode.AUTHENTICATION_FAILED,
    )
)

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
        Index("ix_runs_created_at_id", "created_at", "id"),
        Index("ix_runs_workflow_id_created_at_id", "workflow_id", "created_at", "id"),
        Index("ix_runs_state_created_at_id", "state", "created_at", "id"),
        Index(
            "ix_runs_claim",
            text("claimed_at NULLS FIRST"),
            "created_at",
            "id",
            postgresql_where=text("state = 'running'"),
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    workflow_id: Mapped[UUID]
    workflow_version: Mapped[int]
    state: Mapped[str] = mapped_column(Text)
    input: Mapped[dict[str, Any]] = mapped_column(JSON)
    idempotency_key: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(Timestamp, server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(Timestamp)
    finished_at: Mapped[datetime | None] = mapped_column(Timestamp)
    # When a step of this run was last claimed. The run that waited longest goes next.
    claimed_at: Mapped[datetime | None] = mapped_column(Timestamp)


class Step(Base):
    """The current state of one node in one run."""

    __tablename__ = "steps"
    __table_args__ = (
        CheckConstraint(_one_of("state", STEP_STATES), "state"),
        CheckConstraint("attempt >= 0", "attempt"),
        Index("ix_steps_ready", "dispatched_at", postgresql_where=text("state = 'ready'")),
        Index("ix_steps_claim", "run_id", "node_id", postgresql_where=text("state = 'ready'")),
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
            "(error_code IS NOT NULL) = coalesce(outcome IN ('failed', 'lost'), false) "
            "AND (error_code IS NULL) = (error_message IS NULL)",
            "error",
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
