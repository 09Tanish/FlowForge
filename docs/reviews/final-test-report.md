# Test report of the complete branch

Commit `2a06def` of `work/flowforge-complete`, from a fresh checkout, on 2026-12-28 and 29 (UTC), on a machine with 4 cores and 16 GB. GitHub Actions weren't used.
PASS means that the command ran completely and ended with 0.

| Check | Command | Result |
| --- | --- | --- |
| Style, format, types of Python | `ruff check`, `ruff format --check`, `mypy` | PASS, 207 files |
| Unit tests of Python | `uv run pytest` | PASS, 1,309 |
| Core without any other package | `pytest packages/core --cov-fail-under=95` | PASS, 739, coverage 98.04 % |
| Integration with PostgreSQL and Redis | `uv run pytest tests/integration` | PASS, 762 in 28.5 minutes |
| The same with metrics forced on, without the tests of metrics | with a plugin outside the repository | PASS, 716 |
| Random crashes, 8 repetitions | `test_engine_invariants.py`, before the merge | PASS, 88 |
| Web: lint, format, types, unit tests | `npm run lint`, `format:check`, `typecheck`, `npm test` | PASS, 145 |
| Whole system from the documented start, 4 workers, scheduler | `docker compose --profile scheduling up --build --wait --scale worker=4` | PASS, all healthy |
| Browser, Chromium | `npm test` in `tests/e2e` | PASS, 44 |
| Recovery in the browser, switch open for the test | `E2E_RECOVERY=1 npm test` | PASS, 5 |
| Errors in the logs of that system | search for `ERROR` and `CRITICAL` | 0 |
| Demonstrations | `demonstrate`, `deliver`, `distribute`, `retry`, `recover` | PASS. The last two failed first: their own script gave the API an argument that it takes as a command since Phase 5. Corrected, and run again. |
| Known vulnerabilities in images, high or critical | Trivy 0.77.0 | None in our libraries. After the correction of `busybox`, none in the web image. The Python images have 16 without a correction, and Caddy has 8: [F-16](../TECHNICAL_DEBT.md#f-16-known-vulnerabilities-in-the-container-images). |

The first complete attempt found two unit tests that described the old connection pool. They were corrected, and everything above ran after that.
After it, three small things changed: the level of a logger, the script of the demonstrations, and the images' packages of Alpine. For these, the unit tests, the types, the affected integration tests and the start of the production setup were run again, not everything.

## Longer tests

| Test | Result |
| --- | --- |
| [20 scenarios with breakdowns](../benchmarks/phase-2d4.md) | 18 PASS, 2 FAIL with findings |
| [Speed](../benchmarks/phase-2d3.md) | One large run 67 % faster with 4 workers |
| [Backup and restore](../benchmarks/phase-2d5.md#backup) | PASS: 100,001 runs saved in 18 seconds, restored and compared in 67 |
| [Endurance](../benchmarks/phase-2d5.md#endurance) | 30 minutes PASS, 2 hours PASS. 8 hours **FAIL** because of [a wrong comparison in the test](../benchmarks/phase-2d5.md#why-the-8-hours-failed). It is repeated. |

## Not tested

- Real providers: all connectors talk to a server of the tests.
- Firefox, Safari, screen readers.
- A real server with a real certificate, and several machines.
- GitHub Actions with this branch. The changed workflow files weren't run there.
