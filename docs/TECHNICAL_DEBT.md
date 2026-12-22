# Technical debt

Open findings with their evidence. An entry leaves this list only when it is corrected and a test or a
check proves it. Permanent limits of the current design are in [known issues](KNOWN_ISSUES.md).

F-01 to F-06 are corrected: see [Phase 0 acceptance](acceptance/phase-0-acceptance.md). Later corrections are
listed at the end. Full details of F-07
to F-14 are in the
[defect register](https://github.com/09Tanish/FlowForge/blob/b5335dd6af887a01ea56242656fded77b99c9a38/docs/reviews/phase-0-defect-register.md)
on the audit branch.

## Needed at a fixed point

| ID | Severity | Finding | Correct before |
| --- | --- | --- | --- |
| F-17 | P2 | Redis commands retry for far longer than the configured limit | **Redis carries any work** |

### F-17 Redis commands retry for far longer than the configured limit

- **Where:** `apps/api/flowforge_api/redis.py`
- **Evidence:** With `DEPENDENCY_TIMEOUT_SECONDS` at its default of 2, one `PING` to a server that never
  answers took 26 seconds and 11 connections. The client retries ten times by default. Readiness isn't
  affected, because it has its own limit.
- **Risk:** A worker or dispatcher would stall on a hung Redis. A repeated `XADD` could also add the same
  task twice, although duplicates are allowed for in
  [0001](decisions/0001-postgres-truth-redis-delivery.md).
- **Correction:** Set the number of retries explicitly, and give a blocking `XREADGROUP` its own longer
  timeout.
- **Proof needed:** A command to a frozen Redis ends within a stated time.

## Correct when the area is next changed

| ID | Severity | Finding | Where |
| --- | --- | --- | --- |
| F-07 | P3 | Contradictory explanation when only readiness fails | `connection-error.tsx`, `system-map.tsx` |
| F-08 | P3 | An old poll can overwrite a newer result for up to 15 seconds | `system-status.tsx` |
| F-10 | P3 | The first readiness check can take 4 seconds against a limit of 2 | `health.py` |
| F-11 | P3 | An `HTTPException` with a non-standard status becomes a 500 | `errors.py` |
| F-12 | P3 | CI doesn't lint `tests/e2e`, save container logs of a failed integration run, or audit dependencies | `ci.yml` |
| F-14 | P3 | `npm run dev` creates an untracked `AGENTS.md` | `next.config.ts` |
| F-16 | P3 | The container images contain packages with known vulnerabilities | Dockerfiles, `docker-compose.yml` |

### F-16 Known vulnerabilities in the container images

Scanned on 2026-12-22 with Trivy 0.77.0. The numbers count distinct vulnerabilities.

| Image | Critical | High | Where they are |
| --- | --- | --- | --- |
| API | 0 | 21 | 16 in Debian packages, none with a fix yet. 5 in libraries bundled with `pip`. |
| Web | 0 | 24 | 1 in Alpine. 23 in packages bundled with `npm`. |
| PostgreSQL 17.12 | 1 | 30 | 1 high in Alpine, the rest in `gosu`, a start-up helper: CVE-2025-68121 is the critical one |
| Redis 8.12.2 | 0 | 3 | Alpine |

- **None is in a FlowForge dependency.** The running API and web server use neither `pip` nor `npm`.
- **Not checked:** whether each one can be exploited here. The ports are bound to `127.0.0.1`.
- **Correction:** Remove `pip` and `npm` from the final images, update the base images, and add a scan to
  CI. Required before any deployment.

## Not verified

- Windows and Docker Desktop have never been tried.
- No person or session other than the author has reviewed the code.

## Planned improvements

- **The core copies the state of all steps for every event.** Measured at 0.1 ms for 10,000 steps, so a whole
  run grows faster than its size. Change it only if larger workflows are needed.
- **Secrets in workflow settings can't be detected.** Node types that need one must wait for a credential
  store.
- **Every event reads the state of the whole run.** 41 ms for each event with 10,000 steps, 13 ms with 1,000. See
  [run persistence](architecture/run-persistence.md). Decide in Phase 1C.2 whether the engine keeps it in memory.
- **The filter `state` of the run list has no index.** With a million runs, a state without any match took
  49 ms. Add one together with the engine's query for unfinished runs.
- **Nothing limits simultaneous large requests.** Several bodies of 10 MiB at once need a lot of memory.
  Phase 5, before anyone else can reach the API.
- **Runs are never deleted.** A retention rule needs the owner's decision.
- **API types are copied by hand** into the frontend. Generate them once there are more endpoints.
- **Fixed ports for integration tests.** Two runs on one machine would collide.
- **`main` isn't protected.** Requiring the five CI jobs is a repository setting for the owner.
- **Production accepts one-character passwords** and `localhost` origins. Phase 5.
- **`/docs` is public** and loads scripts from a CDN. Phase 5.
- **GitHub Actions are pinned by tag**, not by commit. Phase 5.

## Corrected since Phase 0 was accepted

| ID | Finding | Proof |
| --- | --- | --- |
| F-09 | Concurrent migrations weren't locked | `test_simultaneous_upgrades_wait_for_each_other`, three upgrades with a real table |
| F-13 | The testing guide left out two type checks, and used `&&` | The guide lists every check that CI runs, one command per block. Not tried on Windows. |
| F-15 | Errors in background work reached the log with their message | `test_failed_background_work_is_logged_without_its_message`, for tasks, callbacks, threads and destructors |
