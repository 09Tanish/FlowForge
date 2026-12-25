# Workflow definition

The format in which workflows are saved, exchanged and executed. It says what a workflow is, never how a
run is going. The state of a run is kept [separately](state-machines.md).

- Code: `packages/core/flowforge_core/definition.py`
- JSON Schema: [workflow-definition.schema.json](workflow-definition.schema.json), generated from the code
- Examples: [order-review.json](examples/order-review.json) and
  [parallel-reports.json](examples/parallel-reports.json)
- [Format 2](#format-2) with retries and a deadline. **Only the core can read it. The API refuses it.**
- Reasons: [decision 0006](../decisions/0006-workflow-definition-and-step-rules.md)

Tests check that the schema matches the code and that the examples are valid. How workflows are
saved is in [workflow persistence](workflow-persistence.md). The [engine](execution-engine.md) executes published versions.

## Example

This is `parallel-reports.json`, shortened. Two nodes run at the same time, and a merge waits for both.

```json
{
  "schema_version": 1,
  "id": "parallel-reports",
  "version": 1,
  "name": "Two reports at the same time",
  "nodes": [
    { "id": "start", "type": "core.manual_start", "type_version": 1, "name": "Start" },
    {
      "id": "sales",
      "type": "core.constant",
      "type_version": 1,
      "name": "Sales",
      "settings": { "value": { "report": "sales", "rows": 42 } }
    }
  ],
  "edges": [{ "id": "to_sales", "source": "start", "target": "sales" }]
}
```

## Workflow

| Field | Required | Meaning |
| --- | --- | --- |
| `schema_version` | Yes | Version of this format. `1`, or `2` for [format 2](#format-2). |
| `id` | Yes | Identifies the workflow across all of its versions |
| `version` | Yes | Version of this workflow, from 1. A published version never changes. |
| `name` | Yes | 1 to 200 characters |
| `description` | No | Up to 5000 characters |
| `nodes` | No | Up to 10,000. A draft can be empty, but an empty workflow can't run. |
| `edges` | No | The connections, up to 50,000 |
| `metadata` | No | See below |

## Node

| Field | Required | Meaning |
| --- | --- | --- |
| `id` | Yes | Unique in the workflow. Edges and run history refer to it, so it stays the same when a node is renamed. |
| `type` | Yes | Such as `core.condition`. See [node contracts](node-contracts.md). |
| `type_version` | Yes | The version of the type that this node was made for |
| `name` | Yes | The name people see, 1 to 200 characters |
| `settings` | No | Configuration. The node type decides what is allowed. |
| `metadata` | No | See below |

## Edge

| Field | Required | Meaning |
| --- | --- | --- |
| `id` | Yes | Unique among the edges |
| `source`, `target` | Yes | Node IDs |
| `source_port`, `target_port` | No | Names of the ports. `main` if missing. |

## Names

- **IDs and ports:** letters, digits, `_` and `-`, up to 64 characters, case-sensitive.
- **Node types:** lower-case words joined by dots, such as `core.merge`. The first word names the package
  that the type belongs to. `core` is reserved for FlowForge.
- Built-in ports use `main` when there is only one.

## Metadata

`metadata` is for the visual editor and for fields of imported workflows. **It never changes how a workflow
is checked or run.** Use one key per program, such as `{"editor": {"x": 640, "y": 120}}`.

## Unknown fields and values

- An unknown field is refused, and the error names it. Otherwise a typing error would be lost silently.
  `metadata` accepts anything.
- Types aren't converted: `"1"` isn't a version number.
- The same key twice in one object is refused when text is read.
- Values that PostgreSQL can't store are refused: `NaN`, infinite numbers, null characters and incomplete
  Unicode. Values can be nested up to 64 levels deep.

## Passwords and keys

**Never put a password, token or key in a workflow.** Definitions are kept for good and will be exported and
compared. The format can't detect a secret that is written as ordinary text. Node types that need one will
have a setting that holds the *ID* of a credential, and the credential itself will be stored elsewhere.
That doesn't exist yet.

## Reading and writing

`serialization.py` guarantees that:

- writing and reading gives an equal definition,
- the same definition always gives exactly the same text, with sorted keys and all defaults filled in, so
  that two versions can be compared or hashed,
- a definition can't be changed after it was read, at any depth.

Equal numbers written differently, such as `1` and `1.0`, are equal but give different text.

## Format 2

**Built, and switched off.** The core has it since milestone 2C.1, and the API and the engine since 2C.2. As long as `API_RETRIES_ENABLED` is `false`, the API
answers `422 invalid_format` with the issue `unsupported_schema_version`, as before. It is opened at the end of 2C.4 at the earliest: see [the
switch](phase-2c-readiness.md#the-switch).

It is format 1 with two more fields. Everything above is valid for both.

| Field | Where | Required | Meaning |
| --- | --- | --- | --- |
| `retry` | Node | No | When the node is tried again after a failure: see [all fields](retry-policy.md#fields). Missing or `null`: never. |
| `limits` | Workflow | No | `deadline_seconds`: how long a run may take, from 1 to 2,592,000 seconds (30 days). Missing or `null`: no limit. |

- Code: `NodeV2` and `WorkflowDefinitionV2` in `definition.py`, `RetryPolicy` in `retries.py`
- JSON Schema: [workflow-definition.v2.schema.json](workflow-definition.v2.schema.json), generated from the code

### Valid examples

- [order-review.json](examples/format-2/order-review.json): a short policy, a policy with every field, and a deadline of a day
- [nightly-totals.json](examples/format-2/nightly-totals.json): always exactly one minute between two attempts, and no deadline

The shortest policy and what is saved for it. Defaults are written down, so a later release can't change what was published:

```json
{ "max_retries": 3 }
```

```json
{
  "max_retries": 3,
  "initial_delay_seconds": 5,
  "max_delay_seconds": 300,
  "multiplier": 2,
  "jitter": "full",
  "give_up_after_seconds": 3600,
  "on": ["dependency_unavailable", "rate_limited", "service_failed", "timeout"]
}
```

### Invalid examples

A test checks that each file gives exactly these issues. The last one is only a warning.

| File | Mistake | Issues |
| --- | --- | --- |
| [too-many-retries.json](examples/format-2/invalid/too-many-retries.json) | 11 retries | `invalid_format` at `/nodes/1/retry/max_retries` |
| [no-number-of-retries.json](examples/format-2/invalid/no-number-of-retries.json) | `max_retries` is missing | `invalid_format` at `/nodes/1/retry/max_retries` |
| [maximum-below-first-delay.json](examples/format-2/invalid/maximum-below-first-delay.json) | First delay 600 s, and the longest is filled in with 300 s | `invalid_format` at `/nodes/1/retry/max_delay_seconds` |
| [no-time-for-the-first-retry.json](examples/format-2/invalid/no-time-for-the-first-retry.json) | First delay 60 s, but only 30 s for all retries | `invalid_format` at `/nodes/1/retry/give_up_after_seconds` |
| [several-mistakes.json](examples/format-2/invalid/several-mistakes.json) | Wrong types, an unknown field, a code twice, a deadline of 0 | `invalid_format` at `/nodes/1/retry/max_retries`, `/nodes/1/retry/multiplier`, `/nodes/1/retry/jitter`, `/nodes/1/retry/on`, `/nodes/1/retry/attempts` and `/limits/deadline_seconds` |
| [codes-that-can-not-be-retried.json](examples/format-2/invalid/codes-that-can-not-be-retried.json) | A typing error, and a failure that is never tried again | `unknown_failure_code` at `/nodes/1/retry/on/0`, `failure_not_retryable` at `/nodes/1/retry/on/1` |
| [author-overrides-the-contract.json](examples/format-2/invalid/author-overrides-the-contract.json) | The workflow says that a node is repeatable. Only its [contract](node-contracts.md#repeatable) can. | `invalid_format` at `/nodes/1/retry/repeatable` |
| [retry-in-format-1.json](examples/format-2/invalid/retry-in-format-1.json) | `retry` with `schema_version` 1 | `invalid_format` at `/nodes/1/retry` |
| [without-effect.json](examples/format-2/invalid/without-effect.json) | The node can't have the failure that its policy names | `retry_without_effect` at `/nodes/1/retry` |

What the JSON Schema can't express: comparing two of the delays, and which failure codes exist. Only the code checks these.
