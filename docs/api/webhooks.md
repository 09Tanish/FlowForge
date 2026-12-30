# Webhooks API

A webhook lets another system start a run of a workflow with a signed request. It runs the **newest published
version** at the time of the delivery. It needs [`CREDENTIALS_KEY`](credentials.md#the-key).

| Request | Purpose | Success |
| --- | --- | --- |
| `POST /workflows/{id}/webhooks` | Create one. Shows the secret, once | 201 |
| `GET /webhooks` | List them, newest first. Filter: `workflow_id` | 200 |
| `GET /webhooks/{id}` | Read one | 200 |
| `PATCH /webhooks/{id}` | Change `name`, `enabled` or `max_body_bytes` | 200 |
| `POST /webhooks/{id}/rotate` | A new secret, shown once. The old one stops at once | 200 |
| `GET /webhooks/{id}/deliveries` | The runs that it started: `delivery_id`, `run_id`, `state`, `created_at` | 200 |
| `POST /hooks/{id}` | Deliver | 202 |

`POST /workflows/{id}/webhooks` takes `name` and `max_body_bytes` (default 256 KiB, at most 1 MiB). A webhook has
`id`, `workflow_id`, `name`, `path`, `enabled`, `max_body_bytes`, `created_at`, `updated_at` and
`last_received_at`, and after creation or rotation also `secret`. It can't be deleted, only disabled.

## Delivering

The body is a JSON object. It becomes the input of the run. Three headers:

| Header | Value |
| --- | --- |
| `X-FlowForge-Timestamp` | Now, in whole seconds since 1970. At most 5 minutes off |
| `X-FlowForge-Delivery` | An ID of this delivery, 1 to 100 visible ASCII characters |
| `X-FlowForge-Signature` | `v1=` and the HMAC-SHA256 in hex, keyed with the secret, of `timestamp + "." + delivery + "." + body` |

```bash
BODY='{"order": {"customer": "Example Ltd", "total": 1250}}'
TIME=$(date +%s); ID=order-1001
SIGNATURE=$(printf '%s.%s.%s' "$TIME" "$ID" "$BODY" | openssl dgst -sha256 -hmac "$SECRET" -r | cut -d' ' -f1)
curl -X POST http://localhost:8000/api/v1/hooks/$WEBHOOK -d "$BODY" \
  -H "X-FlowForge-Timestamp: $TIME" -H "X-FlowForge-Delivery: $ID" -H "X-FlowForge-Signature: v1=$SIGNATURE"
```

The answer is `202 {"run_id": "..."}`. The run is executed later.

- **Repeating a delivery** with the same ID gives the same run, as long as the run [is kept](../architecture/retention.md), also after a new version was published.
  Sign it again, with the current time. The same ID with another body gives `409 idempotency_key_reused`.
- A run of a delivery has the idempotency key `hook:<webhook>:<delivery>`. `POST /workflows/{id}/runs` refuses
  keys that start with `hook:` or `schedule:`.

| Status | Code | When |
| --- | --- | --- |
| 401 | `invalid_signature` | Unknown or disabled webhook, wrong signature, old timestamp, bad delivery ID. All look the same |
| 400 | `invalid_json` | The body isn't a JSON object |
| 413 | `content_too_large` | Larger than the webhook allows |
| 409 | `workflow_not_published`, `workflow_archived`, or the refusals of [runs](runs.md) | No run can be created |
| 503 | `credentials_not_configured` | No key is set |

There is no limit on the number of deliveries. Whoever has the secret can create runs as fast as the API answers.
