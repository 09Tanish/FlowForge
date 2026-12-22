# Workflow persistence

How drafts are saved and changed. The endpoints are in [the API guide](../api/workflows.md), the tables in
[database schema](database-schema.md).

## One set of rules

The API contains no rule about workflows. It reads a request with the core's strict JSON parser, checks it with
the core's model, and saves the core's canonical text. On the way back it loads the text into the same model.
A test publishes both example workflows and compares the definition, the plan and the text with the original.

| Step | Function of `packages/core` |
| --- | --- |
| Read the body: no repeated keys, no `NaN` | `parse_json` |
| Check the format | `WorkflowDefinition`, and `validate_document` for the explanation |
| Check whether it can run | `validate_workflow` |
| Write the text | `to_document`, `canonical_json` |

## A draft may be unfinished, but not malformed

| Problem | Saving | Publishing |
| --- | --- | --- |
| Unknown field, wrong type, too many nodes | Refused with 422 | – |
| Missing connection, loop, unknown node type, empty workflow | **Accepted** | Refused with 422 and every problem |

An editor can therefore save at any time, and everything saved can be loaded.

The server decides `id` and `version`. Values for them in a request are ignored, so that a definition from
elsewhere can be sent as it is. A draft always has the number that it will get when it is published.

## Simultaneous changes

Every workflow has a `revision`, sent as its `ETag`. A change must send it back in `If-Match`.

```mermaid
sequenceDiagram
  participant A as Editor A
  participant S as API
  participant B as Editor B
  A->>S: GET workflow
  S-->>A: ETag "3"
  B->>S: GET workflow
  S-->>B: ETag "3"
  A->>S: PATCH, If-Match "3"
  S-->>A: 200, ETag "4"
  B->>S: PATCH, If-Match "3"
  S-->>B: 412 revision_outdated
  Note over B: Reads again and decides. A's change isn't lost.
```

- The row is locked before the comparison, so of ten simultaneous changes exactly one succeeds. A test does
  that.
- Without `If-Match` the answer is 428. Overwriting blindly isn't possible by accident.
- A change that makes no difference keeps the revision.
- Publishing and archiving are changes too, so nobody publishes a draft that they haven't seen.

## Limits

| Limit | Value | Where |
| --- | --- | --- |
| Body of a workflow | 10 MiB | API |
| Nodes and edges | 10,000 and 50,000 | Core |
| Depth of nested JSON | 64 | Core |
| Body of a run | 1 MiB | API |
| Items on a page | 100 | API |
| Time in PostgreSQL for one request | 10 seconds, `DATABASE_TIMEOUT_SECONDS` | API |

Reading stops as soon as a body is too large. Work on large documents happens in a thread, so that other
requests, such as health checks, are still answered.

## Trade-offs

- **The whole draft is saved with every change.** An editor for very large workflows might want smaller
  changes later. The largest one allowed is saved in about half a second.
- **There is one draft for each workflow**, and no history of drafts. Published versions are the history.
- **An archived workflow can't be reactivated** through the API yet.
