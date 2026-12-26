# State machines

The states of runs and steps. The code is `packages/core/flowforge_core/states.py`. A change that isn't in
these tables raises `ExecutionError` with the code `illegal_transition`.

This page has the states of every run. A run of a workflow in format 2 can also have the step `Waiting`, a retry and a deadline: see [retries: states and
counters](retry-state-machine.md). They work since milestone 2C.2, but format 2 is still [switched off](phase-2c-readiness.md#the-switch). The step `Reused`
belongs to [recovery runs](linked-recovery.md), also of format 1, behind the same switch.

## Run

```mermaid
stateDiagram-v2
  [*] --> Pending
  Pending --> Running: started
  Pending --> Cancelled
  Running --> Succeeded: every step ended, none failed
  Running --> Failed: every step ended, at least one failed
  Running --> Cancelled
  Succeeded --> [*]
  Failed --> [*]
  Cancelled --> [*]
```

| From | To | When |
| --- | --- | --- |
| Pending | Running | `StartRun` |
| Pending, Running | Cancelled | `CancelRun` |
| Running | Succeeded | The last step ended and none failed. Skipped steps are fine. |
| Running | Failed | The last step ended and at least one failed |

A run whose steps were partly skipped is `Succeeded`. `summarize()` lists the skipped steps separately, so
they are never presented as successful.

## Step

```mermaid
stateDiagram-v2
  [*] --> Pending
  Pending --> Ready: its inputs arrived
  Pending --> Skipped: no active path supplies them
  Pending --> Cancelled
  Ready --> Running: a worker starts it
  Ready --> Cancelled
  Running --> Succeeded
  Running --> Failed
  Running --> Ready: its worker disappeared
  Running --> Cancelled
  Succeeded --> [*]
  Failed --> [*]
  Skipped --> [*]
  Cancelled --> [*]
```

| From | To | When |
| --- | --- | --- |
| Pending | Ready, Skipped | Every step before it ended. See [the rules](failure-semantics.md). |
| Ready | Running | `StepStarted` with the next attempt number |
| Running | Succeeded | `StepSucceeded`, with the output ports it used |
| Running | Failed | `StepFailed` |
| Running | Ready | `StepLost` |
| Pending, Ready | Cancelled | Another step failed, or the run was cancelled |
| Running | Cancelled | The run was cancelled |

## Terminal states

Succeeded, Failed and Cancelled for both, and Skipped for steps. **Nothing leaves a terminal state.**
Running a workflow again creates another run. Repeating a failed step inside the same run would need a new
rule and a new decision.

## Repeated and late events

Messages can arrive twice or too late. Every start of a step has an attempt number, which tells them apart.

| Event | Result |
| --- | --- |
| Exactly this already happened | Ignored: `duplicate` |
| It belongs to an earlier attempt, or its run was cancelled | Ignored: `late` |
| The same attempt already ended differently | Error: `conflicting_result` |
| An attempt that never started, or a start that skips a number | Error: `unknown_attempt` |
| A step, or an output port, that doesn't exist | Error: `unknown_step`, `unknown_output` |
| Starting a step that isn't ready | Error: `illegal_transition` |

An ignored event and an error change nothing. A worker may only execute a step if its `StepStarted` was
neither.
