"""Reading and writing workflow definitions as text."""

import json
from typing import Any

from flowforge_core.definition import WorkflowDefinition


class InvalidJsonError(ValueError):
    """The text isn't usable JSON. The message never repeats the text."""


def parse_json(text: str | bytes) -> Any:
    """Parse strictly: a repeated key would otherwise silently drop the first value."""

    def unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        parsed = dict(pairs)
        if len(parsed) != len(pairs):
            raise InvalidJsonError("an object contains the same key twice")
        return parsed

    try:
        return json.loads(text, object_pairs_hook=unique)
    except json.JSONDecodeError as error:
        problem = f"{error.msg} at line {error.lineno}, column {error.colno}"
        raise InvalidJsonError(problem) from None
    except UnicodeDecodeError:
        raise InvalidJsonError("the text is not valid UTF-8") from None
    except RecursionError:
        raise InvalidJsonError("the document is nested too deeply") from None
    except InvalidJsonError:
        raise
    except ValueError:  # Python refuses to convert numbers with thousands of digits.
        raise InvalidJsonError("a number has too many digits") from None


def to_document(definition: WorkflowDefinition) -> dict[str, Any]:
    """Return plain dicts and lists, with every default filled in."""
    return definition.model_dump(mode="json")


def to_json(definition: WorkflowDefinition) -> str:
    """Return the canonical text: the same definition always gives exactly the same text."""
    return canonical_json(to_document(definition))


def canonical_json(value: object) -> str:
    """Write plain JSON values, always in the same way."""
    return json.dumps(
        value,
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    )
