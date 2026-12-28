# Connectors

Built in Phase 4, [decision 0016](../decisions/0016-connectors.md). The code is in the core (`connectors.py`,
`paths.py`: contracts only) and in the engine (`connectors.py`, `network.py`, `worker.py`).

## Node types

| Type | Does | Repeatable |
| --- | --- | --- |
| `http.fetch` | `GET` or `HEAD` | Yes |
| `http.send` | `POST`, `PUT`, `PATCH` or `DELETE`, with `Idempotency-Key: <operation>` | **No** |
| `data.set_fields` | Adds fixed `values`, and values from `paths` of the input, to an object | Yes |
| `data.filter` | Keeps the items of a list where `path` `exists`, `equals`, `greater_than`, ... | Yes |
| `data.combine` | One object of several. For a field that two have, the later connection wins | Yes |
| `data.get` | The value at `path`, or `default` | Yes |

A path is names and list positions with dots, such as `order.lines.0.price`. Empty means everything. Nothing is
evaluated. `core.map_fields` and `core.condition` stay as they are: they know top-level field names only, and
`core.merge` makes a list, where `data.combine` makes one object.

The HTTP nodes have the settings `url`, `method`, `query`, `headers`, `timeout_seconds` (10, at most 300, and always
less than `ENGINE_STEP_TIMEOUT_SECONDS`), `expected_status` (empty: any 2xx) and `credential`. `http.send` also has
`body_path` or `body_fields`, sent as JSON. The URL itself isn't built from the input. The output is
`{"status", "headers", "body"}`: only `content-type`, `date`, `etag`, `last-modified`, `retry-after` and
`x-request-id`, and the body as JSON if the service says that it is, else as text, or null after `HEAD`.

## What may be reached

- `http` and `https` only, no user or password in the URL.
- The name is resolved once. **Every** address has to be public: no private, loopback, link-local (also the
  metadata services), shared, multicast, reserved, IPv4-mapped, NAT64, Teredo or 6to4 address. A host named in
  `CONNECTOR_ALLOWED_PRIVATE_HOSTS` (workers, default empty, as written in the URL) isn't checked.
- The connection goes to a checked address, with the name as `Host` and for TLS, which is verified. A second answer
  of DNS is never asked for.
- Redirects aren't followed, so nothing is ever sent elsewhere.
- Proxy variables of the environment are ignored: a proxy would resolve the name itself, past these checks. An
  installation that needs a proxy can't use these nodes yet.
- One time limit for the whole request, also for a service that writes slowly. Cancelling the run ends the request
  as soon as the worker notices, at most a third of the lease later.
- The answer is at most `ENGINE_MAX_DATA_BYTES`, counted after decompression (`gzip`, `deflate`).
- Headers that carry a secret or belong to the connection can't be set: use a credential.
- A [credential](../api/credentials.md) goes only to its hosts, and only over `https` (or to an allowed private
  host). If the service sends it back, it is replaced by `***` before anything is saved. This finds the secret as
  it is, not a changed form of it, such as a half or another encoding.

## What a failure means

| What happened | Code | `http.send` may be tried again? |
| --- | --- | --- |
| Name not resolved, connection or TLS failed | `dependency_unavailable` | Yes: nothing was sent |
| Address not allowed, credential not usable, 400 404 405 406 410 411 413 414 415 422 431 | `invalid_configuration` | No, permanent |
| 401, 403 | `authentication_failed` | No, permanent |
| 429 | `rate_limited` | Yes |
| 5xx (also 503), connection broke after sending | `service_failed` | **No: outcome unknown** |
| Time limit, 408 | `timeout` | **No: outcome unknown** |
| Redirect after `POST`, other statuses such as 409 | `node_failed` | **No: outcome unknown** |
| Answer too large or unreadable | `output_too_large`, `invalid_output` | No |

`http.fetch` may be repeated after all of those that are [temporary](failure-classification.md). A redirect is
`invalid_configuration` there.

`Retry-After` of 429, 503 and other 5xx answers, in seconds or as a date, is added before the delay of the
[retry policy](retry-policy.md). If it is longer than the time that the policy has left, the step fails. Retries
happen only in format 2, behind `API_RETRIES_ENABLED`, which stays `false`.

## What a crash can mean

If a worker is lost during `http.send`, the request may or may not have arrived. The step is **not** repeated: it
fails with `outcome_unknown`, and a person decides. A [recovery run](linked-recovery.md) sends the same
`Idempotency-Key`, which protects only if the service remembers it. FlowForge promises nothing about that.

If the effect did happen and its result was lost, the run can't be continued: **entering a result by hand is not
built**. It needs a new way to record what a person says a step sent, with a migration and an API of its own.
Finish such a case by hand and resolve the [review](../api/failures.md#reviews).
