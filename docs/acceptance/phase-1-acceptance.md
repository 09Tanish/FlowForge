# Phase 1 acceptance

**Status: accepted with the merge of [PR 8](https://github.com/09Tanish/FlowForge/pull/8).** On 2026-12-23 the owner accepted
decision 0008 and allowed this merge under the conditions below. This record was written in the same pull request, so
it can't contain its own commit or the CI run after the merge. Both are on the page of the pull request and under
[Actions](https://github.com/09Tanish/FlowForge/actions?query=branch%3Amain).

> **Limit on independence.** The same AI session wrote Phase 1, audited it and corrected it. No other person or
> separate session has reviewed the code.

## Conditions of the merge

| Condition | Result | Evidence |
| --- | --- | --- |
| All confirmed blocking defects are corrected | PASS | F-18 to F-22 in the [final audit](../reviews/phase-1-final-audit.md) |
| Runs with missing node types can be cancelled | PASS | `test_engine_cancellation.py` |
| Resources are bounded for the supported handlers | PASS | `test_engine_resources.py`, [what can be interrupted](../architecture/node-execution.md#what-can-be-interrupted) |
| Regression tests pass | PASS | Below |
| All CI jobs pass on the final commit | Checked immediately before the merge | The checks of the pull request |
| No critical or high finding about correctness is open | PASS | [Technical debt](../TECHNICAL_DEBT.md) |
| The documentation describes the final state | PASS | Updated in the same pull request |
| No unrelated changes | PASS | Only Phase 1C.2 and this audit |

## What was required and what exists

| Requirement | State | Part |
| --- | --- | --- |
| Workflow format with versions, node contracts, validation | Implemented | 1B |
| Deterministic planning, conditions, parallel paths, merges | Implemented | 1B |
| Immutable published versions, runs that are created once per key | Implemented | 1C.1 |
| State, outputs, attempts and events in PostgreSQL | Implemented | 1C.1 |
| Execution of six built-in node types | Implemented | 1C.2 |
| Leases, recovery after a crash, cancellation | Implemented | 1C.2 |
| Read-only view of workflows and executions | Implemented | 1C.2 |
| Six demonstrations | 20 of 20 checks PASS | [Demonstrations](../demonstrations/phase-1c.md) |

## Tests

On 2026-12-23, locally, with the code of the final audit. CI repeats all of them.

| Suite | Result |
| --- | --- |
| Python without services | PASS, 418 |
| Integration with PostgreSQL, Redis and containers | PASS, 183 |
| Frontend | PASS, 39 |
| End-to-end in a browser, from a fresh checkout | PASS, 17 |
| **Total** | **657 passed, none failed or skipped.** 632 of them existed before the audit, none was removed. |
| Ruff, formatting, mypy, ESLint, Prettier, TypeScript | PASS |
| Coverage of the core, including branches | 98 % |
| Deliberate defects in the corrected code | 12 of 12 noticed. Before the audit, 34 of 34 in the engine. |
| Windows, Docker Desktop | NOT RUN |
| Operation for hours, several machines | NOT RUN |

## What recovery guarantees

- A step has exactly one accepted outcome. State, output, attempt and event are saved together or not at all.
- If the engine disappears, others continue, or the same one after a restart. An interrupted step starts again after its lease,
  three times at most.
- A node that isn't repeatable isn't started again. Its step fails with `outcome_unknown`.
- A late or repeated result changes nothing. An ended run stays ended.

**Not guaranteed:** that a node is executed only once. It can happen twice if the engine dies during it. PostgreSQL is
the only copy of everything, so its loss is the loss of the runs.

## Performance

| | Measured |
| --- | --- |
| Many runs, one engine | About 65 steps per second |
| One large run | 25 to 33 ms per step, 10,000 steps in 4 to 5½ minutes |
| Small runs beside a run of 3,000 steps | Not delayed |
| Cancelling 10,000 steps | 0.25 to 0.34 seconds |
| Memory | 65 MiB idle, 223 MiB at most in the tests |

The runs with 10,000 nodes that were repeated after the corrections took 326 seconds (chain) and 267 seconds (wide join),
instead of 292 and 238 before. Whether the corrections or the machine cause these 12 % wasn't separated. With 1,000 nodes, two
measurements of nearly the same code differed by 10 %. Details:
[single runs](../benchmarks/phase-1c-engine.md), [under load](../benchmarks/phase-1-load.md).

## Where it may be used

On one computer, by one person or people who trust each other, with one engine and the ports on `127.0.0.1`. **Not** on a
network, with secrets in workflows, or with foreign code. Before several people use it, the policy for retention,
sensitive data and credentials has to be approved.

## What stays open

F-10, F-11, F-12, F-14 and F-16, all P3, and **F-17, which has to be corrected before Redis carries any work**. None is about the
correctness of execution. See [technical debt](../TECHNICAL_DEBT.md) and [known issues](../KNOWN_ISSUES.md).
