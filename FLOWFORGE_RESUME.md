# Where to continue

Checkpoint of the continuous run. The commit is the newest one of `work/flowforge-complete` that changes this file.

| | |
| --- | --- |
| Branch | `work/flowforge-complete`, from `5a0b0d5`. Not pushed: no quota for GitHub Actions. |
| State of each part | [docs/MASTER_PROGRESS.md](docs/MASTER_PROGRESS.md) |
| What is missing | [docs/REMAINING_WORK.md](docs/REMAINING_WORK.md) |
| Choices that the owner hasn't confirmed | [docs/IMPLEMENTATION_DECISIONS.md](docs/IMPLEMENTATION_DECISIONS.md), decisions 0014 to 0018 |
| Rules | [CLAUDE.md](CLAUDE.md) |

## Done

2D.1 (accepted), 2D.2, 2D.4, backup, 2E, 3, 4 and 5 are built and tested locally.

## Next

1. 2D.3: measure [several steps in one transaction](docs/IMPLEMENTATION_DECISIONS.md#d-6-several-steps-of-one-run-in-one-transaction-2d3) on a quiet machine, write `docs/benchmarks/phase-2d3.md`, merge.
2. Complete regression on the merged branch: unit, integration, with metrics forced on, web, end-to-end, demonstrations.
3. 2D.5: the tests of 30 minutes, 2 hours and 8 hours, and R4, R5, R14 with 10 minutes.
4. `apk upgrade` for `busybox` (F-16), if `dl-cdn.alpinelinux.org` can be reached.
5. Bundle, final report.

## Rules of this run

Don't push, don't start GitHub Actions, don't merge into `main`. `API_RETRIES_ENABLED` stays `false`. Never accept something for the owner. Never claim a test that wasn't run.
