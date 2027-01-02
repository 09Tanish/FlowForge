import base64
from typing import Any

import pytest
from cryptography.fernet import Fernet
from pydantic import ValidationError

from flowforge_shared.vault import VaultSettings, vault_of

OTHERS: dict[str, Any] = {
    "postgres_host": "db",
    "postgres_user": "u",
    "postgres_password": "p",
    "postgres_db": "d",
    "redis_host": "redis",
    "redis_password": "r",
}


def test_a_key_in_ordinary_base64_is_the_same_key() -> None:
    raw = b"\xfb\xff" * 16
    ordinary, url_safe = base64.b64encode(raw).decode(), base64.urlsafe_b64encode(raw).decode()
    assert "+" in ordinary
    assert "/" in ordinary
    vault = vault_of(VaultSettings(**OTHERS, credentials_key=ordinary))
    assert vault is not None
    assert Fernet(url_safe).decrypt(vault.seal({"token": "x"})) == b'{"token": "x"}'


def test_a_key_of_another_length_is_refused_without_showing_it() -> None:
    with pytest.raises(ValidationError, match="this isn't a Fernet key") as refused:
        VaultSettings(**OTHERS, credentials_key="c2hvcnQ+")
    assert "c2hvcnQ" not in str(refused.value)
