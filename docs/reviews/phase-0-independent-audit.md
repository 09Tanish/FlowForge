# Phase 0 audit

- **Commit reviewed:** `09c7410d1492db26e00d47a1e33afd8855353251`, unchanged since the original report
- **Date:** 2026-12-22
- **Verdict:** **CONDITIONALLY ACCEPTED**

> **Limit on independence.** The same AI session that wrote Phase 0 did this review. Earlier claims were
> treated as unproven and everything was run again, but shared blind spots are possible. A review by
> another person or a separate session is advisable before merging.

## Executive summary

Phase 0 works and its architecture is sound. The setup reproduces from a fresh clone, and all 52 tests
pass locally and in CI. The original claims of "15 of 15" and "no outstanding defects" were wrong. This
review confirmed 14 defects: none P0, one P1, five P2 and eight P3. The most serious lets a test run
silently replace the code and migrations a developer runs against their own database.

Kinds of evidence used below:

| Mark | Meaning |
| --- | --- |
| **E** | Executed in this review |
| **G** | GitHub Actions log |
| **S** | Read in the code, not executed |

The previous engineer's report was never used as evidence.

## What exists

- **Implemented:** API with health and readiness, web shell, PostgreSQL and Redis connections, empty
  baseline migration, Compose stack, tests, CI.
- **Documentation only:** orchestrator, worker, scheduler, shared package, Prometheus, Grafana.
- **Planned:** everything about workflows. No later-phase feature was started.

## Architecture assessment

**Strengths**

- PostgreSQL as the only truth, with Redis for delivery, is the right base for crash recovery.
- The API holds no state and starts without its dependencies.
- Modules are small, and settings are created once and passed in. No unneeded abstraction was found.
- Implemented and planned parts are clearly separated in the documents.

**Risks**

- Code can't be shared with a worker yet: Docker builds see only `apps/api`. Cheap to fix now.
- How a saved step reaches Redis is undecided, and the documents disagree on whether Redis starts in
  Phase 1 or 2.
- Frontend types are written by hand and can drift from the API. Generate them from OpenAPI once there
  are more than a few endpoints.

None of these needs a major rewrite. Details are in [Phase 1 readiness](phase-1-readiness.md).

## Verification results

| Check | Result | Evidence |
| --- | --- | --- |
| Commit, open PR, CI on the same commit | PASS | E, G |
| Four CI jobs, no required step skipped | PASS | G. Only failure-only steps were skipped. |
| Locked installs, containers built, stack healthy | PASS | E, G |
| Backend tests, 21 | PASS | E, G |
| Frontend tests, 17 | PASS | E, G |
| Integration tests, 9 | PASS | E, G |
| End-to-end tests, 5 | PASS | E, G. Also 30 of 30 when repeated. |
| Lint, formatting, types | PASS | E, G |
| Restart and data persistence | PASS | E. PostgreSQL and Redis data survived `down` and `up`. |
| Outage and recovery, clean stop | PASS | E. Without restarting the API; an open page recovered in under 2 seconds. |
| Outage and recovery, hung dependency | PASS | E. 503, then recovery. The first answer took 4 seconds: F-10. |
| Graceful shutdown, normal | PASS | E |
| Graceful shutdown, hung PostgreSQL | FAIL | E: F-04 |
| No stack traces in logs | FAIL | E: F-02 |
| Test isolation: data, containers, networks | PASS | E |
| Test isolation: images | FAIL | E: F-01 |
| Migrations with real tables, failure, rollback | PASS | E |
| Concurrent migrations | FAIL | E: F-09 |
| Documented non-Docker commands, reload | PASS | E |
| `npm run dev`, all routes, hot reload | PASS | E. End-to-end suite also passed against it. F-14 found. |
| Layout at 1920, 1440, 1280, 390 and 360 px | PASS | E |
| Layout at 768 px | FAIL | E: F-05 |
| All outage states understandable | PASS | E. PostgreSQL, Redis, both, API, delayed, recovered. Exception: F-07. |
| Accessibility rules (axe), light and dark | PASS | E. No violations on five pages. Not a full manual audit. |
| Keyboard order and visible focus | PASS | E |
| Browser console, healthy | PASS | E. No errors. |
| npm and Python advisories | PASS | E. None known. |
| Secrets in the history | PASS | E. gitleaks found none. |
| Container image vulnerabilities | BLOCKED | The scanner's download host isn't reachable here |
| Windows and Docker Desktop | NOT RUN | Only Linux was available |

**Environment workaround.** Local image builds used base images that trust this environment's proxy
certificate. CI built the unmodified Dockerfiles, so nothing in the repository depends on it.

**Windows, read only (S).** Lockfiles include Windows packages, line endings are fixed to LF, asyncpg
works with the default Windows event loop, and `cp` exists in PowerShell. Commands with `&&` need
PowerShell 7: F-13.

## Original acceptance criteria

| # | Criterion | Result | Evidence |
| --- | --- | --- | --- |
| 1 | Monorepo structure exists | PASS | S |
| 2 | Frontend starts | PASS | E, G |
| 3 | Backend starts | PASS | E, G |
| 4 | PostgreSQL starts | PASS | E, G |
| 5 | Redis starts | PASS | E, G |
| 6 | Health and readiness behave correctly | PASS | E, G. Timing exception: F-10. |
| 7 | Migrations execute | PASS | E, G |
| 8 | Dependency failure and recovery verified | PASS | E, G |
| 9 | Automated tests pass | PASS | E, G |
| 10 | Lint and type checks pass | PASS | E, G |
| 11 | Docker builds succeed | PASS | E, G |
| 12 | GitHub Actions configured | PASS | G |
| 13 | Documentation matches the implementation | **FAIL** | E. "No stack traces in logs" is untrue: F-02. Also F-13. |
| 14 | No secrets or unintended files committed | PASS | E |
| 15 | Fresh checkout reproduces the setup | PASS | E, G |

**14 of 15 pass.** The original brief also asked for no stack traces in logs and for responsive layouts.
F-02 and F-05 break those.

## Defects

See the [defect register](phase-0-defect-register.md).

- **P0:** none
- **P1:** F-01 test runs replace the developer's API image
- **P2:** F-02 stack traces in logs, F-03 useless error location, F-04 shutdown hangs, F-05 tablet
  overflow, F-06 timeouts untested
- **P3:** F-07 to F-14

## Known limitations

| Limitation | Classification | Reason |
| --- | --- | --- |
| No authentication | Phase 5, or earlier if exposed | Ports are bound to `127.0.0.1`. Workflows will run code and hold credentials, so sign-in must exist before any shared use. |
| No Content-Security-Policy | Phase 5 | The page shows no user content yet. The inline theme script will need a hash. |
| ESLint 9 unsupported | Acceptable, development only | Not in the running app. Upgrade when the React plugin allows it. |
| TypeScript 6.0 | Acceptable, development only | Limited by the lint tools |
| Python packages not audited | Closed | Audited in this review, none known. Add it to CI. |
| Images not pinned by digest | Phase 5 | Exact versions limit the drift |
| Single database user | Phase 5 | It is also a superuser. Separate the migration and application roles then. |
| API address compiled into the image | Phase 5 | Harmless locally. One image can't serve several environments. |
| Container image vulnerabilities | Requires additional evidence | Scan was blocked here |

None of the known limitations must be solved before Phase 1. The blocking items are defects F-01 to F-04
and F-06.

## Missing tests

Hung dependencies, shutdown under failure, failing startup and migrations, a database error's logged
location, and the 768 px layout. See the [test analysis](phase-0-test-analysis.md).

## Technical debt

- No shared Python workspace, although the API's settings, logging and database code will be needed by
  the worker.
- One `Settings` class for every process: the migration job needs a Redis password it never uses.
- No session or transaction convention yet.
- API types copied by hand into the frontend.
- Fixed ports and project name for integration tests.

## Engineering scorecard

| Area | Score | Reason for deductions |
| --- | --- | --- |
| Architecture | 13 / 15 | −1 code can't be shared with services, −1 delivery decision open and documents disagree |
| Backend | 8 / 12 | −1 F-02, −1 F-03, −1 F-04, −1 F-10 and F-11 |
| Frontend | 7 / 10 | −2 F-05, −1 F-07 and F-08 |
| Database and migrations | 8 / 10 | −1 F-09, −1 no test runs a migration that creates anything |
| Infrastructure | 7 / 10 | −3 F-01 |
| Reliability | 8 / 10 | −1 F-04, −1 F-10 and F-08 |
| Testing | 8 / 12 | −2 F-06, −1 failing startup and migration untested, −1 map and entry point gaps |
| Security and configuration | 6 / 8 | −1 planted secret reached the log, −1 weak production password check and no automated audit |
| Documentation | 4 / 5 | −1 F-02 claim and F-13 |
| CI/CD | 4 / 5 | −1 F-12 |
| Future extensibility | 2 / 3 | −1 build context has to change for the first service |
| **Total** | **75 / 100** | |

The points are a judgement. The score doesn't outweigh F-01 or the failed criterion.

## Phase 1 readiness

Ready once the blocking defects are fixed and four decisions are made: see
[Phase 1 readiness](phase-1-readiness.md).

## Required before merge

F-01, F-02, F-03, F-04, F-05 and F-06, each with its regression test.

## Recommended after merge

F-09 with the first real migration, then F-07, F-08 and F-10 to F-14, then recommendations R-1 to R-6.

## Final decision

**CONDITIONALLY ACCEPTED**

- **Is Phase 0 engineering complete?** No. It is nearly complete: six corrections remain.
- **Is the pull request ready to merge?** No.
- **Which defects come first?** F-01, then F-02 with F-03, then F-04 with F-06, then F-05.
- **Can Phase 1 safely begin after approval?** Yes, once those are fixed and checked and the four
  decisions are recorded. Not before.
- **What is the first Phase 1 task?** The workflow definition schema with pure graph validation, after the
  decisions and the shared workspace are in place.
