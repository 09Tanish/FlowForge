"""Settings that only the API needs."""

import re
from typing import Annotated, Self

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import NoDecode

from flowforge_shared.config import Port
from flowforge_shared.vault import VaultSettings

MIN_SECRET = 32


class ApiSettings(VaultSettings):
    api_host: str = "127.0.0.1"
    api_port: Port = 8000
    cors_origins: Annotated[tuple[str, ...], NoDecode] = ()

    database_pool_size: int = Field(default=15, ge=1, le=100)  # Requests at the same time.
    # Whether workflows may use format 2, with retries and deadlines. Once it was used, there is
    # no way back to an older release: docs/architecture/phase-2c-readiness.md#updating
    api_retries_enabled: bool = False
    # Everybody has to sign in: docs/architecture/security.md
    api_auth_enabled: bool = True
    # Signs the tokens. Whoever knows it can be anybody. A new one signs everybody out for a moment.
    api_auth_secret: SecretStr = SecretStr("")
    # False only without HTTPS, on your own machine.
    api_cookie_secure: bool = True
    # Of each person who is signed in. 0 is no limit.
    api_requests_per_minute: int = Field(default=1200, ge=0)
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

    @property
    def signing_key(self) -> str:
        return self.api_auth_secret.get_secret_value()

    @model_validator(mode="after")
    def check_sign_in(self) -> Self:
        if self.api_auth_enabled and len(self.signing_key) < MIN_SECRET:
            raise ValueError(f"API_AUTH_SECRET needs {MIN_SECRET} characters or more")
        if self.environment == "production":
            if not self.api_auth_enabled:
                raise ValueError("API_AUTH_ENABLED=false is refused in production")
            if not self.api_cookie_secure:
                raise ValueError("API_COOKIE_SECURE=false is refused in production")
            if any(not origin.startswith("https://") for origin in self.cors_origins):
                raise ValueError("CORS_ORIGINS needs https:// in production")
        return self

    @model_validator(mode="after")
    def check_ports(self) -> Self:
        # The metrics would take the port first, and the API couldn't start.
        if self.metrics_port == self.api_port:
            raise ValueError("METRICS_PORT and API_PORT must be different")
        return self
