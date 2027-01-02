# Where to continue

Checkpoint of the continuous run. The run is finished.

| | |
| --- | --- |
| Branch | `main`. [PR 19](https://github.com/09Tanish/FlowForge/pull/19) was merged on 2026-12-30 as `80250d3`. |
| State of each part | [docs/MASTER_PROGRESS.md](docs/MASTER_PROGRESS.md) |
| What is missing | [docs/REMAINING_WORK.md](docs/REMAINING_WORK.md) |
| Rules | [CLAUDE.md](CLAUDE.md) |

## Done

2D is [accepted](docs/acceptance/phase-2d-acceptance.md). 2E, 3, 4 and 5 are [accepted](docs/acceptance/phases-2e-to-5-acceptance.md) too: [test report](docs/reviews/final-test-report.md).

Two scenarios fail with a finding, R13 (F-25) and R19 (a locked run: proposal 0015 was [tried and refused](docs/benchmarks/phase-2d-locked-runs.md), the trial is on the local branch `trial/locked-runs`). The first 8 hours failed because of the test itself, and the [complete repetition](docs/benchmarks/phase-2d5.md#the-8-hours-that-passed) passed. One integration test was too late [on an overloaded machine](docs/reviews/final-test-report.md#the-test-that-failed).

## Next

The owner's [decisions](docs/REMAINING_WORK.md#for-the-owner).

## Rules of this run

Each push to a pull request starts GitHub Actions and uses the owner's quota: push only what it needs. Don't merge into `main`. `API_RETRIES_ENABLED` stays `false`. Never accept something for the owner. Never claim a test that wasn't run.
