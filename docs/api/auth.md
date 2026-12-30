# Sign-in, users and audit log API

How it works and why is in [security](../architecture/security.md). General rules, such as pages and errors, are in
[workflows](workflows.md#rules-for-every-request).

| Request | Purpose | Who | Success |
| --- | --- | --- | --- |
| `GET /auth` | Is a sign-in needed, and is there any user yet? | Anyone | 200 |
| `POST /auth/sign-in` | Name and password for a token and a cookie | Anyone | 200 |
| `POST /auth/refresh` | A new token for the cookie | The browser that signed in | 200 |
| `POST /auth/sign-out` | End this session | The same | 204 |
| `GET /auth/me` | Name, role, and whether a new password is needed | Signed in | 200 |
| `PUT /auth/password` | `{"current": …, "new": …}`. Ends all other sessions of this person | Signed in | 204 |
| `GET /users`, `POST /users` | List and create | Administrator | 200, 201 |
| `PATCH /users/{id}` | `role`, `disabled`, `password`, each optional | Administrator | 200 |
| `GET /audit` | Who changed what, newest first. Filters: `user_id`, `target_id` | Administrator | 200 |

## Sign in

```bash
curl -c cookies.txt -X POST http://localhost:8000/api/v1/auth/sign-in \
  -H 'Content-Type: application/json' -d @sign-in.json
```

`sign-in.json` has `{"name": …, "password": …}`. In a file, the password doesn't get into the history of the shell. The answer:

```json
{ "access_token": "…", "expires_in": 900, "name": "maria", "role": "editor", "must_change_password": false }
```

Every other request needs `Authorization: Bearer <access_token>`. After 15 minutes, `POST /auth/refresh` with the cookie
gives the next one, and replaces the cookie.

## Errors

| Status | Code | Meaning |
| --- | --- | --- |
| 401 | `not_signed_in` | No token, or it is wrong, too old, or its session has ended. Refresh or sign in. |
| 401 | `wrong_credentials` | Name or password is wrong, or the user is disabled. The answer doesn't say which. |
| 403 | `forbidden` | The [role](../architecture/security.md#roles) isn't enough |
| 403 | `password_change_required` | Somebody else chose the password. Only `/auth/me` and `/auth/password` work until it is replaced. |
| 403 | `origin_not_allowed` | The page that asks isn't in `CORS_ORIGINS` |
| 409 | `last_administrator` | Nobody could manage users any more |
| 409 | `name_taken` | |
| 409 | `sign_in_disabled` | `API_AUTH_ENABLED=false`, so there is no "me" |
| 422 | `weak_password` | The message says what to change |
| 429 | `too_many_requests` | `Retry-After` has the seconds |

## The audit log

```json
{
  "id": 42, "at": "2026-12-28T12:00:00Z", "user_id": "…", "user_name": "maria",
  "action": "cancel_run", "target_id": "…", "about": null, "request_id": "…"
}
```

`action` is the name of the request in the API. `about` exists only where the ID isn't enough: which role somebody got, or which steps in doubt
were confirmed for a recovery. **Contents are never in it**: no inputs, no definitions, no passwords.
