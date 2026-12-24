"""The contract of the messages: docs/architecture/message-contracts.md

A message is a hint that a step may be ready. It never says what a step contains, and nobody acts
on it before PostgreSQL has confirmed it.
"""

from collections.abc import Mapping
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from flowforge_core.definition import Identifier

SCHEMA_VERSION = "1"

Problem = Literal["unsupported_version", "malformed"]


class UnreadableMessageError(Exception):
    def __init__(self, problem: Problem) -> None:
        super().__init__(problem)
        self.problem = problem


class StepMessage(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    run_id: UUID
    node_id: Identifier
    # The number that the attempt will get, so one more than the step has had. It makes every
    # message about an earlier attempt recognisable.
    attempt: Annotated[int, Field(ge=1, le=2**31 - 1)]

    @property
    def about(self) -> dict[str, object]:
        return {"run_id": self.run_id, "node_id": self.node_id, "attempt": self.attempt}

    def encode(self) -> dict[str, str]:
        return {"v": SCHEMA_VERSION} | {name: str(value) for name, value in self.about.items()}

    @classmethod
    def decode(cls, fields: Mapping[str, str]) -> Self:
        """Read a message, or raise UnreadableMessageError. Only the exact form is accepted."""
        version = fields.get("v")
        if version is not None and version != SCHEMA_VERSION:
            raise UnreadableMessageError("unsupported_version")
        try:
            message = cls.model_validate({k: v for k, v in fields.items() if k != "v"})
        except ValidationError:
            raise UnreadableMessageError("malformed") from None
        if message.encode() != fields:
            raise UnreadableMessageError("malformed")
        return message
