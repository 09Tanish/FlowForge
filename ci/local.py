#!/usr/bin/env python3
"""Runs this project's checks on your own machine. The steps are in ci/steps.toml.

    python ci/local.py ci-local            the quick checks
    python ci/local.py ci-full             everything that can run on one machine
    python ci/local.py lint test-unit      only these groups
    python ci/local.py ci-full --only database
    python ci/local.py changes --base origin/main    which parts a change touches
    python ci/local.py clean               removes what this program made

Exit code: 0 everything ran and passed, 1 something failed, 2 nothing failed, but something
was skipped or could not run. Only 0 means "tested". Reports: .ci-local/report.md and .json.

Needs Python 3.11 and nothing else. Databases are throwaway containers with a random password,
reachable from this machine only. Steps do not see your environment variables, except the few
in KEEP, so a real database address or key on this machine never reaches a test.
"""

import argparse
import contextlib
import fnmatch
import json
import os
import platform
import re
import secrets
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import tomllib

ROOT = Path(__file__).resolve().parent.parent
WORK = ROOT / ".ci-local"
WINDOWS = os.name == "nt"
KEEP = re.compile(
    r"(PATH|PATHEXT|HOME|USER|USERNAME|USERPROFILE|LOGNAME|SHELL|LANG|LC_\w+|TERM|TZ|TMP|TEMP|TMPDIR"
    r"|SYSTEMROOT|SYSTEMDRIVE|WINDIR|COMSPEC|APPDATA|LOCALAPPDATA|PROGRAM\w*(\(X86\))?|PROCESSOR_\w+"
    r"|NUMBER_OF_PROCESSORS|OS|XDG_\w+|HTTPS?_PROXY|NO_PROXY|ALL_PROXY|\w*CA_(BUNDLE|CERTS?)|SSL_CERT_\w+"
    r"|PIP_CERT|DOCKER_(HOST|CONFIG|CONTEXT|CERT_PATH|TLS_VERIFY)|PLAYWRIGHT_BROWSERS_PATH|CI|RUNNER_TEMP)",
    re.IGNORECASE,
)
NOT_POSSIBLE = 75  # exit code of a program that cannot do its work here; EX_TEMPFAIL of Unix
LIVE, STOPPED = set(), threading.Event()
MARKS = {"passed": "ok", "failed": "FAILED", "skipped tests": "SKIPPED TESTS", "could not run": "COULD NOT RUN"}


class Unavailable(Exception):
    """Something that a step needs is missing on this machine."""


class ServerFailed(Exception):
    """The project's own server did not start. That is a failure, not a missing tool."""


def git(*args):
    done = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True)
    return done.stdout.strip() if done.returncode == 0 else ""


def find_python(version):
    if f"{sys.version_info.major}.{sys.version_info.minor}" == version:
        return sys.executable
    if found := shutil.which(f"python{version}"):
        return found
    if WINDOWS and shutil.which("py"):
        done = subprocess.run(["py", f"-{version}", "-c", "import sys; print(sys.executable)"],
                              capture_output=True, text=True)
        if done.returncode == 0:
            return done.stdout.strip()
    raise Unavailable(f"Python {version} is not installed")


def docker(*args, check=True):
    done = subprocess.run(["docker", *args], capture_output=True, text=True)
    if check and done.returncode:
        raise Unavailable("docker " + args[0] + ": " + (done.stderr.strip().splitlines() or ["failed"])[-1])
    return done.stdout.strip()


class Services:
    """Throwaway containers. Every step that names a service gets a new, empty one."""

    def __init__(self, config, label):
        self.config, self.label, self.running = config, label, []

    def start(self, name):
        if not shutil.which("docker"):
            raise Unavailable("Docker is not installed")
        docker("info", "--format", "ok")
        service, password = self.config[name], secrets.token_hex(12)
        args = ["run", "-d", "--rm", "--label", self.label, "-p", f"127.0.0.1::{service['port']}"]
        for key, value in service.get("env", {}).items():
            args += ["-e", f"{key}={value.replace('{password}', password)}"]
        for option in service.get("options", []):
            args.append(option.replace("{root}", str(ROOT)))
        container = docker(*args, service["image"], *service.get("command", []))
        self.running.append(container)
        port = docker("port", container, str(service["port"])).splitlines()[0].rsplit(":", 1)[1]
        values = {f"{name}.port": port, f"{name}.password": password, f"{name}.id": container}
        if "ready" not in service:  # the step waits by itself
            return values
        for _ in range(90):
            ready = subprocess.run(["docker", "exec", container, *shlex.split(service["ready"])], capture_output=True)
            if ready.returncode == 0:
                return values
            time.sleep(1)
        raise Unavailable(f"the service {name} did not start: " + docker("logs", "--tail", "3", container, check=False))

    def stop(self):
        while self.running:
            docker("rm", "-f", "-v", self.running.pop(), check=False)


def fill(text, values):
    """Replaces {name}. An unknown name is a mistake in steps.toml and must not pass silently."""
    return re.sub(r"\{([\w.]+)\}", lambda found: str(values[found[1]]), text)


def step_environment(step, values):
    env = {key: value for key, value in os.environ.items() if KEEP.fullmatch(key)}
    tools = [WORK / "venv" / step.get("venv", "main") / ("Scripts" if WINDOWS else "bin")]
    tools += [ROOT / folder for folder in step.get("path", [])]
    env["PATH"] = os.pathsep.join([*map(str, tools), env.get("PATH", "")])
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env.update({key: fill(value, values) for key, value in step.get("env", {}).items()})
    return env


def stop(process):
    """Ends a program with everything that it started."""
    if WINDOWS:
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)], capture_output=True)
    else:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)
    process.wait()


def run_command(command, step, values, env, log):
    folder, words = ROOT / step.get("cwd", "."), [fill(word, values) for word in shlex.split(command)]
    if words[0] == "cd" and words[2] == "&&":  # for one command in another folder of the repository
        folder, words = ROOT / words[1], words[3:]
    program = shutil.which(words[0], path=env["PATH"])
    if not program:
        raise Unavailable(f"{words[0]} is not installed")
    log.write(f"\n$ {command}\n".encode())
    log.flush()
    process = subprocess.Popen([program, *words[1:]], cwd=folder, env=env, stdout=log,
                               stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=not WINDOWS)
    LIVE.add(process)
    try:
        return process.wait(timeout=step.get("timeout", 1800))
    except BaseException as reason:  # also Ctrl+C: nothing may stay behind
        stop(process)
        if isinstance(reason, subprocess.TimeoutExpired):
            log.write(f"\nStopped after {step.get('timeout', 1800)} seconds.\n".encode())
            return 124
        raise
    finally:
        LIVE.discard(process)


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


@contextlib.contextmanager
def servers(step, values, env, log):
    """Programs that must run during the step, such as the API for browser tests."""
    running, direct = [], urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        for server in step.get("servers", []):
            words = [fill(word, values) for word in shlex.split(server["run"])]
            program = shutil.which(words[0], path=env["PATH"])
            if not program:
                raise Unavailable(f"{words[0]} is not installed")
            process = subprocess.Popen([program, *words[1:]], cwd=ROOT / server.get("cwd", "."), env=env, stdout=log,
                                       stderr=log, stdin=subprocess.DEVNULL, start_new_session=not WINDOWS)
            running.append(process)
            for _ in range(server.get("wait", 90)):
                try:
                    direct.open(fill(server["ready"], values), timeout=2).close()
                    break
                except OSError:
                    if process.poll() is not None:
                        break
                    time.sleep(1)
            else:
                process.kill()
            if process.poll() is not None:
                raise ServerFailed(f"the server did not start: {server['run']}")
        yield
    finally:
        for process in reversed(running):
            stop(process)


def counts(text):
    """Passed and skipped tests, as pytest, unittest, vitest, playwright and node report them."""
    text = re.sub(r"\x1b\[[0-9;]*m", "", text)
    text = re.sub(r"(?m)^\$ .*$", "", text)  # the commands themselves
    # Lines that begin with a count. Programs under test can also say "150 passed" somewhere in a sentence.
    summary = "\n".join(re.findall(r"(?m)^[\s=]*(?:Tests\s+)?\d+ [a-z].*$", text))
    skipped = sum(int(n) for n in re.findall(r"\b(\d+) (?:skipped|todo|did not run)\b", summary))
    skipped += sum(int(n) for n in re.findall(r"\bskipped=(\d+)", text))
    skipped += sum(int(n) for n in re.findall(r"(?m)^(?:\S\s+)?(?:skipped|todo) (\d+)$", text))
    passed = sum(int(n) for n in re.findall(r"\b(\d+) passed\b", summary))
    passed += sum(int(n) for n in re.findall(r"(?m)^Ran (\d+) tests?", text))
    passed += sum(int(n) for n in re.findall(r"(?m)^(?:\S\s+)?pass (\d+)$", text))
    return passed, skipped


def run_step(step, config, label, number):
    started, services = time.time(), Services(config.get("services", {}), label)
    log_path = WORK / "logs" / f"{number:02d}-{re.sub(r'[^a-z0-9]+', '-', step['name'].lower()).strip('-')}.log"
    result = {"name": step["name"], "group": step["group"], "status": "passed", "log": str(log_path.relative_to(ROOT))}
    scratch = WORK / "tmp" / f"{number:02d}"
    shutil.rmtree(scratch, ignore_errors=True)
    scratch.mkdir(parents=True)
    values = {"root": ROOT, "work": WORK, "scratch": scratch, "null": os.devnull,
              "part": step.get("part", "1")}
    values |= {f"port{n}": free_port() for n in range(1, 4)}
    values |= {f"secret{n}": secrets.token_hex(16) for n in range(1, 4)}
    env = None
    with open(log_path, "wb") as log:
        try:
            if "python" in step:
                values["python"] = find_python(step["python"])
            for name in step.get("services", []):
                values |= services.start(name)
            env = step_environment(step, values)
            for command in step.get("cleanup", []):  # what a run that was killed left behind
                run_command(command, step, values, env, log)
            for command in step.get("prepare", []):
                if code := run_command(command, step, values, env, log):
                    raise ServerFailed(f"exit code {code}: {command[:160]}")
            with servers(step, values, env, log):
                for command in step["run"]:
                    if code := run_command(command, step, values, env, log):
                        if code == NOT_POSSIBLE:
                            raise Unavailable(f"it says so itself: {command[:160]}")
                        result |= {"status": "failed", "reason": f"exit code {code}: {command[:160]}"}
                        break
        except ServerFailed as reason:
            result |= {"status": "failed", "reason": str(reason)}
        except Unavailable as reason:
            result |= {"status": "could not run", "reason": str(reason)}
        finally:
            if env:
                for command in step.get("cleanup", []):
                    with contextlib.suppress(Unavailable):
                        run_command(command, step, values, env, log)
            services.stop()
    text = log_path.read_text("utf-8", "replace")
    result["passed_tests"], result["skipped_tests"] = counts(text)
    allowed = step.get("allowed_skips", 0)
    if result["status"] == "passed" and result["skipped_tests"] > allowed:
        result |= {"status": "skipped tests", "reason": f"{result['skipped_tests']} skipped, {allowed} expected"}
    elif result["skipped_tests"]:
        result["note"] = f"{result['skipped_tests']} skipped: {step.get('skip_reason', 'see the log')}"
    result["seconds"] = round(time.time() - started, 1)
    if result["status"] == "passed" and not step.get("keep"):
        shutil.rmtree(scratch, ignore_errors=True)
    return result


def touched(files, areas):
    """The areas of the changed files. A file outside every area counts for all of them.

    Documents count for nothing, except a document that an area names, because tests read it.
    """
    names, found = [name for name in areas if name != "docs"], set()
    for file in files:
        matches = {name for name, patterns in areas.items() if any(matches_pattern(file, p) for p in patterns)}
        if "docs" in matches:
            matches = {name for name in names if file in areas[name]}
        elif not matches:
            matches = set(names)
        found |= matches
    return {name: name in found for name in names}


def matches_pattern(file, pattern):
    if pattern.endswith("/"):
        return file.startswith(pattern)
    return file.endswith(pattern[1:]) if pattern.startswith("*") else file == pattern


def changed_files(base):
    """Committed, uncommitted and new files since the common ancestor with base. None: unknown."""
    start = git("merge-base", base, "HEAD")
    if not start:
        return None
    text = git("diff", "--name-only", "--no-renames", "-z", start) + "\0"
    text += git("ls-files", "--others", "--exclude-standard", "-z")
    return [file for file in text.split("\0") if file]


def write_report(results, targets, config, started):
    states = {result["status"] for result in results}
    code = 1 if "failed" in states else 2 if states - {"passed"} or not results else 0
    commit, changes = git("rev-parse", "HEAD"), git("status", "--porcelain").splitlines()
    versions = {}
    for tool in ("python3", "node", "docker"):
        if shutil.which(tool):
            versions[tool] = subprocess.run([tool, "--version"], capture_output=True, text=True).stdout.strip()
    data = {"project": config["project"], "commit": commit, "branch": git("branch", "--show-current"),
            "uncommitted_changes": len(changes), "targets": targets, "started": started, "exit_code": code,
            "system": platform.platform(), "tools": versions, "steps": results}
    (WORK / "report.json").write_text(json.dumps(data, indent=2) + "\n", "utf-8")
    verdict = {0: "Everything ran and passed.", 1: "Something failed.",
               2: "Nothing failed, but not everything ran. This does not count as tested."}[code]
    dirty = f", plus {len(changes)} uncommitted changes" if changes else ", no uncommitted changes"
    lines = [f"# Local checks of {config['project']}", "", f"**{verdict}**", "",
             f"- Commit: `{commit}`{dirty}", f"- Groups: {' '.join(targets)}", f"- Started: {started}",
             f"- Machine: {data['system']}, {', '.join(versions.values())}", "",
             "| Step | Result | Tests passed | Tests skipped | Seconds |", "| --- | --- | --- | --- | --- |"]
    for r in results:
        detail = r.get("reason") or r.get("note")
        lines.append(f"| {r['name']} | {r['status']}{': ' + detail.replace('|', '/') if detail else ''} "
                     f"| {r['passed_tests'] or ''} | {r['skipped_tests'] or ''} | {r['seconds']} |")
    (WORK / "report.md").write_text("\n".join(lines) + "\n", "utf-8")
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(summary, "a", encoding="utf-8") as file:
            file.write("\n".join(lines) + "\n")
    print(f"\n{verdict}\nCommit {commit[:12]}{dirty}. Report: {WORK / 'report.md'}")
    return code


def clean(label, steps):
    for step in steps:
        # Ports and passwords do not matter for removing, but the commands name them.
        values = {"root": ROOT, "work": WORK, "scratch": WORK / "tmp", "null": os.devnull,
                  "part": step.get("part", "1")}
        values |= {f"{kind}{n}": "1" for kind in ("port", "secret") for n in range(1, 4)}
        for command in step.get("cleanup", []):
            with contextlib.suppress(Unavailable, KeyError), open(os.devnull, "wb") as log:
                run_command(command, step, values, step_environment(step, values), log)
    if shutil.which("docker"):
        for container in docker("ps", "-aq", "--filter", f"label={label}", check=False).split():
            docker("rm", "-f", "-v", container, check=False)
    shutil.rmtree(WORK, ignore_errors=True)
    print("Removed .ci-local and the containers that this program had started.")


def split(step):
    """One step per part. {files} in its commands stands for the files of that part, {modules} for
    the same as Python modules.

    Every file is in exactly one part, also a new one, so nothing is left out.
    """
    if "files" not in step:
        return [step]
    folder = ROOT / step.get("cwd", ".")
    files = sorted(f.relative_to(folder).as_posix() for f in folder.glob(step["files"]))
    files = [f for f in files if not any(fnmatch.fnmatch(f, pattern) for pattern in step.get("files_except", []))]
    if not files:
        raise SystemExit(f"ci/steps.toml: no files for {step['name']}")
    # Large files first and in turn, so that the parts take about the same time.
    files.sort(key=lambda f: -(folder / f).stat().st_size)
    parts = step.get("parts", 1)
    result = []
    for number in range(parts):
        own = files[number::parts]
        words = " ".join(map(shlex.quote, own))
        modules = " ".join(f.removesuffix(".py").replace("/", ".") for f in own)
        name = step["name"] + (f" ({number + 1} of {parts})" if parts > 1 else "")
        result.append(step | {"name": name, "part": str(number + 1),
                               "run": [c.replace("{files}", words).replace("{modules}", modules) for c in step["run"]]})
    return result


def main(argv=None):
    config = tomllib.loads((ROOT / "ci" / "steps.toml").read_text("utf-8"))
    steps = [part for step in config["step"] for part in split(step)]
    groups = sorted({step["group"] for step in steps})
    aliases = {"ci-local": lambda s: s.get("level", 2) == 1, "ci-full": lambda s: s.get("level", 2) > 0,
               "test": lambda s: s["group"].startswith("test-") and s.get("level", 2) > 0}
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("targets", nargs="+", choices=[*aliases, *groups, "changes", "clean", "list"], metavar="target",
                        help=", ".join([*aliases, *groups, "changes", "clean", "list"]))
    parser.add_argument("--only", help="only steps whose name contains this text")
    parser.add_argument("--area", help="only steps of this part of the project")
    parser.add_argument("--jobs", type=int, default=1, help="how many steps at the same time (default 1)")
    parser.add_argument("--base", help="compare with this commit; with ci-local or ci-full: skip untouched parts")
    options = parser.parse_args(argv)
    label = "local-ci=" + str(ROOT)

    if options.targets == ["clean"]:
        return clean(label, steps)
    areas = None
    if options.base or "changes" in options.targets:
        files = changed_files(options.base) if options.base else None
        names = [name for name in config["areas"] if name != "docs"]
        areas = dict.fromkeys(names, True) if files is None else touched(files, config["areas"])
        lines = [f"{name}={str(value).lower()}" for name, value in areas.items()]
        print("\n".join(lines))
        if "changes" in options.targets:
            if output := os.environ.get("GITHUB_OUTPUT"):
                with open(output, "a", encoding="utf-8") as file:
                    file.write("\n".join(lines) + "\n")
            return 0

    chosen = [s for s in steps if any(aliases.get(t, lambda s, t=t: s["group"] == t)(s) for t in options.targets)]
    if options.only:
        chosen = [s for s in chosen if options.only.lower() in s["name"].lower()]
    if options.area:
        chosen = [s for s in chosen if s.get("area") == options.area]
    if areas:
        chosen = [s for s in chosen if areas.get(s.get("area"), True)]
    # What a chosen step needs runs too, and first.
    needed = [name for s in chosen for name in s.get("needs", [])]
    if unknown := set(needed) - {s["name"] for s in steps}:
        raise SystemExit(f"ci/steps.toml: no step is called {unknown.pop()!r}")
    chosen = [s for s in steps if s in chosen or s["name"] in needed]
    if options.targets == ["list"]:
        for step in steps:
            print(f"{step['group']:17} level {step.get('level', 2)}  {step['name']}")
        return 0

    for folder in ("logs", "tmp"):  # of the run before this one
        shutil.rmtree(WORK / folder, ignore_errors=True)
    (WORK / "logs").mkdir(parents=True)
    (WORK / ".gitignore").write_text("*\n", "utf-8")
    started = datetime.now(timezone.utc).isoformat(timespec="seconds")
    results, broken = {}, set()

    def do(number, step):
        if STOPPED.is_set() or step.get("area") in broken or broken & set(step.get("needs", [])):
            reason = "stopped by hand" if STOPPED.is_set() else "what it needs did not succeed"
            result = {"name": step["name"], "group": step["group"], "status": "could not run", "reason": reason,
                      "seconds": 0, "passed_tests": 0, "skipped_tests": 0}
        else:
            result = run_step(step, config, label, number)
        if result["status"] != "passed":
            broken.add(step["name"])
            if step["group"] == "setup" and "area" in step:
                broken.add(step["area"])
        results[number] = result
        detail = result.get("reason") or result.get("note")
        print(f"[{len(results)}/{len(chosen)}] {step['name']}: {MARKS[result['status']]} ({result['seconds']} s)"
              f"{', ' + detail if detail else ''}", flush=True)
        if result["status"] in ("failed", "skipped tests"):
            lines = (ROOT / result["log"]).read_text("utf-8", "replace").splitlines()[-60:]
            print("\n".join("    " + line for line in lines), flush=True)

    numbered = list(enumerate(chosen, 1))
    first = [pair for pair in numbered if pair[1]["group"] == "setup"]
    second = [pair for pair in numbered if pair[1]["name"] in needed and pair not in first]
    # Steps marked "alone" measure time, so nothing else may run beside them.
    alone = [pair for pair in numbered if pair[1].get("alone") and pair not in first + second]
    rest = [pair for pair in numbered if pair not in first + second + alone]
    with ThreadPoolExecutor(max_workers=max(1, options.jobs)) as pool:
        for part in (first, second, rest):
            work = [pool.submit(do, *pair) for pair in part]
            try:
                for one in work:
                    one.result()
            except KeyboardInterrupt:
                STOPPED.set()
                for process in list(LIVE):
                    stop(process)
        for pair in alone:
            do(*pair)
    results = [results[number] for number in sorted(results)]
    return write_report(results, options.targets, config, started)


if __name__ == "__main__":
    # Being ended from outside removes the containers too, like Ctrl+C.
    for name in ("SIGTERM", "SIGHUP"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), signal.default_int_handler)
    sys.exit(main())
