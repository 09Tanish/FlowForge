# Versions

Three things have a version, and they change independently.

| Version | Changes when | Field |
| --- | --- | --- |
| Format | The structure of the JSON changes | `schema_version` |
| Workflow | Someone publishes a change to a workflow | `version` |
| Node type | The settings, ports or behaviour of a type change | `type_version` |

## Rules

- A published version of a workflow never changes. A run always uses the version it started with.
- A released version of a node type never changes. A new one is registered next to it.
- FlowForge never raises a `type_version` by itself. An older one gives the warning
  `outdated_node_version`.
- A node type can only be removed when no saved workflow uses it.

## Publishing

```mermaid
sequenceDiagram
  participant C as Client
  participant A as API
  participant K as Core
  participant P as PostgreSQL
  C->>A: POST /workflows/{id}/publish, If-Match "4"
  A->>P: Begin, lock the workflow
  Note over A,P: 404, 409 if archived, 412 if the revision isn't 4
  A->>K: validate_workflow(draft)
  K-->>A: Issues
  Note over A,K: 422 with every error, and nothing is saved
  A->>P: Insert version 2 with the draft's text
  A->>P: The draft becomes version 3, revision 5
  A->>P: Commit
  A-->>C: 201, version 2, warnings, ETag "5"
```

- **Numbers are 1, 2, 3 without gaps.** The draft carries the next one, the lock lets only one publisher in,
  and the primary key would refuse a second row with the same number.
- **Nothing can change a version**, not even SQL typed by hand: a trigger refuses it.
- **Runs point to a version**, never to the draft. Editing or publishing can't affect them.
- **Archiving** stops changes, publications and new runs. Drafts, versions and runs stay readable. Runs that
  exist already aren't affected.
- Publishing an unchanged draft again creates another version. Nothing prevents it, and it does no harm.

## When the format needs a new version

| Change | New `schema_version`? |
| --- | --- |
| New node type, or new version of one | No |
| New key in `metadata` | No |
| New error code or hint | No |
| New field, even an optional one | **Yes**, because older releases refuse unknown fields |
| Removed or renamed field, or another meaning | Yes |
| Stricter rule for an existing field | Yes, because saved workflows could break it |
| Looser rule for an existing field | Yes, because older releases would refuse it |

## Migration

There is only version 1, so there is no migration code. When version 2 arrives:

1. Add a pure function to the core that turns a version 1 document into a version 2 document.
2. Migrate **when reading**, one version after another. Never rewrite a published version, because its text
   is evidence of what ran.
3. Keep the examples of the old version, and test that they still load and mean the same.
4. Save new workflows in the new version only.

An unknown `schema_version` gives `unsupported_schema_version` and nothing else, because no other message
about that document would be reliable.
