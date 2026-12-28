# Node execution

What happens between a claim and its result. The code is `execution.py` and `handlers.py` in
`services/engine/flowforge_engine`.

```mermaid
flowchart LR
  load["Load inputs<br/>size limit"] --> settings["Check settings"] --> inputs["Check inputs<br/>present, type"]
  inputs --> run["Handler<br/>in a thread, time limit"] --> outputs["Check outputs<br/>port, type, JSON, size"] --> save["Save all<br/>or nothing"]
```

Any problem ends the attempt with a [stable code](error-handling.md). No part of an output is saved then. What follows is [decided by the
core](retry-policy.md#the-decision-step-by-step): the step fails for good, or waits for another attempt.

A handler gets the settings, the inputs, the input of the run and its [`operation`](retry-policy.md#four-identities), a name that is the same for every attempt.

## What the built-in nodes do

The `http.*` and `data.*` nodes are described in [connectors](connectors.md).

The settings and ports are in [node contracts](node-contracts.md).

| Type | Behaviour | Fails if |
| --- | --- | --- |
| `core.manual_start` | Returns the input of the run | |
| `core.constant` | Returns `value` | |
| `core.pass_through` | Returns its input | |
| `core.map_fields` | Returns an object with only the named fields, under their new names | A field is missing: `missing_input` |
| `core.condition` | Sends its input to `true` or `false`, never both | See below |
| `core.merge` | Waits for every step before it. Returns a list of what arrived, in the order of the connections. | |

Handlers can't reach the database, the network or the settings of the engine. No node executes code from a
workflow, and there are no expressions.

### Conditions

| Operator | True if |
| --- | --- |
| `exists` | The field is there, also with the value `null` |
| `equals`, `not_equals` | Both are the same JSON value. `1` equals `1.0`. `true` doesn't equal `1`, and `"1"` doesn't either. |
| `greater_than`, `less_than` | The number in the field is larger or smaller |

Except with `exists`, a missing field fails the step with `missing_input`. Comparing something that isn't a number
fails with `invalid_input_type`. **Choosing `false` instead would hide a mistake in the data**, and the run would
take the wrong path without anybody noticing.

### Merge and skipped paths

A path that wasn't chosen sends nothing, so it isn't in the list. After a condition, the list has one entry.

## Limits

| | Default |
| --- | --- |
| Output of one port | 1 MiB as JSON |
| All inputs of a step together | 1 MiB. Checked before they are loaded. |
| Nesting | 64 levels |
| Time | 30 seconds |

A merge of many large values can therefore fail although each of them is allowed.

An object is measured field by field, and refused as soon as it is too large. `core.map_fields` can put the same
value into 200 fields: before Phase 1 was accepted, one such step took 20 seconds and 400 MiB just to be refused.

## What can be interrupted

| | Interrupted? |
| --- | --- |
| A step that wasn't claimed yet | Yes. It never starts. |
| Loading inputs, saving a result | Yes. The transaction is rolled back. |
| **A handler that is executing** | **No, only logically cancelled**: its result is ignored. Python can't end a thread. |
| All handlers of a worker | Yes, by ending the process |

This is the same for a timeout, a cancelled run, and an attempt that was given up. The step ends on time, but the thread
goes on until the handler returns. What it may do until then is limited:

- **It keeps its place.** Each handler has a thread of its own, and there are never more than `ENGINE_CONCURRENCY`,
  abandoned ones included. Threads and memory can't pile up, and no step waits for a thread until its time is over.
- **If all places are held** by handlers that didn't return within twice their time, the worker can't work any more. It
  has saved the failures already, logs `StuckError` and ends with exit code 1. Compose starts a new one. This is the
  only hard end of a handler that FlowForge has.
- **It can't hold up a stop.** Python doesn't wait for these threads when the process ends.
- **It can't disturb the next attempt.** Each attempt loads its own copy of the data, and the attempt number decides
  whose result counts.

The six built-in handlers only calculate with at most 1 MiB, so none of this happens with them in normal operation.
Tests use handlers that hang. **Node types that wait for others or execute foreign code need a real boundary**: see the
[proposal](phase-2-readiness.md#isolation-of-connectors-and-foreign-code).

## Adding a handler

Add the contract to `builtin.py` with an honest [`repeatable`](node-contracts.md#repeatable) and all
[failures](node-contracts.md#failures) that the handler reports itself, and the function to `BUILTIN_HANDLERS`. Raise `NodeError`
with a message that contains no data. Tests check that every built-in contract has a handler, and that handlers report only what their contract lists.
