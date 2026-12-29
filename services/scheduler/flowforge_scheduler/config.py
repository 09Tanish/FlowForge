"""Settings that only the scheduler needs."""

from pathlib import Path

from pydantic import Field

from flowforge_shared.config import Settings


class SchedulerSettings(Settings):
    # The switch of the API, with the same name, so that both refuse the same runs.
    api_retries_enabled: bool = False
    # The longest pause. A new or changed schedule is noticed after this time.
    scheduler_poll_seconds: float = Field(default=5.0, ge=0.01, le=5)
    # Deletes old data as decision 0018 says. Somebody has to want it, because it can't be undone.
    retention_enabled: bool = False
    # Its file is touched while the scheduler works, for the health check of its container.
    scheduler_health_directory: Path | None = None
    # One occurrence after another.
    database_pool_size: int = Field(default=1, ge=1, le=100)
