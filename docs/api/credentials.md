# Credentials API

A credential is a secret for a service outside: a token, a password or a key. A workflow only has its ID. **No
answer, log or error ever contains the secret.** The [HTTP nodes](../architecture/connectors.md) send it, only to the
hosts that the credential lists. General rules, such as pages and errors, are in
[workflows](workflows.md#rules-for-every-request). There is no sign-in yet: anyone who can reach the API can manage
credentials, though nobody can read a secret through it.

| Request | Purpose | Success |
| --- | --- | --- |
| `POST /credentials` | Store a secret | 201 |
| `GET /credentials` | List them, newest first | 200 |
| `GET /credentials/{id}` | Read one, without its secret | 200 |
| `PUT /credentials/{id}/secret` | Replace the secret | 200 |
| `DELETE /credentials/{id}` | Disable it for good, and erase its secret | 204 |

## Create

```bash
curl -X POST http://localhost:8000/api/v1/credentials -H 'Content-Type: application/json' \
  -d '{"name": "Billing", "kind": "bearer", "secret": "<token>", "allowed_hosts": ["billing.example.com"]}'
```

| Field | Meaning |
| --- | --- |
| `name` | For people, 1 to 200 characters |
| `kind` | `bearer` (`Authorization: Bearer`), `basic` (`Authorization: Basic`) or `api_key` (a header of its own) |
| `secret` | The token, password or key: printable ASCII, up to 4,000 characters. Write only |
| `username` | Only for `basic`, without `:`. Write only |
| `header` | Only for `api_key`: the header that carries the key |
| `allowed_hosts` | 1 to 50 host names, as they stand in a URL: lower case, without scheme or port |

The answer has `id`, `name`, `kind`, `header`, `allowed_hosts`, `created_at`, `updated_at` and `disabled_at`.

## Changing and ending

`PUT /credentials/{id}/secret` takes `secret`, for `basic` also `username`, and optionally new `allowed_hosts`.
The hosts can't change without a new secret, so that nobody can redirect a stored one to a server of their own.

`DELETE` disables a credential and erases its secret. The row stays, so that old workflows still name something.
It can't be enabled again. It isn't refused while workflows use it: publishing then fails with
`unknown_credential`, and a step that needs it fails with `invalid_configuration`.

## The key

Secrets are encrypted with `CREDENTIALS_KEY` (Fernet: AES with a signature), which is never in the database.
The API and the workers need it. Without it, creating and replacing answer `503 credentials_not_configured`, the
webhooks are off, and everything else works.

```bash
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

To replace the key, set the old one as `CREDENTIALS_OLD_KEY` and the new one as `CREDENTIALS_KEY`, restart the API
and the workers, then replace the secret of every credential and rotate every webhook. After that remove the old
key. Nothing re-encrypts by itself. **A lost key can't be recovered**: every secret has to be entered again.
Keep a copy of the key apart from the backups of the database.
