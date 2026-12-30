# Where to continue

Checkpoint of the continuous run. The commit is the newest one of `work/flowforge-complete` that changes this file.

| | |
| --- | --- |
| Branch | `work/flowforge-complete`, from `5a0b0d5`. Not pushed: no quota for GitHub Actions. |
| State of each part | [docs/MASTER_PROGRESS.md](docs/MASTER_PROGRESS.md) |
| What is missing | [docs/REMAINING_WORK.md](docs/REMAINING_WORK.md) |
| Choices that the owner hasn't confirmed | [docs/IMPLEMENTATION_DECISIONS.md](docs/IMPLEMENTATION_DECISIONS.md), decisions 0014 to 0017, and [choices for 0018](docs/decisions/0018-retention.md#chosen-while-building-it) |
| Rules | [CLAUDE.md](CLAUDE.md) |

## Done

2D is [accepted](docs/acceptance/phase-2d-acceptance.md). 2E, 3, 4 and 5 are built and tested locally, not accepted: [test report](docs/reviews/final-test-report.md).

Two scenarios fail with a finding, R13 (F-25) and R19 (a locked run: proposal 0015 was [tried and refused](docs/benchmarks/phase-2d-locked-runs.md), the trial is on the local branch `trial/locked-runs`). The first 8 hours failed because of the test itself, and the [complete repetition](docs/benchmarks/phase-2d5.md#the-8-hours-that-passed) passed. One integration test was too late [on an overloaded machine](docs/reviews/final-test-report.md#the-test-that-failed).

## Next

1. The owner's [decisions](docs/REMAINING_WORK.md#for-the-owner).
2. When GitHub Actions are allowed again: push, create the [pull request](docs/reviews/pull-request-draft.md), watch CI.

## Rules of this run

Don't push, don't start GitHub Actions, don't merge into `main`. `API_RETRIES_ENABLED` stays `false`. Never accept something for the owner. Never claim a test that wasn't run.
