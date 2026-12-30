"""Saves the database of an installation, proves a backup, and restores it into an empty server.

    uv run python infrastructure/backup/backup.py backup
    uv run python infrastructure/backup/backup.py verify backups/flowforge-20270101T020000Z
    uv run python infrastructure/backup/backup.py restore backups/… --project flowforge-new
    uv run python infrastructure/backup/backup.py in-progress

It works through the PostgreSQL container of a Compose project, so its programs have the right
version and no password is needed. A backup contains all inputs and outputs in plain text. It never
deletes anything, and never restores over data: docs/architecture/backup-restoration.md
"""

import argparse
import hashlib
import json
import os
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import IO, Any

from flowforge_core.builtin import BUILTIN_TYPES

ROOT = Path(__file__).resolve().parents[2]
DUMP, ABOUT = "database.dump", "about.json"
# So that every server writes a row in the same way, whatever its settings are.
SAME_TEXT = (
    "SET TimeZone = 'UTC'; SET DateStyle = 'ISO'; SET IntervalStyle = 'postgres'; "
    "SET extra_float_digits = 1; SET bytea_output = 'hex';"
)
TABLES = "SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY 1;"
IN_PROGRESS = """
SELECT r.id, w.name, s.node_id, n.value ->> 'type', n.value ->> 'type_version', s.state
FROM runs r
JOIN steps s ON s.run_id = r.id
JOIN workflow_versions v ON v.workflow_id = r.workflow_id AND v.version = r.workflow_version
JOIN workflows w ON w.id = r.workflow_id
CROSS JOIN LATERAL jsonb_array_elements(v.definition::jsonb -> 'nodes') n
WHERE r.state IN ('pending', 'running') AND n.value ->> 'id' = s.node_id
  AND s.state IN ('pending', 'ready', 'running', 'waiting')
ORDER BY r.created_at, s.node_id;
"""


class FailedError(Exception):
    """Something that a person has to know. The message is all they need."""


class Database:
    """The PostgreSQL container of a Compose project."""

    def __init__(self, project: str, env_file: str, name: str = "") -> None:
        self.project = project
        self._name = name or '"$POSTGRES_DB"'
        compose = ("docker", "compose", "-p", project, "--env-file", env_file)
        self._inside = (*compose, "exec", "-T", "postgres", "sh", "-c")

    def command(self, program: str, options: str, *, names_it: bool = True) -> list[str]:
        """The user and the database are those of the container."""
        about = f'-U "$POSTGRES_USER" -d {self._name}' if names_it else ""
        return [*self._inside, f"exec {program} {about} {options}"]

    def run(self, program: str, options: str = "", given: IO[bytes] | str | None = None) -> str:
        done = subprocess.run(
            self.command(program, options),
            cwd=ROOT,
            input=given.encode() if isinstance(given, str) else None,
            stdin=given if not isinstance(given, str) else None,
            capture_output=True,
            check=False,
        )
        if done.returncode:
            raise FailedError(f"{program} in {self.project}: {done.stderr.decode().strip()}")
        return done.stdout.decode().strip()

    def query(self, sql: str) -> str:
        return self.run("psql", "-XqtA -F '\t' -v ON_ERROR_STOP=1", sql)


class Snapshot:
    """One moment of the database, for as long as this is open."""

    def __init__(self, database: Database) -> None:
        self._process = subprocess.Popen(
            database.command("psql", "-XqtA -F '\t' -v ON_ERROR_STOP=1"),
            cwd=ROOT,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            encoding="utf-8",
        )
        self.ask(f"{SAME_TEXT} BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;")
        (self.name,) = self.ask("SELECT pg_export_snapshot();")

    def ask(self, sql: str) -> list[str]:
        assert self._process.stdin and self._process.stdout  # noqa: S101 - both are pipes
        self._process.stdin.write(f"{sql}\n\\echo <end>\n")
        self._process.stdin.flush()
        lines: list[str] = []
        for line in self._process.stdout:
            if line == "<end>\n":
                return lines
            lines.append(line.rstrip("\n"))
        raise FailedError("PostgreSQL ended the connection")

    def contents(self) -> dict[str, Any]:
        """The number of rows of each table, and a number that differs if any value differs."""
        found = {}
        for table in self.ask(TABLES):
            rows = (
                f'SELECT count(*), coalesce(sum(hashtextextended(t::text, 0)), 0) FROM "{table}" t;'  # noqa: S608 - a name from PostgreSQL
            )
            count, checksum = self.ask(rows)[0].split("\t")
            found[table] = {"rows": int(count), "checksum": checksum}
        return found

    def close(self) -> None:
        self._process.kill()
        self._process.communicate()


def checksum_of(file: Path) -> str:
    with file.open("rb") as content:
        return hashlib.file_digest(content, "sha256").hexdigest()


def contents_of(database: Database) -> dict[str, Any]:
    snapshot = Snapshot(database)
    try:
        return snapshot.contents()
    finally:
        snapshot.close()


def backup(database: Database, output: Path) -> Path:
    """Everybody may go on working, but the schema mustn't change meanwhile."""
    created = datetime.now(UTC)
    folder = output / f"{database.project}-{created:%Y%m%dT%H%M%SZ}"
    unfinished = folder.with_name(f"{folder.name}.unfinished")
    unfinished.mkdir(parents=True, mode=0o700)
    began = time.monotonic()
    snapshot = Snapshot(database)
    try:
        dump = unfinished / DUMP
        with os.fdopen(os.open(dump, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as file:
            options = f"--format=custom --no-owner --snapshot={snapshot.name}"
            done = subprocess.run(
                database.command("pg_dump", options),
                cwd=ROOT,
                stdin=subprocess.DEVNULL,
                stdout=file,
                stderr=subprocess.PIPE,
                check=False,
            )
            file.flush()
            os.fsync(file.fileno())
        if done.returncode:
            raise FailedError(f"pg_dump: {done.stderr.decode().strip()}")
        dumped = time.monotonic()
        about = {
            "created_at": created.isoformat(),
            "commit": commit(),
            "migration": snapshot.ask("SELECT version_num FROM alembic_version;")[0],
            "postgres": snapshot.ask("SHOW server_version;")[0],
            "dump_seconds": round(dumped - began, 1),
            "size_bytes": dump.stat().st_size,
            "sha256": checksum_of(dump),
            "tables": snapshot.contents(),
        }
    finally:
        snapshot.close()
    (unfinished / ABOUT).write_text(json.dumps(about, indent=2) + "\n", encoding="utf-8")
    unfinished.rename(folder)  # A folder with its final name is complete.
    verify(database, folder)
    return folder


def commit() -> str:
    try:
        done = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True
        )
    except (OSError, subprocess.CalledProcessError):
        return "unknown"
    return done.stdout.strip()


def verify(database: Database, folder: Path) -> dict[str, Any]:
    """The file is the one that was written, and PostgreSQL can read what is in it."""
    try:
        about: dict[str, Any] = json.loads((folder / ABOUT).read_text(encoding="utf-8"))
        checksum = checksum_of(folder / DUMP)
    except (OSError, ValueError) as error:
        raise FailedError(f"{folder} isn't a complete backup: {error}") from None
    if checksum != about["sha256"]:
        raise FailedError(f"{folder / DUMP} is damaged: its checksum isn't the one of the backup")
    with (folder / DUMP).open("rb") as file:
        done = subprocess.run(
            database.command("pg_restore", "--list", names_it=False),
            cwd=ROOT,
            stdin=file,
            capture_output=True,
            check=False,
        )
    if done.returncode:
        raise FailedError(f"pg_restore can't read it: {done.stderr.decode().strip()}")
    listed = done.stdout.decode()
    if missing := [
        table for table in about["tables"] if f"TABLE DATA public {table} " not in listed
    ]:
        raise FailedError(f"The backup has no data of {', '.join(missing)}")
    return about


def restore(database: Database, folder: Path) -> dict[str, Any]:
    """All or nothing, only into an empty database, and every row is compared."""
    about = verify(database, folder)
    if database.query(TABLES):
        raise FailedError(
            f"The database of {database.project} isn't empty. Restore into a new project."
        )
    major = about["postgres"].split(".")[0]
    if (found := database.query("SHOW server_version;")).split(".")[0] != major:
        raise FailedError(f"The backup is of PostgreSQL {major}, and this server is {found}")
    with (folder / DUMP).open("rb") as file:
        database.run("pg_restore", "--exit-on-error --single-transaction --no-owner", file)
    restored = contents_of(database)
    if different := [t for t, rows in about["tables"].items() if restored.get(t) != rows]:
        raise FailedError(f"Restored, but these tables differ: {', '.join(different)}")
    return about


def in_progress(database: Database) -> list[dict[str, str]]:
    """Steps that haven't ended and must not be executed twice, of runs that haven't ended.

    After a restoration, one that is `ready` or `pending` may have been executed after the backup.
    """
    found = []
    names = ("run_id", "workflow", "node", "type", "version", "state")
    for line in database.query(IN_PROGRESS).splitlines():
        step = dict(zip(names, line.split("\t"), strict=True))
        known = step["type"] in BUILTIN_TYPES.names
        versions = BUILTIN_TYPES.versions(step["type"]) if known else {}
        kind = versions.get(int(step["version"]))
        if kind is None or not kind.repeatable:  # Who knows what an unknown one does.
            found.append(step)
    return found


def main() -> int:
    parser = argparse.ArgumentParser(description="Backup and restoration of FlowForge")
    commands = parser.add_subparsers(dest="command", required=True)
    for name, needs_folder in (
        ("backup", False),
        ("verify", True),
        ("restore", True),
        ("in-progress", False),
    ):
        command = commands.add_parser(name)
        command.add_argument("--project", default="flowforge", help="Name of the Compose project")
        command.add_argument("--env-file", default=".env")
        if needs_folder:
            command.add_argument("folder", type=Path)
        if name == "backup":
            command.add_argument("--output", type=Path, default=ROOT / "backups")
    chosen = parser.parse_args()
    database = Database(chosen.project, chosen.env_file)
    began = time.monotonic()
    try:
        if chosen.command == "in-progress":
            steps = in_progress(database)
            for step in steps:
                print("\t".join(step.values()))
            print(
                f"{len(steps)} steps with effects outside FlowForge haven't ended", file=sys.stderr
            )
            return 0
        if chosen.command == "backup":
            folder = backup(database, chosen.output.resolve())
            print(f"Saved in {folder}. It contains all inputs and outputs in plain text.")
        elif chosen.command == "verify":
            about = verify(database, chosen.folder)
            print(f"Complete and readable, from {about['created_at']}, commit {about['commit']}")
        else:
            about = restore(database, chosen.folder)
            rows = sum(table["rows"] for table in about["tables"].values())
            print(f"Restored and compared: {rows} rows, migration {about['migration']}")
    except FailedError as error:
        print(f"FAILED: {error}", file=sys.stderr)
        return 1
    print(f"{time.monotonic() - began:.1f} s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
