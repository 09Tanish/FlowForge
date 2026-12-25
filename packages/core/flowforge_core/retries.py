"""When a failed step is tried again, and why not.

Nothing here reads a clock or draws a random number: the caller supplies both. Use decide_failure()
and decide_loss() in planning.py, which take the policy and the contract from the plan.
docs/architecture/retry-policy.md explains the rules.
"""

from dataclasses import dataclass
from enum import StrEnum
from math import isfinite
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationInfo, field_validator

from flowforge_core.failures import (
    DEFAULT_RETRY_CODES,
    FAILURE_RULES,
    FailureCode,
    RetryRule,
    is_effect_unknown,
)

MAX_RETRIES = 10
MAX_DELAY_SECONDS = 86_400  # A day.
MAX_TIME_SECONDS = 604_800  # A week.

DelaySeconds = Annotated[int, Field(ge=1, le=MAX_DELAY_SECONDS)]
# Only its form. Validation knows the codes, so that a new code needs no new format.
CodeName = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")]


class RetryPolicy(BaseModel):
    """What a workflow says about the retries of one node. Without a policy there are none."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True, hide_input_in_errors=True)

    max_retries: Annotated[int, Field(ge=1, le=MAX_RETRIES)]
    initial_delay_seconds: DelaySeconds = 5
    max_delay_seconds: DelaySeconds = Field(default=300, validate_default=True)
    multiplier: Annotated[int, Field(ge=1, le=10)] = 2
    jitter: Literal["full", "none"] = "full"
    give_up_after_seconds: Annotated[int, Field(ge=1, le=MAX_TIME_SECONDS)] = Field(
        default=3_600, validate_default=True
    )
    on: tuple[CodeName, ...] = Field(
        default=tuple(code.value for code in DEFAULT_RETRY_CODES),
        min_length=1,
        max_length=20,
        json_schema_extra={"uniqueItems": True},
    )

    @field_validator("max_delay_seconds", "give_up_after_seconds")
    @classmethod
    def leave_time_for_the_first_delay(cls, value: int, info: ValidationInfo) -> int:
        # Missing if it is wrong itself, which is reported there.
        if value < info.data.get("initial_delay_seconds", 0):
            raise ValueError(f"{value} is shorter than initial_delay_seconds")
        return value

    @field_validator("on")
    @classmethod
    def name_each_code_once(cls, codes: tuple[str, ...]) -> tuple[str, ...]:
        if len(set(codes)) != len(codes):
            raise ValueError("a failure code is listed twice")
        return codes


class FinalReason(StrEnum):
    """Why there is no further attempt. The code says what went wrong, and this what follows."""

    PERMANENT = "permanent"  # Another attempt can't change it.
    OUTCOME_UNKNOWN = "outcome_unknown"  # Another attempt could repeat an outside effect.
    NOT_IN_POLICY = "not_in_policy"  # The workflow asks for no retry after this failure.
    RETRIES_EXHAUSTED = "retries_exhausted"
    TIME_EXHAUSTED = "time_exhausted"
    LOSSES_EXHAUSTED = "losses_exhausted"
    RUN_ALREADY_FAILED = "run_already_failed"  # Because of another step.

    @property
    def needs_investigation(self) -> bool:
        """Whether a person has to find out what happened before anything is repeated."""
        return self is FinalReason.OUTCOME_UNKNOWN


@dataclass(frozen=True)
class Retry:
    delay_seconds: float


def why_not_retryable(
    policy: RetryPolicy | None, code: FailureCode, *, repeatable: bool
) -> FinalReason | None:
    """What excludes a retry whatever the counters say. None: it depends on them."""
    if code is FailureCode.LEASE_LOST:
        raise ValueError("nobody reports a lost attempt, so another rule decides about it")
    if is_effect_unknown(code, repeatable=repeatable):
        return FinalReason.OUTCOME_UNKNOWN
    if code is FailureCode.RECOVERY_LIMIT_EXCEEDED:
        return FinalReason.LOSSES_EXHAUSTED
    if FAILURE_RULES[code].retry is RetryRule.NEVER:
        return FinalReason.PERMANENT
    if policy is None or code not in policy.on:
        return FinalReason.NOT_IN_POLICY
    return None


def next_retry(
    policy: RetryPolicy, *, retries: int, elapsed: float, chance: float, not_before: float = 0
) -> Retry | FinalReason:
    """Decide from what is used up already: the retries, and the seconds since the first start.

    The chance is a random number from 0 to 1. A service may say that it wants no request before
    some seconds have passed. Then the delay is added to them.
    """
    if not 0 <= chance <= 1:
        raise ValueError("the chance has to be a number from 0 to 1")
    if not isfinite(elapsed) or not isfinite(not_before) or not_before < 0:
        raise ValueError("the times have to be finite, and not_before can't be negative")
    if retries >= policy.max_retries:
        return FinalReason.RETRIES_EXHAUSTED
    # If someone sets the clock back, the time that is left must not grow.
    left = policy.give_up_after_seconds - max(elapsed, 0)
    if left <= 0 or not_before > left:
        return FinalReason.TIME_EXHAUSTED
    longest = longest_delay(policy, retries)
    delay = longest * chance if policy.jitter == "full" else longest
    return Retry(float(min(not_before + delay, left)))


def longest_delay(policy: RetryPolicy, retries: int) -> int:
    """The longest delay before the next retry, after so many retries."""
    if not 0 <= retries < policy.max_retries:  # So the power can't grow without a limit.
        raise ValueError("the policy has no such retry")
    return min(policy.max_delay_seconds, policy.initial_delay_seconds * policy.multiplier**retries)


def why_not_again_after_loss(
    *, attempt: int, retries: int, repeatable: bool, max_losses: int
) -> FinalReason | None:
    """Decide after an attempt that nobody ended. None: the step starts again at once.

    Only lost attempts count here. The ones that were followed by a retry have their own limit.
    """
    if not repeatable:
        return FinalReason.OUTCOME_UNKNOWN
    return FinalReason.LOSSES_EXHAUSTED if attempt - retries >= max_losses else None


def most_starts(policy: RetryPolicy | None, max_losses: int) -> int:
    """How often a step can start, whatever happens in between.

    Each start after the first follows a retry, or a loss that wasn't the last allowed one.
    """
    return (policy.max_retries if policy else 0) + max_losses
