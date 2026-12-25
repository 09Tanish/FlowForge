# Branches, joins and failures

## The rule

A step waits until **every** step before it has ended. Then it becomes ready or is skipped.

A connection is **active** if its source succeeded *and* used that output port. It is **inactive** if its
source succeeded without using the port, or was skipped.

A step becomes ready if at least one connection is active, and every required input has an active one.
Otherwise it is skipped. A step without inputs is ready when the run starts.

## Truth table for joins

For a step with two required inputs, `left` and `right`, and an optional one, `extra`. A test runs each row.

| left | right | extra | Step |
| --- | --- | --- | --- |
| Active | Active | Active | Ready |
| Active | Active | Inactive | Ready, without `extra` |
| Active | Inactive | Active | Skipped |
| Inactive | Active | Inactive | Skipped |
| Inactive | Inactive | Active | Skipped |
| Inactive | Inactive | Inactive | Skipped |
| Any of them still running | | | Pending |
| Any of them failed | | | Cancelled |

An input that accepts multiple connections, such as that of `core.merge`, counts as active if **at least
one** of them is. A merge therefore joins the two paths of a condition, and also collects parallel results.

If all inputs are optional, one active connection is enough.

## Situations

| Situation | Result |
| --- | --- |
| No dependencies | Ready when the run starts |
| All dependencies succeeded and used the ports | Ready |
| A dependency failed | Cancelled, and the run fails |
| A dependency was skipped | Its connections are inactive. The table decides. |
| All dependencies were skipped | Skipped |
| A condition chose one output | The other path is skipped up to the next join that has another active input |
| A required input gets nothing | Skipped |
| A step succeeded without using any output | Its path ends there. The steps after it are skipped. |
| Nothing is left to execute | The run ends: failed if a step failed, otherwise succeeded |

**Skipped isn't failed.** Skipped means that a path wasn't chosen, which is normal. Cancelled means that a
step might have run, but the run ended first.

## Failure

This is about a failure for good. With a [retry policy](retry-policy.md), a temporary one only makes the step wait, and everything else goes on.

1. The step becomes `failed`.
2. Every pending, ready or waiting step becomes `cancelled`, also on branches that don't depend on the failed one.
3. Steps that are running may finish, and their results are kept.
4. When the last one has ended, the run becomes `failed`.

If a running step loses its worker after a failure, it is cancelled and not started again.

Not available yet: continuing after an error. It can become an additional output port, so the format doesn't have to change. Retries are built, but [switched
off](phase-2c-readiness.md#the-switch).

## Attempts and outside effects

A step has **one accepted outcome** in a run, but it may need several **attempts** to get there. When a worker
disappears, `StepLost` makes the step ready again, and the next start gets the next number.

- Only the current attempt can end a step. Results of earlier attempts are `late` and ignored, also after the
  step has ended.
- Repeating an accepted result changes nothing. Contradicting it is an error.
- **FlowForge can't know whether a lost attempt has already done something elsewhere**, such as charged a card.
  The next attempt does it again. Steps with such effects need an idempotency key that the other service
  understands, or have to look up what already happened. Exactly-once execution isn't promised.

## Cancellation

`CancelRun` ends the run and all unfinished steps at once, including running ones. This is the only decision that needs
no definition. A worker that is still
busy gets no say: its result is `late` and ignored. **What it has already done elsewhere, such as a sent
message, can't be undone.**

## Why a run can't wait forever

A valid workflow has no loops, so there is always a first unfinished step in topological order. Everything
before it has ended, so it isn't pending: it is ready, running, or will be decided now. Whoever executes
ready steps and reports lost workers therefore always reaches the end. Tests play
hundreds of random runs to check this.
