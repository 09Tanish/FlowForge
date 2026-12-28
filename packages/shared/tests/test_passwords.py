import pytest

from flowforge_shared import passwords


def test_a_password_is_recognised_and_never_readable() -> None:
    saved = passwords.hash_password("three blind mice")
    assert "blind" not in saved
    assert passwords.is_password("three blind mice", saved)
    assert not passwords.is_password("three blind Mice", saved)
    assert saved != passwords.hash_password("three blind mice"), "the salt differs"


def test_the_effort_is_saved_with_the_password(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(passwords, "COST", 2**14)
    saved = passwords.hash_password("three blind mice")
    monkeypatch.undo()
    assert passwords.is_password("three blind mice", saved)


@pytest.mark.parametrize(
    "password",
    ["short", "x" * 129, "Password1234", "aaaabbbbaaaa", "maria-is-the-best", "Flowforge!2026"],
)
def test_weak_passwords(password: str) -> None:
    assert passwords.why_weak(password, "maria")


def test_a_good_password() -> None:
    assert passwords.why_weak("correct horse battery", "maria") is None
