"""Why a step failed, and what each failure means for another attempt.

The codes are stable: programs may depend on them. FAILURE_RULES is the only place that classifies
them, and docs/architecture/failure-classification.md shows it as a table.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType


class FailureCode(StrEnum):
    INVALID_CONFIGURATION = "invalid_configuration"
    MISSING_INPUT = "missing_input"
    INVALID_INPUT_TYPE = "invalid_input_type"
    INPUT_TOO_LARGE = "input_too_large"
    INVALID_OUTPUT = "invalid_output"
    OUTPUT_TOO_LARGE = "output_too_large"
    UNSUPPORTED_NODE = "unsupported_node"
    DEPENDENCY_UNAVAILABLE = "dependency_unavailable"  # A service couldn't be reached.
    RATE_LIMITED = "rate_limited"  # It refused the request without executing it.
    SERVICE_FAILED = "service_failed"  # Its own error. It may have done something before.
    AUTHENTICATION_FAILED = "authentication_failed"  # It refused the credential.
    NODE_FAILED = "node_failed"
    TIMEOUT = "timeout"
    LEASE_LOST = "lease_lost"  # The attempt was given up, and the step may be tried again.
    RECOVERY_LIMIT_EXCEEDED = "recovery_limit_exceeded"
    OUTCOME_UNKNOWN = "outcome_unknown"  # Trying again could repeat an outside effect.
    INTERNAL_ERROR = "internal_error"


class RunFailureCode(StrEnum):
    """Why a run failed, if it wasn't because of a step."""

    DEADLINE_EXCEEDED = "deadline_exceeded"


class FailureCategory(StrEnum):
    TEMPORARY = "temporary"  # A service has a problem that may go away by itself.
    TIMEOUT = "timeout"
    PERMANENT = "permanent"  # Something has to be corrected first.
    INVALID_INPUT = "invalid_input"
    INVALID_OUTPUT = "invalid_output"
    UNEXPECTED = "unexpected"  # An error that nobody expected, so nobody knows whether it stays.
    LOST = "lost"  # Nobody reported anything. That is no failure of the step.
    UNKNOWN_OUTCOME = "unknown_outcome"


class RetryRule(StrEnum):
    """Whether a retry policy may name the code."""

    DEFAULT = "default"  # Yes, and a policy without a list of its own means it.
    ON_REQUEST = "on_request"  # Only if the policy names it.
    NEVER = "never"


@dataclass(frozen=True)
class FailureRule:
    category: FailureCategory
    retry: RetryRule
    # A promise: whoever reports this code is certain that nothing happened outside FlowForge.
    # So even a step that must not be repeated may be tried again.
    nothing_happened: bool


def _rules() -> dict[FailureCode, FailureRule]:
    code, category, retry = FailureCode, FailureCategory, RetryRule
    return {
        code.DEPENDENCY_UNAVAILABLE: FailureRule(category.TEMPORARY, retry.DEFAULT, True),
        code.RATE_LIMITED: FailureRule(category.TEMPORARY, retry.DEFAULT, True),
        code.SERVICE_FAILED: FailureRule(category.TEMPORARY, retry.DEFAULT, False),
        code.TIMEOUT: FailureRule(category.TIMEOUT, retry.DEFAULT, False),
        code.NODE_FAILED: FailureRule(category.UNEXPECTED, retry.ON_REQUEST, False),
        code.AUTHENTICATION_FAILED: FailureRule(category.PERMANENT, retry.NEVER, True),
        code.INVALID_CONFIGURATION: FailureRule(category.PERMANENT, retry.NEVER, True),
        code.UNSUPPORTED_NODE: FailureRule(category.PERMANENT, retry.NEVER, True),
        code.INTERNAL_ERROR: FailureRule(category.UNEXPECTED, retry.NEVER, False),
        code.MISSING_INPUT: FailureRule(category.INVALID_INPUT, retry.NEVER, True),
        code.INVALID_INPUT_TYPE: FailureRule(category.INVALID_INPUT, retry.NEVER, True),
        code.INPUT_TOO_LARGE: FailureRule(category.INVALID_INPUT, retry.NEVER, True),
        code.INVALID_OUTPUT: FailureRule(category.INVALID_OUTPUT, retry.NEVER, False),
        code.OUTPUT_TOO_LARGE: FailureRule(category.INVALID_OUTPUT, retry.NEVER, False),
        code.LEASE_LOST: FailureRule(category.LOST, retry.NEVER, False),
        code.RECOVERY_LIMIT_EXCEEDED: FailureRule(category.LOST, retry.NEVER, False),
        code.OUTCOME_UNKNOWN: FailureRule(category.UNKNOWN_OUTCOME, retry.NEVER, False),
    }


FAILURE_RULES: Mapping[FailureCode, FailureRule] = MappingProxyType(_rules())
DEFAULT_RETRY_CODES = tuple(
    code for code, rule in FAILURE_RULES.items() if rule.retry is RetryRule.DEFAULT
)


def is_effect_unknown(code: FailureCode, *, repeatable: bool) -> bool:
    """Whether the attempt may have done something outside that must not be done twice.

    Then nothing may repeat the step by itself, and a person has to find out what happened.
    """
    if code is FailureCode.OUTCOME_UNKNOWN:
        return True
    return not (repeatable or FAILURE_RULES[code].nothing_happened)


def is_retryable(code: FailureCode, *, repeatable: bool) -> bool:
    """Whether a retry policy that names this code has any effect."""
    allowed = FAILURE_RULES[code].retry is not RetryRule.NEVER
    return allowed and not is_effect_unknown(code, repeatable=repeatable)


class NodeError(Exception):
    """A step can't succeed. The message is shown to people, so it must never contain data."""

    def __init__(self, code: FailureCode, message: str, *, not_before: float = 0) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.not_before = not_before  # Seconds that a service asked to be left alone.
