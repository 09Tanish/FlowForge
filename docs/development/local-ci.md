# Test on your own machine

| Command | |
| --- | --- |
| `make ci-local` | **Level 1**, before every commit. The quick checks |
| `make ci-full` | **Level 2**, before a merge. Everything that one machine can do |
| `make setup`, `lint`, `test-unit`, `test-integration`, `test-e2e`, `test-security`, `build` | One group, where this project has it |
| `make clean` | Removes `.ci-local/` and what the program started |

**Level 3** is GitHub, and only when the owner allows it. On Windows write `.\make.ps1` instead of `make`. Both call `python ci/local.py`, which needs Python 3.11 or newer.
You also need: uv 0.11.32, Node.js 22.22.2 or 24.15 and newer, and Docker. Chromium comes once through `setup-browser`.

| Exit code | Meaning |
| --- | --- |
| 0 | Everything ran and passed |
| 1 | Something failed |
| 2 | Nothing failed, but a test was skipped or a step could not run. **That is not "tested"** |

`.ci-local/report.md` names the exact commit, uncommitted changes, and the passed and skipped tests of every step.
The integration tests use Compose projects of their own, reachable from this machine only, with the published test password of `.env.example`. Steps do not see your keys or addresses.

## What runs
| Step | Group | Level |
| --- | --- | --- |
| Tests of the local runner | `test-unit` | 1 and 2 |
| Python lint and formatting | `lint` | 1 and 2 |
| Python types | `typecheck` | 1 and 2 |
| Python unit tests | `test-unit` | 1 and 2 |
| Core alone, and its branch coverage | `test-unit` | 1 and 2 |
| Web lint, formatting and types | `lint` | 1 and 2 |
| Web unit tests | `test-unit` | 1 and 2 |
| Migrations and integration | `test-integration` | 2 |
| Engine and crash recovery | `test-integration` | 2 |
| Redis delivery and recovery | `test-integration` | 2 |
| Distributed workers | `test-integration` | 2 |
| Stopping workers, and their registry | `test-integration` | 2 |
| Demonstrations | `test-integration` | 2 |
| Docker build and end-to-end tests | `test-e2e` | 2 |
| End-to-end tests of recovery runs, with the switch open | `test-e2e` | 2 |
| Known vulnerabilities of the packages | `test-security` | 2 |

## Not covered here
- GitHub switches a running stack to recovery runs. Here that is a second, new stack with the switch open from its start.
- The versions of Node.js and uv are those of your machine. GitHub takes the ones named in the workflow.
- Firefox, Safari and the benchmarks in `docs/benchmarks/`.

## On GitHub
The repository is public, so its runs cost no minutes of the account. In December they would have been 1,278 minutes (measured, each job rounded up). There was no duplicate run to remove: a branch is checked through its pull request only. Actions are now named by their exact commit, so nobody can exchange them behind a version. A newer merge no longer stops the check of `main` before it, and reports of failures are kept for seven days instead of 90. No job or test was removed. **Not yet run on GitHub.**

**Still needs a check there:** One run of the changed workflow for a pull request, with all jobs.

## Results of 27 December 2026
On a Linux machine, commit `8966341` with these files added:

| Check | Result |
| --- | --- |
| Lint, formatting, types, known vulnerabilities | Passed |
| Python unit tests, and the core alone with its branch coverage | 848 and 660 passed |
| Web tests | 83 passed |
| Migrations and integration | 282 passed |
| Engine and crash recovery | 176 passed |
| Redis delivery and recovery | 49 passed |
| Distributed workers, and stopping them | 92 and 33 passed |
| Demonstrations | Passed |
| **Docker build and end-to-end tests, and those of recovery runs** | **Not tested yet: the disk of that machine was full** |
