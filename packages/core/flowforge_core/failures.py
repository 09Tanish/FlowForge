"""Why a step failed. The codes are stable: programs may depend on them."""

from enum import StrEnum


class FailureCode(StrEnum):
    INVALID_CONFIGURATION = "invalid_configuration"
    MISSING_INPUT = "missing_input"
    INVALID_INPUT_TYPE = "invalid_input_type"
    INPUT_TOO_LARGE = "input_too_large"
    INVALID_OUTPUT = "invalid_output"
    OUTPUT_TOO_LARGE = "output_too_large"
    UNSUPPORTED_NODE = "unsupported_node"
    NODE_FAILED = "node_failed"
    TIMEOUT = "timeout"
    LEASE_LOST = "lease_lost"  # The attempt was given up, and the step may be tried again.
    RECOVERY_LIMIT_EXCEEDED = "recovery_limit_exceeded"
    OUTCOME_UNKNOWN = "outcome_unknown"  # Trying again could repeat an outside effect.
    INTERNAL_ERROR = "internal_error"


class NodeError(Exception):
    """A step can't succeed. The message is shown to people, so it must never contain data."""

    def __init__(self, code: FailureCode, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
