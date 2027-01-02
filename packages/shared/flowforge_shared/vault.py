"""Encrypts the secrets of credentials and webhooks: docs/api/credentials.md

The key is a setting and never in PostgreSQL. A second, older one is only used to read, so that the
key can be replaced.
"""

import json

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from pydantic import SecretStr, field_validator

from flowforge_shared.redis import RedisSettings


class VaultSettings(RedisSettings):
    """For the processes that read or write secrets: the API and the workers."""

    credentials_key: SecretStr | None = None
    credentials_old_key: SecretStr | None = None

    @field_validator("credentials_key", "credentials_old_key", mode="before")
    @classmethod
    def read_key(cls, value: object) -> object:
        # Ordinary base64 is the same key, written with + and / instead. Render generates such keys.
        if isinstance(value, str):
            value = value.replace("+", "-").replace("/", "_")
        return None if value == "" else value

    @field_validator("credentials_key", "credentials_old_key")
    @classmethod
    def check_key(cls, key: SecretStr | None) -> SecretStr | None:
        if key:
            try:
                Fernet(key.get_secret_value())
            except ValueError:
                raise ValueError("this isn't a Fernet key: 32 bytes in URL-safe base64") from None
        return key


class UnreadableSecretError(Exception):
    """Encrypted with a key that this process doesn't have."""


class Vault:
    def __init__(self, *keys: SecretStr) -> None:
        self._fernet = MultiFernet([Fernet(key.get_secret_value()) for key in keys])

    def seal(self, values: dict[str, str]) -> str:
        return self._fernet.encrypt(json.dumps(values).encode()).decode()

    def open(self, sealed: str) -> dict[str, str]:
        try:
            values: dict[str, str] = json.loads(self._fernet.decrypt(sealed))
        except InvalidToken:
            raise UnreadableSecretError from None
        return values


def vault_of(settings: VaultSettings) -> Vault | None:
    """None: no key is set, so there are no credentials and no webhooks."""
    if settings.credentials_key is None:
        return None
    old = [settings.credentials_old_key] if settings.credentials_old_key else []
    return Vault(settings.credentials_key, *old)
