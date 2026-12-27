"""Environment-based settings that every process needs. A process adds its own in a subclass."""

import logging
from typing import Annotated, Literal, Self

from pydantic import Field, SecretStr, ValidationError, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL

logger = logging.getLogger(__name__)

# Marks the example passwords in .env.example, which production must not use.
DEV_PASSWORD_MARKER = "dev_only"  # noqa: S105

Port = Annotated[int, Field(ge=1, le=65535)]
Password = Annotated[SecretStr, Field(min_length=1)]


class Settings(BaseSettings):
    # hide_input_in_errors keeps passwords out of validation messages.
    model_config = SettingsConfigDict(hide_input_in_errors=True, extra="ignore", frozen=True)

    environment: Literal["development", "test", "production"] = "development"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"

    postgres_host: str = Field(min_length=1)
    postgres_port: Port = 5432
    postgres_user: str = Field(min_length=1)
    postgres_password: Password
    postgres_db: str = Field(min_length=1)

    dependency_timeout_seconds: float = Field(default=2.0, gt=0, le=30)
    # Covers one transaction, including waiting for a lock.
    database_timeout_seconds: float = Field(default=10.0, gt=0, le=60)
    # Connections of this process at most. PostgreSQL accepts 100 from all of them together.
    database_pool_size: int = Field(default=5, ge=1, le=100)
    # Where GET /metrics answers. Without a port, nothing is measured and no port is opened.
    metrics_port: Port | None = None
    metrics_host: str = Field(default="127.0.0.1", min_length=1)

    @field_validator("metrics_port", mode="before")
    @classmethod
    def read_no_port(cls, value: object) -> object:
        return None if value == "" else value

    @model_validator(mode="after")
    def refuse_dev_passwords_in_production(self) -> Self:
        if self.environment == "production":
            for _, value in self:  # Includes the passwords that a subclass adds.
                if isinstance(value, SecretStr) and DEV_PASSWORD_MARKER in value.get_secret_value():
                    raise ValueError("the .env.example passwords are refused in production")
        return self

    @property
    def database_url(self) -> URL:
        return URL.create(
            "postgresql+asyncpg",
            username=self.postgres_user,
            password=self.postgres_password.get_secret_value(),
            host=self.postgres_host,
            port=self.postgres_port,
            database=self.postgres_db,
        )


def load_settings[S: Settings](kind: type[S]) -> S:
    """Read settings from the environment, or log what is wrong and exit."""
    try:
        return kind()
    except ValidationError as error:
        problems = [
            f"{'.'.join(str(part) for part in item['loc']).upper() or 'SETTINGS'}: {item['msg']}"
            for item in error.errors(include_input=False, include_url=False)
        ]
        logger.critical("Invalid configuration", extra={"problems": problems})
        raise SystemExit(1) from None
