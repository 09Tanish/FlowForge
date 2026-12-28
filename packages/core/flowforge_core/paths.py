"""Paths into JSON: names and list positions with dots between them, such as `order.lines.0.price`.

An empty path means the whole value. A name that contains a dot can't be reached. Nothing is
evaluated.
"""

from typing import Annotated, Any

from pydantic import Field

Path = Annotated[str, Field(max_length=500)]


def find(value: Any, path: str) -> tuple[bool, Any]:
    """Return whether there is something at the path, and what."""
    for part in path.split(".") if path else ():
        if isinstance(value, dict) and part in value:
            value = value[part]
        elif isinstance(value, list) and part.isdecimal() and int(part) < len(value):
            value = value[int(part)]
        else:
            return False, None
    return True, value
