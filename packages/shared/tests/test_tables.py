from flowforge_core.states import StepState
from flowforge_shared.tables import ERROR_CODES


def test_the_tables_accept_only_what_a_migration_has_allowed() -> None:
    """They take their lists from the core. More values there need a migration first."""
    assert tuple(StepState) == (
        "pending", "ready", "running", "waiting", "succeeded", "failed", "reused", "skipped",
        "cancelled",
    )  # fmt: skip
    assert ERROR_CODES == (
        "invalid_configuration", "missing_input", "invalid_input_type", "input_too_large",
        "invalid_output", "output_too_large", "unsupported_node", "dependency_unavailable",
        "rate_limited", "service_failed", "authentication_failed", "node_failed", "timeout",
        "lease_lost", "recovery_limit_exceeded", "outcome_unknown", "internal_error",
    )  # fmt: skip
