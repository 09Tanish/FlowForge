# Phase 0 defect register

Commit reviewed: `09c7410d1492db26e00d47a1e33afd8855353251`. Nothing here has been fixed.

| ID | Title | Severity | Fix before merge | Blocks Phase 1 |
| --- | --- | --- | --- | --- |
| F-01 | Integration tests replace the developer's API image | P1 | Yes | Yes |
| F-02 | Stack traces and exception messages reach the logs | P2 | Yes | Yes |
| F-03 | Logged error location points into libraries | P2 | Yes | Yes |
| F-04 | Shutdown hangs and is killed when PostgreSQL stops responding | P2 | Yes | Yes |
| F-05 | Dashboard overflows on tablets | P2 | Yes | No |
| F-06 | Timeouts and hung dependencies have no tests | P2 | Yes, with F-04 | Yes |
| F-07 | Wrong explanation when only readiness fails | P3 | No | No |
| F-08 | An old poll can overwrite a newer result | P3 | No | No |
| F-09 | Concurrent migrations aren't locked | P3 | No | No, fix early in Phase 1 |
| F-10 | First readiness check can take twice its limit | P3 | No | No |
| F-11 | Non-standard HTTP status becomes a 500 | P3 | No | No |
| F-12 | CI leaves out some checks and diagnostics | P3 | No | No |
| F-13 | Testing and setup guides don't match CI or Windows PowerShell | P3 | No | No |
| F-14 | The dev server leaves an untracked `AGENTS.md` | P3 | No | No |

There are no P0 findings. All findings were reproduced by running the code, except F-12 and F-13, which
come from reading it.

## P1

### F-01 Integration tests replace the developer's API image

- **Category:** Infrastructure, isolation
- **Location:** `docker-compose.yml:53` and `:62`, `tests/integration/conftest.py:70`
- **Evidence:** With a development stack running, the integration tests were run from a second checkout
  whose API title had been changed. `flowforge-api:latest` changed from `577d24336dd5` to
  `72856f164488`. A plain `docker compose up -d` in the first checkout then recreated `migrate` and
  `api`, and the API answered with the title `OTHER BRANCH`.
- **Root cause:** The image name is fixed, so every Compose project shares it. Containers, networks and
  volumes are separate, because their names include the project.
- **Impact:** A developer can unknowingly run another branch's API **and migrations** against their own
  database. No data was lost in the test: PostgreSQL and Redis markers survived. Once Phase 1 adds
  tables, the schema itself is at risk.
- **Correction:** Give the image a name that includes the project, for example
  `${COMPOSE_PROJECT_NAME}-api`, for both services.
- **Regression test:** Assert that the image ID of `flowforge-api` is the same before and after the
  suite, or that the test stack's image name contains `flowforge-test`.
- **Blocks Phase 1:** Yes

## P2

### F-02 Stack traces and exception messages reach the logs

- **Category:** Security, logging, acceptance
- **Location:** `apps/api/flowforge_api/main.py:24-37`, `apps/api/migrations/env.py:32`; claim in
  `docs/architecture/technology-decisions.md:24`
- **Evidence:** An error raised during startup, and another during shutdown, each carried a planted
  secret. Both times the full trace and the secret were logged. Migrations against an unreachable
  database, a wrong password and a failing statement printed plain-text tracebacks (165 to 226 lines).
  The real wrong password was not in that output.
- **Root cause:** Starlette and Uvicorn send lifespan failures as already formatted text, which
  `JsonFormatter` can't recognise. Alembic failures leave the process as uncaught exceptions.
- **Impact:** Breaks an explicit Phase 0 requirement and a documented claim. Migration logs stop being
  JSON exactly when they matter.
- **Correction:** Catch and log failures in `lifespan` and in `migrations/env.py` through the shared
  formatter, then exit with an error. If the owner prefers traces for migrations, change the rule and
  the documents.
- **Regression test:** Run a failing startup and a failing migration as subprocesses. Assert that every
  line is JSON, that a planted secret is absent and that the exit code isn't 0.
- **Blocks Phase 1:** Yes, because migrations start to do real work there

### F-03 Logged error location points into libraries

- **Category:** Diagnosability
- **Location:** `apps/api/flowforge_api/logging.py:33-34`
- **Evidence:** A route with a bad query logged `ProgrammingError` at
  `sqlalchemy/dialects/postgresql/asyncpg.py:855`. A task-group failure logged `ExceptionGroup` at
  `asyncio/taskgroups.py:173`. Neither names FlowForge code.
- **Root cause:** Only the innermost frame is logged, and nested or chained exceptions are ignored.
- **Impact:** With traces removed on purpose, this line is the only clue. For most database errors it
  says nothing about where the fault is.
- **Correction:** Log the list of frames that belong to `flowforge_api` (file, line, function) and the
  types of the cause and of grouped errors. Still leave messages out.
- **Regression test:** Raise a database error in a route, and assert that the log names the route's file.
- **Blocks Phase 1:** Yes. An engine can't be debugged this way.

### F-04 Shutdown hangs and is killed when PostgreSQL stops responding

- **Category:** Reliability
- **Location:** `apps/api/flowforge_api/main.py:33-36`
- **Evidence:** With PostgreSQL paused, `docker compose stop api` took 15 to 16 seconds and ended with
  exit code 137, in 2 of 2 runs. The control run took 1 second and ended with 0.
- **Root cause:** Closing the pool has no time limit. `SHUTDOWN_TIMEOUT_SECONDS` covers open requests
  only.
- **Impact:** The process is killed and "connections closed" is never logged. Workers that copy this
  pattern would be killed in the middle of a step.
- **Correction:** Limit the closing of Redis and the pool with `asyncio.timeout`, and log when the limit
  is reached.
- **Regression test:** Pause PostgreSQL, stop the API, assert exit code 0 within the limit.
- **Blocks Phase 1:** Yes, because the worker will reuse the pattern

### F-05 Dashboard overflows on tablets

- **Category:** Frontend, responsive layout
- **Location:** `apps/web/components/system-map.tsx:48-52`
- **Evidence:** At 768 × 1024 the page is 18 px wider than the screen. The Redis and PostgreSQL cards and
  the "Phase" column are cut off, and the first two cards shrink to 118 and 108 px. The other five
  sizes have no overflow.
- **Root cause:** The four-column layout starts at 768 px of screen width, where the sidebar leaves only
  about 460 px for it.
- **Impact:** The main page needs sideways scrolling on a common tablet size.
- **Correction:** Start the horizontal layout at `lg`, or use a container query.
- **Regression test:** Extend the overflow check in `tests/e2e/smoke.spec.ts` to 768 px.
- **Blocks Phase 1:** No

### F-06 Timeouts and hung dependencies have no tests

- **Category:** Testing
- **Location:** `apps/api/tests/test_app.py`, `tests/integration/test_stack.py`
- **Evidence:** Removing the readiness timeout, the connection timeouts or the pool's pre-ping left all 21
  unit tests passing. The integration suite only stops containers, which fails at once, and never makes
  one hang.
- **Root cause:** Only refused connections are simulated.
- **Impact:** Bounded timeouts were an explicit requirement and could be lost unnoticed. F-04 and F-10
  went unseen for this reason.
- **Correction and regression test:** Add a case that pauses each dependency and asserts a 503 within a
  stated time, followed by recovery.
- **Blocks Phase 1:** Yes, together with F-04

## P3

### F-07 Wrong explanation when only readiness fails

- **Category:** Frontend
- **Location:** `apps/web/components/connection-error.tsx:18-23`, `components/system-map.tsx:11`
- **Evidence:** With only `/ready` blocked, the page said "The API gave an answer this page can't use" and
  "Unknown while the API is down", next to "API connected" and "API: Working".
- **Root cause:** The unreachable message also requires the health check to have failed.
- **Impact:** Contradictory advice in a rare case.
- **Correction:** Choose the message from the error's kind alone, and shorten the label to "Unknown".
- **Regression test:** A component test with health answering and readiness down.
- **Blocks Phase 1:** No

### F-08 An old poll can overwrite a newer result

- **Category:** Frontend, stale data
- **Location:** `apps/web/lib/system-status.tsx:57-73`
- **Evidence:** With a slow failing poll in progress, "Check again" showed "System healthy". When the old
  poll ended, the page went back to "System unhealthy".
- **Root cause:** Results are applied in order of arrival, and earlier requests aren't cancelled.
- **Impact:** A false outage until the next poll, at most about 15 seconds.
- **Correction:** Ignore any result that isn't from the latest check.
- **Regression test:** A component test with answers out of order.
- **Blocks Phase 1:** No

### F-09 Concurrent migrations aren't locked

- **Category:** Database
- **Location:** `apps/api/migrations/env.py:13-16`
- **Evidence:** With a real two-table migration, two simultaneous upgrades ran three times. Twice, one of
  them failed with `UniqueViolationError`. The schema was correct every time.
- **Root cause:** No advisory lock around the upgrade.
- **Impact:** A failed job when two deployments overlap. No corruption was seen.
- **Correction:** Take a PostgreSQL advisory lock in `run_migrations`.
- **Regression test:** Run two upgrades at once and expect both to succeed.
- **Blocks Phase 1:** No, but fix it with the first real migration

### F-10 First readiness check can take twice its limit

- **Category:** Reliability
- **Location:** `apps/api/flowforge_api/health.py:35-38`
- **Evidence:** With PostgreSQL paused and a pooled connection open, the first check took 4.0 seconds
  against a limit of 2. Later ones took 2.0, also with 30 at once.
- **Root cause:** Probably the driver's own wait while it drops the hung connection. The timing fits, but
  this wasn't traced.
- **Impact:** Small at the default. At the largest allowed setting of 30 seconds it could reach a minute.
- **Correction:** Return at the limit without waiting for the cleanup, or document the real limit.
- **Regression test:** Covered by F-06.
- **Blocks Phase 1:** No

### F-11 Non-standard HTTP status becomes a 500

- **Category:** Backend
- **Location:** `apps/api/flowforge_api/errors.py:33`
- **Evidence:** `HTTPException(499)` answered 500 and logged a `ValueError`.
- **Root cause:** `HTTPStatus(status)` accepts registered codes only.
- **Impact:** None today, because no route uses such a code.
- **Correction:** Fall back to a general code.
- **Regression test:** One unit test with status 499.
- **Blocks Phase 1:** No

### F-12 CI leaves out some checks and diagnostics

- **Category:** CI
- **Location:** `.github/workflows/ci.yml:71-86` and `:88-118`
- **Evidence:** `tests/e2e` is type-checked but never linted or checked for formatting. When the
  integration job fails, the fixture removes the containers before their logs are saved. No job audits
  dependencies.
- **Root cause:** Omissions in the workflow.
- **Impact:** Slower diagnosis, and unnoticed style or advisory problems.
- **Correction:** Add the checks, and print the container logs in the fixture when a test fails.
- **Regression test:** Not applicable.
- **Blocks Phase 1:** No

### F-13 Testing and setup guides don't match CI or Windows PowerShell

- **Category:** Documentation
- **Location:** `docs/development/testing.md:13`, `:37` and `:66`; `CLAUDE.md`
- **Evidence:** The guide says CI runs "all of this", but CI also type-checks both test folders, which
  the guide leaves out. Commands joined with `&&` fail in Windows PowerShell 5.1. They work in
  PowerShell 7 and Git Bash.
- **Root cause:** The guides were written and checked on Linux only.
- **Impact:** A contributor can pass every documented check and fail CI.
- **Correction:** Add the missing commands and put each command in its own block.
- **Regression test:** Not applicable.
- **Blocks Phase 1:** No

### F-14 The dev server leaves an untracked `AGENTS.md`

- **Category:** Developer experience
- **Location:** `apps/web/next.config.ts`
- **Evidence:** After `npm run dev` in a clean clone, `git status` showed `apps/web/AGENTS.md`.
- **Root cause:** Next.js generates it unless `agentRules: false` is set.
- **Impact:** It can be committed by accident, and it adds instructions for AI tools beside `CLAUDE.md`.
- **Correction:** Set `agentRules: false`, or commit the file on purpose.
- **Regression test:** Not applicable.
- **Blocks Phase 1:** No

## Recommendations, not defects

- **R-1** Production accepts one-character passwords and `localhost` origins. Add a minimum length by
  Phase 5.
- **R-2** Pin third-party actions, above all `astral-sh/setup-uv`, by commit, and pin images by digest.
- **R-3** `main` isn't protected. Require the four CI jobs before merging.
- **R-4** Serve `/docs` only outside production. It also loads its scripts from a public CDN.
- **R-5** Pause polling while the browser tab is hidden, and show when the status was last checked.
- **R-6** At 1920 px the content stays left-aligned and about a third of the screen is empty. Decide this
  with the workflow editor, which needs the full width.

## Not verified

- Known vulnerabilities in the container images. The scanner's image is on a host this environment
  blocks.
- Anything on Windows or with Docker Desktop.
