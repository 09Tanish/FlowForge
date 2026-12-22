# Workflow definition

The format in which workflows are saved, exchanged and executed. The code is
`packages/core/flowforge_core/definition.py`, and the reasons are in
[0006](../decisions/0006-workflow-definition-and-step-rules.md). Nothing saves or runs workflows yet.

## Example

The node types here are examples. The built-in types come with the engine.

```json
{
  "schema_version": 1,
  "nodes": [
    { "id": "orders", "type": "example.fetch", "type_version": 1, "name": "Fetch orders" },
    {
      "id": "is_large",
      "type": "example.condition",
      "type_version": 1,
      "name": "Large order?",
      "settings": { "field": "total", "above": 100 }
    },
    { "id": "review", "type": "example.fetch", "type_version": 1, "name": "Ask for a review" },
    {
      "id": "archive",
      "type": "example.fetch",
      "type_version": 1,
      "name": "Archive",
      "metadata": { "position": { "x": 640, "y": 120 } }
    }
  ],
  "edges": [
    { "source": "orders", "target": "is_large" },
    { "source": "is_large", "source_port": "true", "target": "review" },
    { "source": "is_large", "source_port": "false", "target": "archive" },
    { "source": "review", "target": "archive" }
  ]
}
```

## Fields

| Field | Meaning |
| --- | --- |
| `schema_version` | Version of this format, always `1` today. Required. |
| `nodes[].id` | Letters, digits, `_` and `-`, at most 64. Edges and run history refer to it, so it must not change when a node is renamed. |
| `nodes[].type`, `type_version` | Which kind of node, and which version of its behaviour. A workflow keeps its version until someone changes it. |
| `nodes[].name` | The name people see |
| `nodes[].settings` | Checked against the node type. **Never put a password or key here**: definitions are kept for good. |
| `edges[].source_port`, `target_port` | Named ends of a connection. `main` unless given. |
| `metadata` | On the workflow and on each node. For the editor and for fields of imported workflows. Never changes a run. |

A field that isn't listed is refused. So are values that PostgreSQL can't store: `NaN`, infinite numbers,
null characters and incomplete Unicode. A workflow has at most 500 nodes and 5000 edges.

## Two levels of checks

1. **Well formed.** The fields above are right. A draft only needs this, so unfinished work can be saved.
2. **Can run.** `find_problems()` returns an empty list. Publishing needs this.

`find_problems()` reports everything at once. Each problem has a code, a message, and the nodes or the edge
it belongs to.

| Code | Meaning |
| --- | --- |
| `no_nodes` | The workflow is empty |
| `duplicate_node` | Several nodes have the same ID |
| `unknown_type` | The node type or its version doesn't exist |
| `invalid_setting` | A setting is missing, wrong or unknown |
| `unknown_node`, `unknown_port` | An edge leads to something that doesn't exist |
| `duplicate_edge` | The same connection exists twice |
| `cycle` | Nodes form a loop. Loops that share a node may appear one after another. |

## How a run proceeds

- A node without incoming edges starts at once. There can be several.
- Every other node waits until all nodes before it have ended.
- It then **runs** if at least one connection to it was taken, and is **skipped** otherwise.
- A connection is taken if its source succeeded and used that output port.
- A node runs at most once in a run, even if several connections lead to it. It receives their data as a
  list for each input port, in the order of the edges.
- If a node **fails**, the run fails. Nodes that haven't started are cancelled. Nodes that are running may
  finish, and their results are kept.

In the example, `archive` always runs. For a large order it waits for `review`. For a small one `review` is
skipped, and `archive` continues directly.
