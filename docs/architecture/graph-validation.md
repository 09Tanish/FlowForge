# Graph validation

Decides whether a workflow can run, and reports everything that is wrong at once. The code is
`validation.py`, `issues.py` and `graph.py` in `packages/core/flowforge_core`.

| Function | Input |
| --- | --- |
| `validate_text` | JSON text |
| `validate_document` | Parsed JSON |
| `validate_workflow` | A well-formed `WorkflowDefinition` |

**Only format 1 is accepted, unless the caller asks for more**, as in `validate_document(value, types, formats=(1, 2))`. The API doesn't ask, so it
refuses [format 2](workflow-definition.md#format-2) with `unsupported_schema_version`.

A draft only has to be well formed. Publishing needs a result without errors. Warnings don't prevent it.

## What an issue contains

| Field | Example |
| --- | --- |
| `code` | `unknown_input_port`. Codes are stable. |
| `severity` | `error` or `warning` |
| `message` | `'join' has no input 'mian'.` |
| `path` | `/edges/4/target_port`, a JSON Pointer (RFC 6901) into the document |
| `nodes`, `edges` | The IDs that an editor highlights |
| `hint` | `Available: main.`, where a suggestion makes sense |

Issues are sorted by their place in the document, then by code. The values of settings never appear in one.

## Catalogue

| Code | Meaning |
| --- | --- |
| `invalid_json` | The text isn't JSON, or has the same key twice |
| `unsupported_schema_version` | Another version of the format. Nothing else is checked. |
| `invalid_format` | A field is missing, unknown or malformed |
| `empty_workflow` | There are no nodes |
| `no_start` | No node can start the workflow |
| `duplicate_node_id` | Another node has this ID |
| `unknown_node_type` | The type doesn't exist |
| `unsupported_node_version` | The type exists, but not in this version |
| `outdated_node_version` | **Warning.** There is a newer version. |
| `invalid_setting` | A setting is missing, unknown or wrong |
| `missing_input` | Nothing is connected to a required input |
| `unreachable_node` | No start leads to this node |
| `cycle` | Nodes form a loop |
| `duplicate_edge_id` | Another edge has this ID |
| `unknown_source_node`, `unknown_target_node` | The node at this end doesn't exist |
| `unknown_output_port`, `unknown_input_port` | The node has no such port |
| `start_has_input` | An edge leads to a node that starts the workflow |
| `self_connection` | A node is connected to itself |
| `duplicate_connection` | The same connection exists twice |
| `too_many_connections` | A second connection to an input that accepts one |
| `incompatible_types` | The output's data type doesn't fit the input |
| `unknown_failure_code` | Format 2: a retry policy names a failure that doesn't exist |
| `failure_not_retryable` | Format 2: a retry policy names a failure that is [never tried again](failure-classification.md) |
| `retry_without_effect` | **Warning.** Format 2: the node can't have any of the failures its policy names, or isn't tried again after them |
| `unknown_credential` | A node names a [credential](../api/credentials.md) that doesn't exist or is disabled. Only the server checks it |

## One mistake, one issue

A mistake is reported where it was made, and its consequences aren't reported again:

- The ports of a node with an unknown type aren't checked.
- An edge to a wrong port doesn't also cause `missing_input` at the node it leads to.
- Nodes after a loop or after a node with a problem of its own aren't called unreachable.
- Each group of tangled nodes gives one `cycle`, with a shortest loop. When it is removed, another loop of
  the same group can appear.
- If part of a document is malformed, the rest is still checked. This stops where a report would be a guess:
  if an edge can't be read, missing inputs aren't reported, and if the ID of a node can't be read, only the
  format is checked.

## Algorithms

V is the number of nodes and E the number of edges. None of them uses recursion, and a chain of 100,000
nodes is tested.

| Function | Method | Time |
| --- | --- | --- |
| `Graph.build` | Lists of successors and predecessors | O(V + E) |
| `topological_order` | Kahn's algorithm, with a heap | O(V + E), plus O(V log V) to order independent nodes by ID |
| `parallel_groups` | Longest path to each node | As above |
| `reachable_from` | Search along the edges | O(V + E) |
| `find_cycles` | Tarjan's strongly connected components, then the shortest loop from the smallest ID of each | O(V + E), plus sorting |

Validation takes O(V + E) plus sorting its issues. "Did you mean" compares names, which is slow, so it is
left out if there are more than 200 candidates.
