"""Saves passwords so that nobody can read them: scrypt, from the standard library."""

import base64
import hashlib
import hmac
import secrets

MIN_LENGTH, MAX_LENGTH = 12, 128
# 32 MiB and about 0.1 seconds for each attempt. Saved with each password, so they can be raised.
COST, BLOCK, PARALLEL = 2**15, 8, 1
_MEMORY = 64 * 1024 * 1024
# Long enough for the rule above and still guessed first. Compared without digits and signs.
_COMMON = frozenset(
    "password passwort qwertyuiop qwertz letmein welcome administrator iloveyou changeme "  # noqa: SIM905
    "flowforge admin secret abcdefghijkl dragon monkey".split()
)


def why_weak(password: str, name: str) -> str | None:
    """What a person has to change, or None."""
    if not MIN_LENGTH <= len(password) <= MAX_LENGTH:
        return f"A password has {MIN_LENGTH} to {MAX_LENGTH} characters."
    plain = password.casefold()
    if name.casefold() in plain:
        return "A password must not contain the name."
    letters = "".join(character for character in plain if character.isalpha())
    if len(set(plain)) < 5 or letters in _COMMON:  # noqa: PLR2004
        return "This password is too easy to guess."
    return None


def _derive(password: str, salt: bytes, cost: int, block: int, parallel: int) -> bytes:
    return hashlib.scrypt(
        password.encode(), salt=salt, n=cost, r=block, p=parallel, maxmem=_MEMORY, dklen=32
    )


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    derived = _derive(password, salt, COST, BLOCK, PARALLEL)
    parts = (base64.b64encode(part).decode() for part in (salt, derived))
    return "$".join(("scrypt", str(COST), str(BLOCK), str(PARALLEL), *parts))


def is_password(password: str, saved: str) -> bool:
    _, cost, block, parallel, salt, derived = saved.split("$")
    found = _derive(password, base64.b64decode(salt), int(cost), int(block), int(parallel))
    return hmac.compare_digest(found, base64.b64decode(derived))


# So that a name that doesn't exist takes as long as one that does.
NOBODY = hash_password(secrets.token_urlsafe())
