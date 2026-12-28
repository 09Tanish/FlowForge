"""Settings that only the engine needs."""

import socket
from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import Field, field_validator, model_validator
from pydantic_settings import NoDecode

from flowforge_shared.vault import VaultSettings


class EngineSettings(VaultSettings):
    # What this process does. Any number of workers may run, and one orchestrator is active at a
    # time. "all" is one of each in the same process, for development.
    engine_role: Literal["all", "orchestrator", "worker"] = "all"
    # What the registry calls this worker. In a container, the host name is the container.
    engine_worker_name: str = Field(default_factory=socket.gethostname, pattern=r"^[ -~]{1,200}$")
    # How often a worker reports. It counts as offline after three times this long.
    engine_heartbeat_seconds: float = Field(default=5.0, ge=0.1, le=300)
    # How soon another orchestrator takes over from one that can't be reached any more. After a
    # normal stop or a crash it happens at once.
    engine_leader_seconds: float = Field(default=10.0, ge=0.5, le=300)
    # Runs that are in progress at the same time. New ones wait until one of them has ended.
    engine_max_active_runs: int = Field(default=1000, ge=1, le=1_000_000)
    # Steps that are executed at the same time.
    engine_concurrency: int = Field(default=4, ge=1, le=64)
    # The pause when there is nothing to do.
    engine_poll_seconds: float = Field(default=0.5, ge=0.01, le=10)
    # How long a step stays reserved after its engine disappeared. Renewed three times as often.
    engine_lease_seconds: float = Field(default=30.0, ge=1, le=3600)
    # After how many lost attempts the engine gives a step up. Reported failures don't count here,
    # because the workflow says how often they are retried.
    engine_max_attempts: int = Field(default=3, ge=1, le=100)
    engine_step_timeout_seconds: float = Field(default=30.0, gt=0, le=3600)
    # The largest output of one port, and the largest total input of one step.
    engine_max_data_bytes: int = Field(default=1024 * 1024, ge=1024, le=64 * 1024 * 1024)
    engine_shutdown_seconds: float = Field(default=10.0, ge=0, le=300)
    # The Redis stream. Installations that share a Redis server need different names.
    engine_stream: str = Field(default="flowforge:steps", pattern=r"^[A-Za-z0-9:_-]{1,200}$")
    # Steps that are sent to Redis with one command.
    engine_dispatch_batch: int = Field(default=20, ge=1, le=1000)
    # Steps that may wait in Redis for a place. All others wait in PostgreSQL, where a new run
    # doesn't have to queue behind them.
    engine_dispatch_backlog: int = Field(default=20, ge=1, le=100_000)
    # A step that nobody claimed is sent again after this time.
    engine_reconcile_seconds: float = Field(default=30.0, ge=0.1, le=3600)
    # A message that its receiver neither used nor refused goes to another one after this time.
    engine_redelivery_seconds: float = Field(default=10.0, ge=0.1, le=3600)
    # Its files are touched while the engine works, for the health check of its container.
    engine_health_directory: Path | None = None
    # A worker with four places needs one for each step, and one each to claim, renew and report.
    database_pool_size: int = Field(default=7, ge=1, le=100)
    # Hosts in private or local networks that the HTTP nodes may reach, by name as in the URL.
    connector_allowed_private_hosts: Annotated[frozenset[str], NoDecode] = frozenset()

    @field_validator("connector_allowed_private_hosts", mode="before")
    @classmethod
    def split_hosts(cls, value: object) -> object:
        if isinstance(value, str):
            return frozenset(host.strip().lower() for host in value.split(",") if host.strip())
        return value

    @model_validator(mode="after")
    def check_leadership(self) -> Self:
        # Who waits for the leadership asks once in each pause, and is cut off when it is silent.
        if self.engine_poll_seconds > self.engine_leader_seconds / 2:
            raise ValueError("engine_leader_seconds must be at least twice engine_poll_seconds")
        return self
