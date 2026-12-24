from uuid import UUID

import pytest

from flowforge_engine.messages import StepMessage, UnreadableMessageError

RUN = "6f1e8d0a-6f43-4d0b-9f0e-0f6f7a1f2b3c"
FIELDS = {"v": "1", "run_id": RUN, "node_id": "check_order", "attempt": "2"}


def test_a_message_has_exactly_these_fields() -> None:
    """Never a definition, an input, an output or a credential."""
    message = StepMessage(run_id=UUID(RUN), node_id="check_order", attempt=2)
    assert message.encode() == FIELDS
    assert StepMessage.decode(FIELDS) == message


@pytest.mark.parametrize("version", ["2", "0", "", "1.0", "x" * 10_000])
def test_another_version_is_recognised_whatever_else_it_contains(version: str) -> None:
    with pytest.raises(UnreadableMessageError) as raised:
        StepMessage.decode({"v": version, "something": "new"})
    assert raised.value.problem == "unsupported_version"


@pytest.mark.parametrize(
    "change",
    [
        {"v": None},
        {"run_id": None},
        {"run_id": "not-an-id"},
        {"run_id": RUN.upper()},
        {"run_id": f"{{{RUN}}}"},
        {"node_id": None},
        {"node_id": ""},
        {"node_id": "a b"},
        {"node_id": "x" * 65},
        {"node_id": "\ufffd"},  # What bytes that aren't text become.
        {"attempt": None},
        {"attempt": "0"},
        {"attempt": "-1"},
        {"attempt": "01"},
        {"attempt": "1.0"},
        {"attempt": " 1"},
        {"attempt": str(2**31)},
        {"input": "data has no place here"},
    ],
)
def test_anything_but_the_exact_form_is_malformed(change: dict[str, str | None]) -> None:
    fields = {k: v for k, v in (FIELDS | change).items() if v is not None}
    with pytest.raises(UnreadableMessageError) as raised:
        StepMessage.decode(fields)
    assert raised.value.problem == "malformed"
    assert raised.value.__context__ is None or raised.value.__suppress_context__


def test_an_empty_entry_is_malformed() -> None:
    with pytest.raises(UnreadableMessageError):
        StepMessage.decode({})
