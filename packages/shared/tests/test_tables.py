from flowforge_core.failures import FailureCode
from flowforge_core.states import StepState
from flowforge_shared.tables import ERROR_CODES, STEP_STATES


def test_the_tables_accept_only_what_a_migration_has_allowed() -> None:
    """The core is ahead of them until milestone 2C.2. More values here need a migration first."""
    assert STEP_STATES == (
        "pending", "ready", "running", "succeeded", "failed", "skipped", "cancelled",
    )  # fmt: skip
    assert set(StepState) - set(STEP_STATES) == {"waiting", "reused"}
    assert ERROR_CODES == (
        "invalid_configuration", "missing_input", "invalid_input_type", "input_too_large",
        "invalid_output", "output_too_large", "unsupported_node", "node_failed", "timeout",
        "lease_lost", "recovery_limit_exceeded", "outcome_unknown", "internal_error",
    )  # fmt: skip
    assert set(FailureCode) - set(ERROR_CODES) == {
        "dependency_unavailable", "rate_limited", "service_failed", "authentication_failed",
    }  # fmt: skip
