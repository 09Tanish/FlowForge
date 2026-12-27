"""Tests of ci/local.py: python -m unittest discover -s ci"""

import contextlib
import io
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import local


class LocalChecks(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        (self.root / "ci").mkdir()
        for name, value in (("ROOT", self.root), ("WORK", self.root / ".ci-local")):
            patch = mock.patch.object(local, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def run_steps(self, *steps, targets=("ci-full",)):
        text = 'project = "Example"\n[areas]\na = ["a/"]\n'
        for name, code, extra in steps:
            text += f'[[step]]\nname = "{name}"\ngroup = "test-unit"\n'
            text += f'python = "{sys.version_info.major}.{sys.version_info.minor}"\n'
            text += f"run = ['''{{python}} -c \"{code}\"''']\n{extra}\n"
        (self.root / "ci" / "steps.toml").write_text(text)
        with contextlib.redirect_stdout(io.StringIO()):
            code = local.main(list(targets))
        return code, json.loads((self.root / ".ci-local" / "report.json").read_text())["steps"]

    def test_passed(self):
        code, steps = self.run_steps(("One", "print('3 passed')", ""))
        self.assertEqual((code, steps[0]["passed_tests"]), (0, 3))

    def test_a_failure_wins_and_later_steps_still_run(self):
        code, steps = self.run_steps(("One", "raise SystemExit(5)", ""), ("Two", "print('4 skipped')", ""),
                                     ("Three", "pass", ""))
        self.assertEqual((code, [s["status"] for s in steps]), (1, ["failed", "skipped tests", "passed"]))

    def test_skipped_tests_do_not_count_as_tested(self):
        self.assertEqual(self.run_steps(("One", "print('9 passed, 1 skipped')", ""))[0], 2)
        self.assertEqual(self.run_steps(("One", "print('9 passed, 1 skipped')", "allowed_skips = 1"))[0], 0)

    def test_a_missing_tool_does_not_count_as_tested(self):
        self.assertEqual(self.run_steps(("One", "pass", ""))[0], 0)
        text = (self.root / "ci" / "steps.toml").read_text().replace("{python} -c", "no-such-tool -c")
        (self.root / "ci" / "steps.toml").write_text(text)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(local.main(["ci-full"]), 2)

    def test_a_program_can_say_that_it_could_not_run(self):
        code, steps = self.run_steps(("One", "raise SystemExit(75)", ""))
        self.assertEqual((code, steps[0]["status"]), (2, "could not run"))

    def test_what_a_step_needs_runs_first_and_must_succeed(self):
        pair = [("Test", "print('1 passed')", "needs = ['Build']"), ("Build", "pass", "")]
        code, steps = self.run_steps(*pair, targets=("ci-full", "--only", "Test"))
        self.assertEqual((code, len(steps)), (0, 2))
        pair[1] = ("Build", "raise SystemExit(1)", "")
        code, steps = self.run_steps(*pair)
        self.assertEqual((code, steps[0]["status"]), (1, "could not run"))

    def test_nothing_chosen_does_not_count_as_tested(self):
        self.assertEqual(self.run_steps(("One", "pass", ""), targets=("ci-full", "--only", "other"))[0], 2)

    def test_after_a_failed_setup_its_area_does_not_run(self):
        self.run_steps(("Setup", "raise SystemExit(1)", "area = 'a'"), ("Test", "pass", "area = 'a'"))
        text = (self.root / "ci" / "steps.toml").read_text().replace('group = "test-unit"', 'group = "setup"', 1)
        (self.root / "ci" / "steps.toml").write_text(text)
        with contextlib.redirect_stdout(io.StringIO()):
            local.main(["ci-full"])
        steps = json.loads((self.root / ".ci-local" / "report.json").read_text())["steps"]
        self.assertEqual([s["status"] for s in steps], ["failed", "could not run"])

    def test_steps_do_not_see_secrets_of_this_machine(self):
        with mock.patch.dict(os.environ, {"DATABASE_URL": "real", "API_TOKEN": "real", "HTTPS_PROXY": "p"}):
            env = local.step_environment({}, {})
        self.assertNotIn("DATABASE_URL", env)
        self.assertNotIn("API_TOKEN", env)
        self.assertEqual(env["HTTPS_PROXY"], "p")

    def test_a_step_that_hangs_is_stopped(self):
        code, steps = self.run_steps(("One", "import time; time.sleep(60)", "timeout = 1"))
        self.assertEqual((code, steps[0]["status"]), (1, "failed"))
        self.assertLess(steps[0]["seconds"], 20)

    @unittest.skipIf(os.name == "nt", "Windows has no such signal")
    def test_ended_from_outside_it_still_cleans_up(self):
        for alone in ("", "alone = true\n"):
            self.run_steps(("One", "pass", ""))
            shutil.copy(local.__file__, self.root / "ci")
            (self.root / "ci" / "steps.toml").write_text(
                f"""project = "Example"\n[areas]\n[[step]]\nname = "One"\ngroup = "test-unit"\n{alone}
                run = ["python3 -c \\"open('started', 'w'); import time; time.sleep(60)\\""]
                cleanup = ["python3 -c \\"open('cleaned', 'a').write('x')\\""]"""
            )
            program = subprocess.Popen([sys.executable, "ci/local.py", "ci-full"], cwd=self.root,
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            for _ in range(200):
                if (self.root / "started").exists():
                    break
                time.sleep(0.05)
            program.send_signal(signal.SIGTERM)
            self.assertNotEqual(program.wait(20), 0)
            # Once before the step and once after it.
            self.assertEqual((self.root / "cleaned").read_text(), "xx")
            (self.root / "started").unlink()
            (self.root / "cleaned").unlink()

    def test_a_server_runs_during_its_step_only(self):
        server = "servers = [{run = '{python} -m http.server {port1} --bind 127.0.0.1', ready = 'http://127.0.0.1:{port1}/'}]"
        fetch = "import urllib.request as u; o = u.build_opener(u.ProxyHandler({})); o.open('http://127.0.0.1:{port1}/')"
        code, steps = self.run_steps(("One", fetch, server))
        self.assertEqual((code, steps[0]["status"]), (0, "passed"), steps)
        code, steps = self.run_steps(("One", "pass", server.replace("http.server", "no_such_module")))
        self.assertEqual((code, steps[0]["status"]), (1, "failed"), steps)

    def test_every_file_is_in_exactly_one_part(self):
        for number in range(7):
            (self.root / f"test_{number}.py").write_text("x" * number)
        step = {"name": "Tests", "run": ["pytest {files}"], "parts": 3}
        step |= {"files": "test_*.py", "files_except": ["test_3*"]}
        parts = [part["run"][0].split()[1:] for part in local.split(step)]
        self.assertEqual(sorted(sum(parts, [])), [f"test_{n}.py" for n in (0, 1, 2, 4, 5, 6)])
        self.assertTrue(all(parts))

    def test_counts(self):
        for text, expected in {
            "== 12 passed, 3 skipped in 1s ==": (12, 3),
            "Ran 7 tests in 1s\n\nOK (skipped=2)": (7, 2),
            " Test Files  2 passed (2)\n      Tests  10 passed | 1 skipped | 2 todo (13)": (10, 3),
            "  5 passed (3s)\n  1 did not run": (5, 1),
            "== 1 failed, 2 passed, 4 deselected, 1 xfailed in 1s ==": (2, 0),
            "2026-12-27 18:54 | Data quality: 156 checks, 150 passed\nMySQL 8: 150 passed": (0, 0),
            "\u2139 pass 4\n\u2139 fail 0\n\u2139 skipped 1\n\u2139 todo 0": (4, 1),
        }.items():
            self.assertEqual(local.counts(text), expected, text)

    def test_areas(self):
        areas = {"backend": ["backend/", "docs/rules.md"], "frontend": ["frontend/"], "docs": ["docs/", "*.md"]}
        for files, expected in (
            (["backend/a.py"], (True, False)),
            (["backend/README.md", "docs/x.png"], (False, False)),
            (["docs/x.png", "frontend/a.ts"], (False, True)),
            (["docs/rules.md"], (True, False)),
            (["docker-compose.yml"], (True, True)),
            ([], (False, False)),
        ):
            self.assertEqual(tuple(local.touched(files, areas).values()), expected, files)


if __name__ == "__main__":
    unittest.main()
