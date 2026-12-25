"""An update from milestone 2B, with real containers of three releases on one database:

    uv run python tests/demos/upgrade.py /path/to/2b /path/to/2c3

Both are checkouts: `git worktree add --detach /path/to/2b b0cdf9b`, and a94df09 for 2C.3. Uses a
Compose project of its own, flowforge-upgrade, which is removed afterwards. With --keep it stays.
"""

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

from demonstrate import ENVIRONMENT, ORDER, ROOT, call, chain, check, compose, pages, submit, wait

PLACES = [argument for argument in sys.argv[1:] if not argument.startswith("--")]
RELEASES = {name: Path(place).resolve() for name, place in zip(("2B", "2C.3"), PLACES, strict=True)}
RELEASES["2C.4"] = ROOT
SERVICES = {"api": "api", "migrate": "api", "orchestrator": "engine", "worker": "engine"}
PROJECT = "flowforge-upgrade"
BUILD_FILES = os.environ.get("COMPOSE_FILE", "docker-compose.yml")
OWN_FILE = Path(tempfile.mkstemp(suffix=".yml")[1])
ENVIRONMENT |= {
    "COMPOSE_PROJECT_NAME": PROJECT,
    "COMPOSE_FILE": f"{ROOT}/docker-compose.yml:{OWN_FILE}",
    "API_RETRIES_ENABLED": "false",
}
# Every table with the columns that 2B had. So a new column doesn't count as a change.
COLUMNS: dict[str, str] = {}
FAILS = {"number": "A-1004", "total": "a lot"}
running: dict[str, str] = {}


def image(release: str, kind: str) -> str:
    return f"{PROJECT}-{release.lower().replace('.', '')}-{kind}"


def build(release: str) -> None:
    folder = RELEASES[release]
    project = image(release, "").rstrip("-")
    files = BUILD_FILES.replace(str(ROOT), str(folder))
    environment = ENVIRONMENT | {"COMPOSE_PROJECT_NAME": project, "COMPOSE_FILE": files}
    command = ["docker", "compose", "--env-file", ".env.example", "build", "api", "worker", "web"]
    done = subprocess.run(
        command, cwd=folder, env=environment, capture_output=True, text=True, check=False
    )
    if done.returncode:
        sys.exit(done.stderr)


def use(**releases: str) -> None:
    """Replace the containers of these services by those of a release. "-" stops them."""
    running.update(releases)
    kinds = {**SERVICES, "web": "web"}
    services = {
        name: {"image": image(running.get(name, "2C.4").replace("-", "2C.4"), kind)}
        for name, kind in kinds.items()
    }
    OWN_FILE.write_text(json.dumps({"services": services}))
    if stopped := [name for name, release in releases.items() if release == "-"]:
        compose("rm", "--stop", "--force", *stopped)
    if started := [name for name, release in releases.items() if release != "-"]:
        compose("up", "-d", "--wait", "--no-build", "--no-deps", *started)
    now = ", ".join(f"{name} {of}" for name, of in running.items() if of != "-")
    print(f"\nRunning: {now or 'nothing'}\n")


def migrate(release: str, target: str, how: str = "upgrade") -> str:
    """What Alembic answers, or an empty text if it worked."""
    command = ["docker", "compose", "--env-file", ".env.example", "run", "--rm", "--no-deps"]
    # The tag has to be that of the release, whatever the services use.
    command += ["migrate", "alembic", how, target]
    before = OWN_FILE.read_text()
    OWN_FILE.write_text(json.dumps({"services": {"migrate": {"image": image(release, "api")}}}))
    done = subprocess.run(
        command, cwd=ROOT, env=ENVIRONMENT, capture_output=True, text=True, check=False
    )
    OWN_FILE.write_text(before)
    return done.stdout + done.stderr if done.returncode else ""


def sql(query: str, database: str = "flowforge") -> str:
    psql = ("exec", "-T", "postgres", "psql", "-U", "flowforge", "-d", database, "-tAc")
    return compose(*psql, query)


def fingerprint(database: str = "flowforge") -> dict[str, str]:
    """A checksum of all rows of each table, except of what running processes report."""
    if not COLUMNS:
        tables = "SELECT table_name || ' ' || string_agg(column_name, ',' ORDER BY column_name) "
        tables += "FROM information_schema.columns WHERE table_schema = 'public' "
        tables += "AND table_name NOT IN ('workers', 'alembic_version') GROUP BY table_name"
        for line in sql(tables).splitlines():
            table, columns = line.split(" ")
            COLUMNS[table] = columns
    return {
        table: hashlib.sha256(
            sql(f"SELECT ({columns})::text FROM {table} ORDER BY 1", database).encode()  # noqa: S608
        ).hexdigest()[:12]
        for table, columns in COLUMNS.items()
    }


def works(what: str) -> None:
    """A workflow with a condition, and one that fails, from the draft to the end."""
    good = wait(submit(ORDER, {"number": "A-1001", "total": 1250}))
    bad = wait(submit(ORDER, FAILS))
    check(f"{what}: new runs end as they should", (good["state"], bad["state"]) == FINE)
    web = urllib.request.urlopen("http://localhost:13000/executions", timeout=30)
    check(f"{what}: the web interface answers", web.status == 200)


def look(what: str, ids: list[str]) -> None:
    for run_id in ids:
        call("GET", f"/runs/{run_id}")
        pages(f"/runs/{run_id}/steps")
        pages(f"/runs/{run_id}/events")
    call("GET", "/runs")
    check(f"{what}: the API shows every run from before", True)


FINE = ("succeeded", "failed")


def answer(method: str, path: str, body: object = None, **headers: str) -> tuple[int, str]:
    try:
        call(method, path, body, **headers)
    except urllib.error.HTTPError as refused:
        try:
            return refused.code, json.load(refused)["error"]["code"]
        except (ValueError, KeyError, TypeError):
            return refused.code, "?"
    return 200, ""


def stays_pending(run_id: str, seconds: float = 6) -> bool:
    time.sleep(seconds)
    return bool(call("GET", f"/runs/{run_id}")["state"] == "pending")


def cancelled_halfway(length: int = 60) -> str:
    """A run whose first steps have succeeded. The rest can be continued."""
    run_id = submit(chain("A long way", length), {})
    wait(run_id, steps=8)
    call("POST", f"/runs/{run_id}/cancel")
    return run_id


def old_data() -> list[str]:
    print("\n## 1. A database of milestone 2B\n")
    compose("up", "-d", "--wait", "postgres", "redis")
    check("the migrations of 2B work", migrate("2B", "head") == "")
    use(api="2B", orchestrator="2B", worker="2B", web="2B")
    ids = [submit(ORDER, {"number": f"A-{n}", "total": n}) for n in range(900, 1110, 10)]
    ids += [submit(ORDER, FAILS) for _ in range(5)]
    for run_id in ids:
        wait(run_id)
    ids.append(cancelled_halfway())
    use(orchestrator="-", worker="-")
    ids.append(submit(ORDER, {"number": "waits", "total": 1}))
    states = sql("SELECT state || ' ' || count(*) FROM runs GROUP BY state ORDER BY 1")
    print("Runs:", states.replace("\n", ", "), "\n")
    return ids


def migrations(ids: list[str]) -> None:
    print("\n## 2. Backup, then migrations 0005, 0006 and 0007 while the API of 2B runs\n")
    compose("exec", "-T", "postgres", "pg_dump", "-U", "flowforge", "-Fc", "-f", "2b.dump",
            "flowforge")  # fmt: skip
    before = fingerprint()
    print(
        "Checksums of all rows, in the columns of 2B:\n\n| Tables at |", *(f"{t} |" for t in before)
    )
    print("| --- |", *("--- |" for _ in before))
    print("| 0004 |", *(f"`{value}` |" for value in before.values()))
    for number in ("0005", "0006", "0007"):
        check_later = migrate("2C.4", number)
        after = fingerprint()
        print(f"| {number} |", *(f"`{value}` |" for value in after.values()))
        if check_later or after != before:
            sys.exit(f"{number} failed or changed something: {check_later}")
    print()
    check("every migration kept every row", True)
    look("2B on the tables of 0007", ids)
    use(orchestrator="2B", worker="2B")
    check("the run that waited goes on", wait(ids[-1])["state"] == "succeeded")
    works("2B on the tables of 0007")
    answers = [
        answer("POST", "/workflows", {**ORDER, "schema_version": 2}),
        answer("POST", f"/runs/{ids[-2]}/recovery", {"confirm": []}),
    ]
    check(f"2B knows neither format 2 nor recovery: {answers}", answers[1][0] == 404)


def in_order(ids: list[str]) -> None:
    print("\n## 3. Replacing one part after the other, with a run in progress each time\n")
    steps = (
        ("new workers", {"worker": "2C.4"}),
        ("new orchestrator", {"orchestrator": "2C.4"}),
        ("new API", {"api": "2C.4"}),
        ("new web interface", {"web": "2C.4"}),
    )
    for what, part in steps:
        going = submit(chain("On the way", 60), {}) if "api" not in part else None
        use(**part)
        if going:
            check(f"{what}: the run that was in progress ended", wait(going)["state"] == FINE[0])
        works(what)
    look("2C.4", ids)
    print("\nThe other way round, and with 2C.3:\n")
    for api, orchestrator, worker in (
        ("2C.4", "2B", "2B"),
        ("2C.4", "2C.4", "2B"),
        ("2C.4", "2B", "2C.4"),
        ("2C.3", "2C.3", "2C.3"),
        ("2C.4", "2C.3", "2C.3"),
        ("2C.3", "2C.4", "2C.4"),
        ("2C.4", "2C.4", "2C.3"),
        ("2C.4", "2C.3", "2C.4"),
    ):
        use(api=api, orchestrator=orchestrator, worker=worker)
        works(f"API {api}, orchestrator {orchestrator}, worker {worker}")


def closed(ids: list[str]) -> None:
    print("\n## 4. The new release with the closed switch\n")
    use(api="2C.4", orchestrator="2C.4", worker="2C.4", web="2C.4")
    failed, half = ids[-3], ids[-2]
    draft = answer("POST", "/workflows", {**ORDER, "schema_version": 2})
    check(f"format 2 is refused: {draft}", draft == (422, "invalid_format"))
    for run_id in (failed, half):
        refused = answer("POST", f"/runs/{run_id}/recovery", {"confirm": []})
        check(f"recovery is refused: {refused}", refused == (409, "retries_not_enabled"))
    obstacle = call("GET", f"/runs/{half}/recovery")["obstacle"]
    check(f"the preview says why: {obstacle}", obstacle == "retries_not_enabled")
    check("nothing of 2C is in the database", unused())


def unused() -> bool:
    query = (
        "SELECT (SELECT count(*) FROM runs WHERE recovers_run_id IS NOT NULL) + (SELECT count(*)"
    )
    query += " FROM steps WHERE state IN ('reused', 'waiting')) + (SELECT count(*) FROM "
    query += "workflow_versions WHERE definition->>'schema_version' = '2')"
    return sql(query) == "0"


def back_and_forth(ids: list[str]) -> None:
    print("\n## 5. Back to 2B, as long as the switch was never open\n")
    use(api="-", orchestrator="-", worker="-", web="-")
    before = fingerprint()
    refused = migrate("2C.4", "0004", "downgrade")
    check(f"undoing 0005 to 0007 works{refused[-300:]}", refused == "")
    check("and keeps every row", fingerprint() == before)
    use(api="2B", orchestrator="2B", worker="2B", web="2B")
    look("2B again", ids)
    works("2B again")
    check("and forward once more", migrate("2C.4", "head") == "")


def opened(ids: list[str]) -> str:
    print("\n## 6. The switch is opened, only in this throwaway stack\n")
    ENVIRONMENT["API_RETRIES_ENABLED"] = "true"
    half = ids[-2]
    for old in ("2B", "2C.3"):
        use(api="2C.4", orchestrator="2C.4", worker=old, web="2C.4")
        refused = answer("POST", f"/runs/{half}/recovery", {"confirm": []})
        check(f"a worker of {old} is there: {refused}", refused == (409, "workers_outdated"))
    check("no recovery run was created", unused())
    use(worker="2C.4", orchestrator="-")
    new = call("POST", f"/runs/{half}/recovery", {"confirm": []})
    print(f"\nRun `{half}` of 2B is continued by `{new['id']}`: {new['step_counts']}\n")
    print("Now old processes that the API can't see, or that were started later:\n")
    for old in ("2B", "2C.3"):
        use(orchestrator=old)
        works(f"an orchestrator of {old} executes other runs")
        check(f"and leaves the recovery run alone, orchestrator {old}", stays_pending(new["id"]))
    use(orchestrator="2C.4", worker="2B")
    works("a worker of 2B executes other runs")
    use(worker="2C.3")
    works("a worker of 2C.3 executes other runs")
    run = call("GET", f"/runs/{new['id']}")
    nothing = "succeeded" not in run["step_counts"] and "skipped" not in run["step_counts"]
    check(f"none of them executed or skipped a step: {run['step_counts']}", nothing)
    use(worker="2C.4")
    run = wait(new["id"])
    check(f"2C.4 finishes it: {run['step_counts']}", run["state"] == "succeeded")
    return str(new["id"])


def old_readers(new: str) -> None:
    print("\n## 7. Old API and old web interface, once a recovery run exists\n")
    paths = ("/runs", f"/runs/{new}", f"/runs/{new}/steps", f"/runs/{new}/events", "/operations")
    rows = []
    for release in ("2B", "2C.3", "2C.4"):
        use(api=release)
        rows.append(f"| {release} | {' | '.join(str(answer('GET', path)[0]) for path in paths)} |")
    print("| API |", *(f"`{path.replace(new, '{id}')}` |" for path in paths))
    print("| --- |", *("--- |" for _ in paths))
    print("\n".join(rows))
    print()


def no_way_back(new: str) -> None:
    print("\n## 8. The way back after that\n")
    before = fingerprint()
    # Compose writes lines of its own in between, in any order.
    output = migrate("2C.4", "0004", "downgrade").splitlines()
    refused = next((line for line in output if line.startswith("FAILED")), "It wasn't refused.")
    print(f"```text\n{refused}\n```\n")
    check("undoing the migrations is refused", "1 recovery runs" in refused)
    check("nothing was changed", fingerprint() == before)
    check("the tables are still those of 0007", "0007" in sql("SELECT * FROM alembic_version"))
    check("the run is still there", call("GET", f"/runs/{new}")["state"] == "succeeded")


def backups(new: str, ids: list[str]) -> None:
    print("\n## 9. Backup and restoration\n")
    postgres = ("exec", "-T", "postgres")
    login = ("-U", "flowforge")
    use(orchestrator="-", worker="-", api="-", web="-")
    now = fingerprint()
    compose(*postgres, "pg_dump", *login, "-Fc", "-f", "2c4.dump", "flowforge")
    # As a person would do it: into a new database, which then takes the place of the old one.
    compose(*postgres, "createdb", *login, "restored")
    compose(*postgres, "pg_restore", *login, "--exit-on-error", "-d", "restored", "2c4.dump")
    check("a backup with recovery runs can be restored, with every row",
          fingerprint("restored") == now)  # fmt: skip
    swap("restored")
    use(api="2C.4", orchestrator="2C.4", worker="2C.4", web="2C.4")
    chain_of = [run["id"] for run in call("GET", f"/runs?chain_of={new}")["items"]]
    check("the chain is complete", len(chain_of) == 2)
    works("2C.4 on the restored database")
    again = cancelled_halfway()
    following = call("POST", f"/runs/{again}/recovery", {"confirm": []})["id"]
    check("and continues runs", wait(following)["state"] == "succeeded")
    insert = "INSERT INTO runs (id, workflow_id, workflow_version, state, input, recovers_run_id, "
    insert += f"origin_run_id) SELECT '{uuid4()}', workflow_id, workflow_version, 'pending', input,"
    insert += f" id, id FROM runs WHERE id = '{ids[-1]}'"
    failed = subprocess.run(
        ["docker", "compose", "--env-file", ".env.example", *postgres, "psql", *login, "-c",
         insert],
        cwd=ROOT, env=ENVIRONMENT, capture_output=True, text=True, check=False,
    )  # fmt: skip
    check("its triggers were restored as well", 'violates "recovery_links"' in failed.stderr)

    print("\nThe only way back to 2B: the backup from before the migrations.\n")
    use(orchestrator="-", worker="-", api="-", web="-")
    compose(*postgres, "createdb", *login, "older")
    compose(*postgres, "pg_restore", *login, "--exit-on-error", "-d", "older", "2b.dump")
    swap("older")
    ENVIRONMENT["API_RETRIES_ENABLED"] = "false"
    use(api="2B", orchestrator="2B", worker="2B", web="2B")
    look("2B on its own backup", ids)
    check("the run that waited when it was made goes on", wait(ids[-1])["state"] == "succeeded")
    works("2B on its own backup")
    lost = answer("GET", f"/runs/{new}")
    check(f"what came after the backup is gone: {lost}", lost[0] == 404)


def swap(database: str) -> None:
    for query in (
        f"ALTER DATABASE flowforge RENAME TO replaced_by_{database}",
        f"ALTER DATABASE {database} RENAME TO flowforge",
    ):
        sql(query, "postgres")


def main() -> None:
    for release, folder in RELEASES.items():
        commit = ["git", "-C", str(folder), "log", "-1", "--format=%h"]
        done = subprocess.run(commit, capture_output=True, text=True, check=True)
        print(f"- {release}: `{done.stdout.strip()}`")
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(build, RELEASES))
    use()
    compose("down", "--volumes", "--remove-orphans")
    print()
    ids = old_data()
    steps: tuple[Callable[[list[str]], None], ...] = (migrations, in_order, closed, back_and_forth)
    for step in steps:
        step(ids)
    new = opened(ids)
    old_readers(new)
    no_way_back(new)
    backups(new, ids)
    if "--keep" not in sys.argv:
        compose("down", "--volumes", "--remove-orphans")
    OWN_FILE.unlink()


if __name__ == "__main__":
    main()
