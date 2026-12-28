"""Settings that only the API needs."""

import re
from typing import Annotated, Self

from pydantic import Field, field_validator, model_validator
from pydantic_settings import NoDecode

from flowforge_shared.config import Port
from flowforge_shared.vault import VaultSettings


class ApiSettings(VaultSettings):
    api_host: str = "127.0.0.1"
    api_port: Port = 8000
    cors_origins: Annotated[tuple[str, ...], NoDecode] = ()

    database_pool_size: int = Field(default=15, ge=1, le=100)  # Requests at the same time.
    # Whether workflows may use format 2, with retries and deadlines. Once it was used, there is
    # no way back to an older release: docs/architecture/phase-2c-readiness.md#updating
    api_retries_enabled: bool = False
    shutdown_timeout_seconds: int = Field(default=10, ge=1, le=300)

    @field_validator("cors_origins", mode="before")
    @classmethod
    def split_origins(cls, value: object) -> object:
        if isinstance(value, str):
            return tuple(origin.strip() for origin in value.split(",") if origin.strip())
        return value

    @field_validator("cors_origins")
    @classmethod
    def check_origins(cls, origins: tuple[str, ...]) -> tuple[str, ...]:
        # A trailing slash or path never matches a browser's Origin header.
        if any(not re.fullmatch(r"https?://[^/\s*]+", origin) for origin in origins):
            raise ValueError("each origin must look like https://host[:port], without wildcards")
        return origins

    @model_validator(mode="after")
    def check_ports(self) -> Self:
        # The metrics would take the port first, and the API couldn't start.
        if self.metrics_port == self.api_port:
            raise ValueError("METRICS_PORT and API_PORT must be different")
        return self
