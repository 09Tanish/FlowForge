"""Settings that only the engine needs."""

from pathlib import Path

from pydantic import Field

from flowforge_shared.config import Settings


class EngineSettings(Settings):
    # Steps that are executed at the same time.
    engine_concurrency: int = Field(default=4, ge=1, le=64)
    # The pause when there is nothing to do.
    engine_poll_seconds: float = Field(default=0.5, ge=0.01, le=10)
    # How long a step stays reserved after its engine disappeared. Renewed three times as often.
    engine_lease_seconds: float = Field(default=30.0, ge=1, le=3600)
    # How often a step is started before the engine gives up, if attempts keep getting lost.
    engine_max_attempts: int = Field(default=3, ge=1, le=100)
    engine_step_timeout_seconds: float = Field(default=30.0, gt=0, le=3600)
    # The largest output of one port, and the largest total input of one step.
    engine_max_data_bytes: int = Field(default=1024 * 1024, ge=1024, le=64 * 1024 * 1024)
    engine_shutdown_seconds: float = Field(default=10.0, ge=0, le=300)
    # Touched while the engine works, for the health check of its container.
    engine_health_directory: Path | None = None
