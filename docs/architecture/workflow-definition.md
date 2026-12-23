# Workflow definition

The format in which workflows are saved, exchanged and executed. It says what a workflow is, never how a
run is going. The state of a run is kept [separately](state-machines.md).

- Code: `packages/core/flowforge_core/definition.py`
- JSON Schema: [workflow-definition.schema.json](workflow-definition.schema.json), generated from the code
- Examples: [order-review.json](examples/order-review.json) and
  [parallel-reports.json](examples/parallel-reports.json)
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
| `schema_version` | Yes | Version of this format. Always `1` today. |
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
