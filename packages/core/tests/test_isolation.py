"""The core has to stay usable without a server, a database, files or a clock."""

import ast
import importlib
import subprocess
import sys
from dataclasses import is_dataclass
from pathlib import Path

PACKAGE = Path(__file__).parents[1] / "flowforge_core"
ALLOWED = {
    "collections", "dataclasses", "datetime", "difflib", "enum", "flowforge_core", "heapq", "json",
    "math", "pydantic", "pydantic_core", "re", "types", "typing", "urllib",
}  # fmt: skip


def imports(path: Path) -> set[str]:
    found = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0 and node.module
            found.add(node.module)
    return found


def test_only_known_modules_are_imported() -> None:
    used = {name.split(".")[0] for path in PACKAGE.glob("*.py") for name in imports(path)}
    assert used <= ALLOWED


def test_no_decision_can_be_changed_afterwards() -> None:
    changeable = [
        f"{name}.{kind.__name__}"
        for name in (path.stem for path in PACKAGE.glob("*.py") if path.stem != "__init__")
        for kind in vars(importlib.import_module(f"flowforge_core.{name}")).values()
        if isinstance(kind, type) and is_dataclass(kind) and kind.__module__.endswith(f".{name}")
        if not kind.__dataclass_params__.frozen  # type: ignore[attr-defined]
    ]
    assert changeable == []


def test_nothing_reads_a_clock() -> None:
    """The core calculates with times. They have to come from its callers."""
    clocks = {"now", "utcnow", "today", "time", "monotonic", "perf_counter", "random"}
    used = {
        node.attr
        for path in PACKAGE.glob("*.py")
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        if isinstance(node, ast.Attribute)
    }
    assert not used & clocks


def test_nothing_opens_files() -> None:
    calls = {
        node.func.id
        for path in PACKAGE.glob("*.py")
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    }
    assert not calls & {"open", "exec", "eval", "compile", "__import__", "print", "input"}


def test_modules_do_not_import_each_other_in_circles() -> None:
    depends = {
        path.stem: {n.split(".")[1] for n in imports(path) if n.startswith("flowforge_core.")}
        for path in PACKAGE.glob("*.py")
    }
    while free := [name for name, needed in depends.items() if not needed & depends.keys()]:
        for name in free:
            del depends[name]
    assert not depends


def test_it_runs_without_the_rest_of_the_workspace() -> None:
    names = [path.stem for path in PACKAGE.glob("*.py") if path.stem != "__init__"]
    script = "import sys\n" + "\n".join(f"import flowforge_core.{name}" for name in names)
    script += "\nprint(*sys.modules)"
    result = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True, check=True, timeout=30
    )
    loaded = {name.split(".")[0] for name in result.stdout.split()}
    assert "flowforge_core" in loaded
    banned = {"fastapi", "starlette", "sqlalchemy", "asyncpg", "redis", "alembic", "httpx"}
    assert not loaded & (banned | {"flowforge_shared", "flowforge_api"})
