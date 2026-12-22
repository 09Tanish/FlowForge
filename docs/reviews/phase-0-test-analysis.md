# Phase 0 test analysis

Commit reviewed: `09c7410d1492db26e00d47a1e33afd8855353251`

## Verdict

All 52 tests exist, run and pass, both locally and in the GitHub Actions logs. None is skipped. They
assert real behaviour and use few mocks. They prove the normal path and clean outages well. They don't
prove timeouts, hung dependencies, failing migrations or the server's entry point.

## What each group verifies

| Tests | Count | Verifies | Assessment |
| --- | --- | --- | --- |
| `test_config.py`: reading | 1 | Parsing, escaping, secrets absent from `repr` | Meaningful |
| `test_config.py`: invalid values | 7 | Exit code 1 and the setting's name in the log | Meaningful |
| `test_config.py`: missing value, example passwords | 2 | Refusal without leaking values | Meaningful |
| `test_app.py`: health, readiness down | 2 | Real refused connections, 503, log contents | Meaningful |
| `test_app.py`: each dependency alone | 2 | Independent results | One side is replaced by a stub. Integration covers the real case. |
| `test_app.py`: request ID, 404, validation, unhandled error | 4 | Error shape, no echoed values, CORS on errors | Meaningful. The error is raised directly in the route, which hides F-03. |
| `test_app.py`: CORS, OpenAPI | 2 | Allowed and refused origins, documented 503 | Meaningful, but exposed headers aren't checked |
| `test_app.py`: shutdown | 1 | PostgreSQL is closed even if Redis fails to close | Both sides are stubs, which hides F-04 |
| `api.test.ts` | 6 | Answers, 503 as an answer, unreachable, wrong shape, not JSON | Meaningful. No timeout case. |
| `app.test.tsx`: shell | 3 | Links, collapsed names, theme | Meaningful. The mobile menu is left to end-to-end. |
| `app.test.tsx`: status | 4 | Checking, dependency down, recovery, polling | Meaningful, but map cards aren't matched to their dependency |
| `app.test.tsx`: pages | 4 | Empty states, version, error page | Meaningful |
| `test_connectivity.py` | 2 | Real queries with a password full of special characters | Partly repeats the readiness test |
| `test_migrations.py` | 2 | Upgrade, downgrade, check, upgrade again | Sound, but the only migration is empty |
| `test_stack.py` | 5 | Readiness, two outages with recovery, user ID, shutdown and log format | The strongest tests. Outages are clean stops only. |
| `smoke.spec.ts` | 5 | Startup without console errors, navigation, lost API, theme, phone size | Meaningful. The lost API is simulated in the browser. |

## Coverage

| Suite | Result | Uncovered |
| --- | --- | --- |
| Backend unit | 92 % with branches | All of `__main__.py`; failure after a response has begun; default settings path in `create_app` |
| Frontend unit | 93 % of statements, 91 % of branches | `layout.tsx`, `not-found.tsx`, mobile menu, "unexpected answer" message |

Integration tests run `__main__.py` in a container, which this measurement doesn't count.

## Deliberate breakage

Code was broken on purpose in throwaway copies, and the unit suite was run each time. The 22 changes were
chosen where gaps were suspected, so **this is not a mutation score**. Three control changes to the
frontend were all caught, which shows the method works.

| Suite | Caught | Missed |
| --- | --- | --- |
| Backend | 2 of 14 | 12 |
| Frontend | 0 of 8 | 8 |

Missed changes that matter:

- readiness, connection and Redis timeouts removed, and pool pre-ping turned off
- a dependency's error message written to the log
- SQL parameters shown in errors
- `X-Request-ID` no longer readable by the browser, and headers of HTTP errors dropped
- a failure in the middle of a response ignored
- the server listening on all addresses
- frontend request timeout removed
- the PostgreSQL card showing the state of Redis

Some misses are harmless. The end-to-end suite does cover the mobile menu. The hidden-input setting, the
request ID reset and the state update after unmounting have a second safeguard or no visible effect.

## Reliability of the tests

- **Flakiness:** none seen. The end-to-end suite ran 6 times over with 2 workers, 30 of 30.
- **Isolation:** containers, networks and volumes are separate. The image isn't: see F-01.
- **Cleanup:** the test project was fully removed after each run.
- **Limit:** the integration ports and project name are fixed, so two runs on one machine would destroy
  each other's stack.
- **Redundant:** `test_connectivity.py` overlaps with readiness, but it is cheap and also proves the
  published ports work.

## Missing scenarios

Needed before Phase 1:

1. Each dependency hanging, with a time limit on the answer (F-06).
2. Shutdown while PostgreSQL hangs (F-04).
3. A failing startup and a failing migration, checking logs and exit code (F-02).
4. A database error's logged location (F-03).
5. The dashboard at 768 px (F-05).

Useful early in Phase 1:

6. A migration that creates tables, one that fails half-way, and two at once.
7. Data surviving `docker compose down` and `up`.
8. A real dependency outage seen in the browser.
9. Answers arriving out of order, and readiness failing alone.
