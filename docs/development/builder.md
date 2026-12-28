# The workflow builder

**Built, not yet accepted.** Phase 3, decision [D-3](../IMPLEMENTATION_DECISIONS.md). Open **Workflows**, give a new workflow a name, and
it opens at `/workflows/{id}`. Screenshots with synthetic data are in [demonstrations/phase-3](../demonstrations/phase-3/).

## Using it

| To | Do |
| --- | --- |
| Add a node | Click it in the library, press Enter on it, or drag it onto the graph |
| Connect | Drag from an output to an input, or select a node and use **Connect to…** in the panel |
| Select several | Ctrl or Command and click, or hold Shift and draw a box |
| Move | Drag, or select the node (Enter) and use the arrow keys |
| Delete | Delete or Backspace with the graph focused, or the button in the panel |
| Undo, redo | Ctrl+Z, Ctrl+Shift+Z (Command on a Mac), up to 100 steps |

A connection that the contracts don't allow is refused before it is made, with the reason: incompatible types, a second connection into an
input that takes one, a loop or a duplicate. The API checks everything again (**Check**, **Publish**).

**Save** sends only what changed, with the revision. If somebody else saved first, a dialogue shows both. Nothing is overwritten without a
second confirmation. **Publish** saves first. **Versions** opens a published version read only, and can copy it into the draft.

**Run** starts a published version, never unsaved changes. If no answer arrives, trying again sends the same `Idempotency-Key`.

## What is kept

The builder edits the definition itself. Fields that it doesn't know, such as other `metadata`, `retry`, `limits` and node types of a later
release, stay as they are. It adds `metadata.editor.x` and `.y` to nodes. Nodes without a position are laid out in columns.

## Code

| File | Contents |
| --- | --- |
| `apps/web/lib/definition.ts` | Connection rules, editing, layout, history. No React. |
| `apps/web/lib/schema.ts` | Which control a property of `settings_schema` gets |
| `apps/web/lib/workflows.ts` | The requests, all through `request` of `lib/api.ts` |
| `apps/web/components/builder/` | The graph ([React Flow](https://reactflow.dev)), library, panel and dialogues |

The settings form comes from the JSON Schema of `GET /node-types`: strings, numbers, booleans, choices, maps of strings, and a JSON editor
for everything else. A string with `"format": "credential-id"` is a choice of `GET /credentials`. The only rule for one node type: a
condition with `exists` has no value.

`apps/web/tests/node-types.json` is a saved answer of `GET /node-types`, for the tests.

## Limits

- Numbers are those of the browser. A workflow with whole numbers beyond 2^53 can't be saved here, so that they aren't rounded. `1.0` is
  saved as `1`.
- Leaving with unsaved changes asks first, for links and for closing the tab. The back button of the browser doesn't.
- Nodes can't be copied and pasted.
- The graph of an execution asks for all steps, 100 at a time, and less often the larger the run is. One measurement with a chain of
  1,000 nodes on 4 shared cores: the builder and the execution page showed their graph in under 2 s. Only the nodes in view are drawn.
