"""How validation reports what is wrong, so that an editor can show it in the right place."""

from dataclasses import dataclass
from enum import StrEnum


class Severity(StrEnum):
    ERROR = "error"  # The workflow can't run.
    WARNING = "warning"  # It can run, but something deserves attention.


class IssueCode(StrEnum):
    """Stable. A code may be added, but never renamed or given another meaning."""

    INVALID_JSON = "invalid_json"
    UNSUPPORTED_SCHEMA_VERSION = "unsupported_schema_version"
    INVALID_FORMAT = "invalid_format"
    EMPTY_WORKFLOW = "empty_workflow"
    NO_START = "no_start"
    DUPLICATE_NODE_ID = "duplicate_node_id"
    UNKNOWN_NODE_TYPE = "unknown_node_type"
    UNSUPPORTED_NODE_VERSION = "unsupported_node_version"
    OUTDATED_NODE_VERSION = "outdated_node_version"
    INVALID_SETTING = "invalid_setting"
    MISSING_INPUT = "missing_input"
    UNREACHABLE_NODE = "unreachable_node"
    CYCLE = "cycle"
    DUPLICATE_EDGE_ID = "duplicate_edge_id"
    UNKNOWN_SOURCE_NODE = "unknown_source_node"
    UNKNOWN_TARGET_NODE = "unknown_target_node"
    UNKNOWN_OUTPUT_PORT = "unknown_output_port"
    UNKNOWN_INPUT_PORT = "unknown_input_port"
    START_HAS_INPUT = "start_has_input"
    SELF_CONNECTION = "self_connection"
    DUPLICATE_CONNECTION = "duplicate_connection"
    TOO_MANY_CONNECTIONS = "too_many_connections"
    INCOMPATIBLE_TYPES = "incompatible_types"
    UNKNOWN_FAILURE_CODE = "unknown_failure_code"
    FAILURE_NOT_RETRYABLE = "failure_not_retryable"
    RETRY_WITHOUT_EFFECT = "retry_without_effect"
    UNKNOWN_CREDENTIAL = "unknown_credential"  # Only the server can know it.


@dataclass(frozen=True)
class Issue:
    code: IssueCode
    message: str
    location: tuple[str | int, ...] = ()  # Keys and indexes from the top of the document.
    nodes: tuple[str, ...] = ()
    edges: tuple[str, ...] = ()
    hint: str | None = None
    severity: Severity = Severity.ERROR

    @property
    def path(self) -> str:
        """The location as a JSON Pointer (RFC 6901), such as /nodes/3/settings/field."""
        parts = (str(part).replace("~", "~0").replace("/", "~1") for part in self.location)
        return "".join(f"/{part}" for part in parts)


@dataclass(frozen=True)
class ValidationResult:
    issues: tuple[Issue, ...] = ()

    @classmethod
    def of(cls, issues: list[Issue]) -> "ValidationResult":
        """Sort by place in the document, then by code, so that the order never varies."""

        def order(issue: Issue) -> tuple[object, ...]:
            place = tuple(
                (0, part, "") if isinstance(part, int) else (1, 0, part) for part in issue.location
            )
            return place, issue.code, issue.message

        return cls(tuple(sorted(issues, key=order)))

    @property
    def is_valid(self) -> bool:
        return all(issue.severity is not Severity.ERROR for issue in self.issues)


class InvalidWorkflowError(ValueError):
    """An operation needs a valid workflow and got another one."""

    def __init__(self, result: ValidationResult) -> None:
        super().__init__("the workflow is not valid")
        self.result = result
