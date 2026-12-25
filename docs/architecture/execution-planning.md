# Execution planning

`packages/core/flowforge_core/planning.py` decides what happens next in a run. It executes nothing, stores
nothing and reads no clock. Equal input always gives an equal decision.

```mermaid
flowchart LR
  D[Workflow definition] --> P[plan_execution]
  R[Node registry] --> P
  P --> Plan
  Plan --> A[apply_event]
  S[Saved state] --> A
  E[Event] --> A
  A --> N[New state, transitions, ready steps]
```

| Function | Purpose | Time |
| --- | --- | --- |
| `plan_execution` | Validates a workflow and prepares it. One plan serves every run of that version. | O(V + E), plus sorting |
| `initial_execution` | The state of a new run: everything pending | O(V) |
| `apply_event` | What one event changes | See below |
| `cancel` | What `CancelRun` changes. Needs no plan, so it works with unknown node types. | O(V), plus sorting |
| `decide_loss` | What follows a lost attempt | O(1) |
| `recover` | Checks a saved state and finishes what a crash interrupted | O(V + E), plus sorting |
| `active_inputs` | Which connections supply each input of a step | O(edges to the step) |
| `summarize` | Steps by state, and what each waiting step waits for | O(V + E) |

`apply_event` only decides about the steps after the changed one. It also copies the map of all steps, so
that the old state stays valid. That is O(V), but takes about 0.1 ms for 10,000 steps: see the
[benchmark](../benchmarks/phase-1b.md).

These belong to retries, deadlines and recovery runs. The engine uses all except the last row, which waits for 2C.4:

| Function | Purpose | Time |
| --- | --- | --- |
| `decide_failure` | [What follows a reported failure](retry-policy.md#the-decision-step-by-step): a delay, or the reason why there is none | O(V), because another step may have failed |
| `deadline_of`, `expire`, `is_over` | [Deadlines](retry-state-machine.md#deadlines). Need no plan, except the first. | O(V), plus sorting |
| `wake`, `is_parked` | [Waiting steps](retry-state-machine.md#waking). Need no plan. | O(V) |
| `count_attempts` | [Retries, reported failures and lost attempts](retry-state-machine.md#counters) | O(1) |
| `continue_run`, `steps_in_doubt` in `recovery.py` | [Recovery runs](dead-letter-management.md#recovery-runs) | O(V + E) |

## State and events

The state of a run is its `RunState` and, for each step, a `StepState`, the number of its attempt and the
output ports it used. **It holds no data**, only which ports were used. Results can therefore be stored
anywhere, and a decision never has to load them.

Events: `StartRun`, `CancelRun`, `RunExpired`, `StepStarted`, `StepSucceeded`, `StepFailed`, `StepLost`, `StepRetryScheduled` and `StepRetryDue`.

A `Decision` contains the new state, the transitions in order, the steps that may start now (`ready`), and
the reason if the event was ignored.

## Example

[order-review.json](examples/order-review.json), for an order above 1000. A test checks this table.

| Event | Transitions | Ready |
| --- | --- | --- |
| `StartRun` | `start` → ready | `start` |
| `start` succeeded | `order` → ready | `order` |
| `order` succeeded | `is_large` → ready | `is_large` |
| `is_large` succeeded, used `true` | `for_review` → ready. `join` waits for it. | `for_review` |
| `for_review` succeeded | `join` → ready, with one active input | `join` |
| `join` succeeded | `record` → ready | `record` |
| `record` succeeded | The run succeeded | |

If `is_large` uses `false`, `for_review` is skipped and `join` becomes ready in the same decision.

`parallel_groups` in `graph.py` shows the shape of a workflow: which nodes are at the same distance from a
start. The engine must not wait for a whole group. Each step starts as soon as its own inputs allow it.

## Contract for the engine

The [engine](execution-engine.md) must, and does:

1. Save the definition, and create runs only from a published version that is valid.
2. Lock the row of the run, load the state of its steps, call `apply_event`, and save **all** transitions in
   the same transaction. Two decisions about one run at the same time would be based on old states.
3. Execute a step only after its `StepStarted` was accepted and saved.
4. Save the output data together with `StepSucceeded`, and report exactly the ports that got data.
5. Check data against the type of a port, because `any` can't be checked before.
6. Report a step whose lease has expired as `StepLost`.
7. Call `recover` for running runs after a restart.
8. Supply times and IDs itself.

`flowforge_shared.runs` already does the saving for 1, 2 and 4: see [run persistence](run-persistence.md).

Attempts match the numbered attempts of [decision 0002](../decisions/0002-postgres-hands-out-work-in-phase-1.md).

## What later features can build on

| Feature | Already possible | Still needed |
| --- | --- | --- |
| Replay | Events and definition give the same decisions again | A tool. Events, inputs and definitions are saved. |
| Checkpoints and recovery | [The engine continues](crash-recovery.md) from the saved state | – |
| Simulation | Planning runs without executing anything | Example outputs for each node type |
| Visual debugging | Issues and transitions name nodes and edges. `summarize` explains waiting steps. | The editor. The API shows steps, data and events. |
| Metrics and costs per node | Every attempt has a number to attach them to | A usage field in `step_attempts` |
| AI-generated workflows | JSON Schema, and structured errors to correct them with | The generator |
| Failure recovery | Categories, [retries](retry-scheduling.md), and recovery runs as rules | Saving and continuing recovery runs in 2C.4. The [list of failures](dead-letter-management.md) needs no rule of the core. |
| Comparing versions | Stable IDs and one canonical text | A comparison |
| Integrations and credentials | Versioned contracts | Execution, and a store for credentials |
| Subworkflows | A node type can hold the ID and version of a workflow | Nested runs |
| n8n import | Named ports, node versions, `metadata` for foreign fields | A converter. See the limits below. |

## Known limitations

- **No loops.** An n8n workflow with a loop can't be converted.
- A step has one accepted outcome in a run, even if it took [several attempts](failure-semantics.md). n8n can
  run a node several times on purpose, once for each branch or batch of items. A converter has to recognise these cases and refuse them or change the workflow.
- Ports can't depend on the settings of a node. A switch with any number of outputs needs a new version of
  the contract.
- Types don't describe the fields of an object.
- A step waits for all steps before it, even when it is already clear that it will be skipped.
- If a join has very many inputs that end in an unlucky order, it is read again for each of them. The
  benchmark has the numbers.
