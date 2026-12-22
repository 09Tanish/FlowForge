"""Environment-based configuration."""

import logging
import re
from typing import Annotated, Literal, Self

from pydantic import Field, SecretStr, ValidationError, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict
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

    api_host: str = "127.0.0.1"
    api_port: Port = 8000
    cors_origins: Annotated[tuple[str, ...], NoDecode] = ()

    postgres_host: str = Field(min_length=1)
    postgres_port: Port = 5432
    postgres_user: str = Field(min_length=1)
    postgres_password: Password
    postgres_db: str = Field(min_length=1)

    redis_host: str = Field(min_length=1)
    redis_port: Port = 6379
    redis_password: Password

    dependency_timeout_seconds: float = Field(default=2.0, gt=0, le=30)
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
    def refuse_dev_passwords_in_production(self) -> Self:
        if self.environment == "production":
            for password in (self.postgres_password, self.redis_password):
                if DEV_PASSWORD_MARKER in password.get_secret_value():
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


def load_settings() -> Settings:
    """Read settings from the environment, or log what is wrong and exit."""
    try:
        return Settings()
    except ValidationError as error:
        problems = [
            f"{'.'.join(str(part) for part in item['loc']).upper() or 'SETTINGS'}: {item['msg']}"
            for item in error.errors(include_input=False, include_url=False)
        ]
        logger.critical("Invalid configuration", extra={"problems": problems})
        raise SystemExit(1) from None
