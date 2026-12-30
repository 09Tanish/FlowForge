# Workflows API

Everything is under `/api/v1`. A running API describes itself at `/docs` and `/api/v1/openapi.json`. The
answers below are real, shortened where marked with `…`.

**Every request needs a [sign-in](auth.md)**, in the header `Authorization: Bearer …`. The examples leave it out. Which
[role](../architecture/security.md#roles) may do what is one table. Don't put passwords or keys into workflows: they
are stored as readable text, and FlowForge can't recognise them.

| Request | Purpose | Success |
| --- | --- | --- |
| `POST /workflows` | Create a workflow with a draft | 201 |
| `GET /workflows` | List workflows, newest first. `include_archived=true` adds archived ones. | 200 |
| `GET /workflows/{id}` | Read a workflow and its draft | 200 |
| `PATCH /workflows/{id}` | Change the draft | 200 |
| `POST /workflows/{id}/validate` | Check the draft without changing anything | 200 |
| `POST /workflows/{id}/publish` | Publish the draft as the next version | 201 |
| `GET /workflows/{id}/versions` | List versions, newest first | 200 |
| `GET /workflows/{id}/versions/{version}` | Read a version | 200 |
| `POST /workflows/{id}/archive` | Archive, and keep everything | 200 |
| `POST /workflows/{id}/runs` | Create a run: see [runs](runs.md) | 201 |

## From a draft to a version

### 1. Create

```bash
curl -i -X POST http://localhost:8000/api/v1/workflows -H 'Content-Type: application/json' -d '{
  "name": "Welcome",
  "nodes": [
    {"id": "start", "type": "core.manual_start", "type_version": 1, "name": "Start"},
    {"id": "greeting", "type": "core.constant", "type_version": 1, "name": "Greeting",
     "settings": {"value": "Hello"}}
  ]
}'
```

`201`, with `ETag: "1"` and `Location: /api/v1/workflows/07cc7517-c933-4bb7-bca3-9c11115b7eba`:

```json
{
  "id": "07cc7517-c933-4bb7-bca3-9c11115b7eba",
  "name": "Welcome",
  "revision": 1,
  "latest_version": null,
  "created_at": "2026-12-22T22:03:31.032507Z",
  "updated_at": "2026-12-22T22:03:31.032507Z",
  "archived_at": null,
  "draft": { "schema_version": 1, "id": "07cc7517-…", "version": 1, "name": "Welcome", "nodes": ["…"], "edges": [] }
}
```

The body has the fields of a [workflow definition](../architecture/workflow-definition.md). Only `name` is
required. The server decides `id` and `version`, and ignores them in a body.

### 2. Validate

```bash
curl -X POST http://localhost:8000/api/v1/workflows/07cc7517-c933-4bb7-bca3-9c11115b7eba/validate
```

`200`, because the check itself worked. [Graph validation](../architecture/graph-validation.md) explains every
code.

```json
{
  "is_valid": false,
  "issues": [
    {
      "code": "missing_input",
      "severity": "error",
      "message": "Nothing is connected to input 'main' of 'greeting'.",
      "path": "/nodes/1",
      "nodes": ["greeting"],
      "edges": [],
      "hint": "Connect a node to 'main', or remove 'greeting'."
    }
  ]
}
```

### 3. Change

```bash
curl -i -X PATCH http://localhost:8000/api/v1/workflows/07cc7517-c933-4bb7-bca3-9c11115b7eba \
  -H 'Content-Type: application/json' -H 'If-Match: "1"' \
  -d '{"edges": [{"id": "e1", "source": "start", "target": "greeting"}]}'
```

`200`, with `ETag: "2"` and the workflow. **A field in the body replaces the whole field of the draft.** To
change one node, send all nodes. Fields that aren't sent stay as they are.

The same request again gives `412`, because the workflow now has revision 2:

```json
{
  "error": {
    "code": "revision_outdated",
    "message": "The workflow has changed in the meantime. Read it again.",
    "request_id": "4416afdc-33ba-437e-9be4-2cfccf6d74a1"
  }
}
```

### 4. Publish

```bash
curl -i -X POST http://localhost:8000/api/v1/workflows/07cc7517-c933-4bb7-bca3-9c11115b7eba/publish \
  -H 'If-Match: "2"'
```

`201`, with `ETag: "3"` and `Location: /api/v1/workflows/07cc7517-…/versions/1`:

```json
{
  "workflow_id": "07cc7517-c933-4bb7-bca3-9c11115b7eba",
  "version": 1,
  "published_at": "2026-12-22T22:03:31.069350Z",
  "definition": { "version": 1, "name": "Welcome", "…": "…" },
  "revision": 3,
  "warnings": []
}
```

The draft goes on as version 2. If it has errors, the answer is `422 invalid_workflow` with the same `issues` as
in step 2, and nothing is published.

### 5. Archive

```bash
curl -X POST http://localhost:8000/api/v1/workflows/07cc7517-c933-4bb7-bca3-9c11115b7eba/archive \
  -H 'If-Match: "3"'
```

`200`, with `archived_at` set. The workflow can still be read, but not changed, published or run.

## Rules for every request

### Changes need the revision

`PATCH`, `publish` and `archive` need `If-Match` with the last `ETag`, including the quotation marks. This
prevents two people from overwriting each other's changes.

### Lists come in pages

`limit` is 1 to 100, and 50 if missing. If `next_cursor` isn't null, send it as `cursor` for the next page, with
the same filters. Its content has no meaning for clients. Entries added in the meantime don't move the pages.

```json
{ "items": [{ "id": "07cc7517-…", "name": "Welcome", "revision": 3, "latest_version": 1, "…": "…" }], "next_cursor": null }
```

### Errors have one shape

`code` is for programs, `message` for people. `request_id` is also in the header `X-Request-ID` and in the log.
`issues` describes problems of a workflow, and `fields` those of other values. Values that were sent are never
repeated.

| Status | Code | Meaning |
| --- | --- | --- |
| 400 | `invalid_json` | Not JSON, or a key appears twice |
| 404 | `workflow_not_found`, `version_not_found` | |
| 409 | `workflow_archived` | An archived workflow doesn't change |
| 409 | `retries_not_enabled` | A draft in [format 2](../architecture/workflow-definition.md#format-2) can't be published while [the switch](../architecture/phase-2c-readiness.md#the-switch) is closed |
| 409 | `workers_outdated` | The same while it is open, but a worker can't read format 2 yet. Update the workers first. |
| 412 | `revision_outdated` | Read the workflow again |
| 413 | `content_too_large` | More than 10 MiB |
| 415 | `unsupported_media_type` | The body isn't `application/json` |
| 422 | `invalid_format` | The draft isn't well formed, so it wasn't saved. Format 2 is refused like this while the switch is closed. |
| 422 | `invalid_workflow` | The draft has errors, so it wasn't published |
| 422 | `unprocessable_content` | A parameter or header isn't valid |
| 428 | `revision_required` | `If-Match` is missing |
| 503 | `database_unavailable` | Nobody knows whether a change was saved. Read before repeating it. |

Creating a workflow has no key against repetition. After a 503, look in the list before trying again.
