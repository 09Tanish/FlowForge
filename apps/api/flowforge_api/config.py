"""Settings that only the API needs."""

import re
from typing import Annotated

from pydantic import Field, field_validator
from pydantic_settings import NoDecode

from flowforge_shared.config import Password, Port, Settings


class ApiSettings(Settings):
    api_host: str = "127.0.0.1"
    api_port: Port = 8000
    cors_origins: Annotated[tuple[str, ...], NoDecode] = ()

    redis_host: str = Field(min_length=1)
    redis_port: Port = 6379
    redis_password: Password

    # Covers one request's work in PostgreSQL, including waiting for a lock.
    database_timeout_seconds: float = Field(default=10.0, gt=0, le=60)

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
