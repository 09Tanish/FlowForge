# Test report of the complete branch

Commit `6ba8b28` of `work/flowforge-complete`, from a fresh checkout, on 2026-12-29 (UTC), on a machine with 4 cores and 16 GB. GitHub Actions weren't used.
PASS means that the command ran completely and ended with 0.

| Check | Command | Result |
| --- | --- | --- |
| Style, format, types of Python | `ruff check`, `ruff format --check`, `mypy` | PASS, 212 files |
| Unit tests of Python | `uv run pytest` | PASS, 1,312 |
| Core without any other package | `pytest packages/core --cov-fail-under=95` | PASS, 739, coverage 98.04 % |
| Integration with PostgreSQL and Redis | `uv run pytest tests/integration` | **786 of 787 passed, 1 failed.** In two halves at the same time. [The failed one](#the-test-that-failed) passed each time without the other half. |
| The same with metrics forced on, without the tests of metrics | with a plugin outside the repository | PASS, 741. The 12 time-sensitive ones of `test_distributed_contention.py` ran alone. |
| Random crashes, 8 repetitions | `test_engine_invariants.py`, on 2026-12-28, not repeated | PASS, 88 |
| Web: lint, format, types, unit tests | `npm run lint`, `format:check`, `typecheck`, `npm test` | PASS, 147 |
| Whole system from the documented start, 4 workers, scheduler | `docker compose --profile scheduling up --build --wait --scale worker=4` | PASS, all healthy |
| Browser, Chromium | `npm test` in `tests/e2e` | PASS, 44 |
| Recovery in the browser, switch open for the test | `E2E_RECOVERY=1 npm test` | PASS, 5 |
| Errors in the logs of that system | search for `ERROR` and `CRITICAL`, on commit `2a06def`, not repeated | 0 |
| Production files, with HTTPS on this machine | By hand: sign in, webhook, credential, [removing the data of a run](../architecture/retention.md) | PASS |
| Deletion in that system | A failed run, made 91 days old in the database | PASS: it stayed without a review and with a new review, and was deleted when the review was 91 days old |
| Rules of the deletion | 8 deliberate faults | PASS: the tests noticed each |
| Demonstrations | `demonstrate`, `deliver`, `distribute`, `retry`, `recover` | PASS |
| Known vulnerabilities in images, high or critical | Trivy 0.77.0, on 2026-12-29 before the deletion was built. No package has changed since. | None in our libraries. After the correction of `busybox`, none in the web image. The Python images have 16 without a correction, and Caddy has 8: [F-16](../TECHNICAL_DEBT.md#f-16-known-vulnerabilities-in-the-container-images). |

## The test that failed

`test_one_large_run_that_is_always_in_use` with 8 workers demands that a lost attempt is noticed within 5 seconds. Four took 6.9 to 10.2 seconds. At that time, its 9 processes and the other half of the tests shared 4 cores.
Without the other half it passed 5 of 5 times, once of them with metrics. The limit wasn't changed. It shows that the time isn't kept on an overloaded machine: nothing was lost, but it was late.

## Longer tests

| Test | Result |
| --- | --- |
| [20 scenarios with breakdowns](../benchmarks/phase-2d4.md) | 18 PASS, 2 FAIL with findings |
| [Speed](../benchmarks/phase-2d3.md) | One large run 67 % faster with 4 workers |
| [Backup and restore](../benchmarks/phase-2d5.md#backup) | PASS: 100,001 runs saved in 18 seconds, restored and compared in 67 |
| [Endurance](../benchmarks/phase-2d5.md#endurance) | 30 minutes PASS, 2 hours PASS. 8 hours: first **FAIL** because of [a wrong comparison in the test](../benchmarks/phase-2d5.md#why-the-8-hours-failed), then the complete repetition [PASS](../benchmarks/phase-2d5.md#the-8-hours-that-passed). |

## Not tested

- Real providers: all connectors talk to a server of the tests.
- Firefox, Safari, screen readers.
- A real server with a real certificate, and several machines.
- GitHub Actions with this branch. The changed workflow files weren't run there.
