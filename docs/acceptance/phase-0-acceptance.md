# Phase 0 acceptance

**Status: accepted and merged on 2026-12-22**, on the owner's approval, after a final check of the exact
commit. Accepted with open findings, none of which blocks: see [technical debt](../TECHNICAL_DEBT.md).

## Commits

| What | Commit |
| --- | --- |
| Original implementation, as audited | `09c7410d1492db26e00d47a1e33afd8855353251` |
| Correction of F-01 to F-06 | `67f609d36931c594be6288eb82fccf0dcbe1409d` |
| Merge into `main`, [pull request 1](https://github.com/09Tanish/FlowForge/pull/1) | `e78d2cdcee501bd287234c223cb7e0a42e0f5e4f` |
| Audit evidence, branch `review/phase-0-audit` | `b5335dd6af887a01ea56242656fded77b99c9a38` |

The merge commit has exactly the same content as the corrected commit. The audit describes the original
commit and stays unchanged on its branch:
[audit](https://github.com/09Tanish/FlowForge/blob/b5335dd6af887a01ea56242656fded77b99c9a38/docs/reviews/phase-0-independent-audit.md),
[defect register](https://github.com/09Tanish/FlowForge/blob/b5335dd6af887a01ea56242656fded77b99c9a38/docs/reviews/phase-0-defect-register.md),
[test analysis](https://github.com/09Tanish/FlowForge/blob/b5335dd6af887a01ea56242656fded77b99c9a38/docs/reviews/phase-0-test-analysis.md),
[Phase 1 readiness](https://github.com/09Tanish/FlowForge/blob/b5335dd6af887a01ea56242656fded77b99c9a38/docs/reviews/phase-1-readiness.md).

> **Limit on independence.** The same AI session wrote Phase 0, audited it, corrected it and made the
> final check. No other person or separate session has reviewed the code.

## CI evidence

| Commit | Run | Result |
| --- | --- | --- |
| Original | [51115950768](https://github.com/09Tanish/FlowForge/actions/runs/51115950768) | 4 of 4 jobs passed |
| Corrected | [51122689150](https://github.com/09Tanish/FlowForge/actions/runs/51122689150) | 4 of 4 jobs passed |
| Merge, on `main` | [51127285567](https://github.com/09Tanish/FlowForge/actions/runs/51127285567) | 4 of 4 jobs passed |

The jobs are Backend, Frontend, Migrations and integration, and Docker build and end-to-end.

## Test results on `main`

| Suite | Original | Now |
| --- | --- | --- |
| Backend unit | 21 | 28 passed |
| Frontend unit | 17 | 17 passed |
| Integration, real PostgreSQL and Redis | 9 | 14 passed |
| End-to-end, browser | 5 | 9 passed |
| **Total** | **52** | **68 passed**, none skipped or failed |

## Resolution of F-01 to F-06

| ID | Correction | Regression test | Evidence |
| --- | --- | --- | --- |
| F-01 (P1) Test runs replaced the developer's API image | `docker-compose.yml`: the image name includes the Compose project | `test_the_image_belongs_to_this_project_only` | Failed before, passes now. A full test run from a second, altered checkout left the image and the running stack unchanged. |
| F-02 (P2) Stack traces and messages in logs | `middleware.py` logs startup and shutdown failures, `logging.py` logs uncaught errors | `test_failed_startup_logs_only_safe_json`, `test_failed_migration_logs_only_safe_json` | Failed before, pass now. A planted password doesn't reach the output. Remaining gap: F-15. |
| F-03 (P2) Error location pointed into libraries | `logging.py` lists the frames in FlowForge code, with causes and grouped errors | `test_library_errors_are_traced_to_our_code`, `test_only_our_files_count_as_our_code` | The first failed before, both pass now |
| F-04 (P2) Shutdown hung with PostgreSQL | `main.py` limits the closing of each connection | `test_api_stops_cleanly_while_postgres_hangs`, `test_shutdown_is_bounded_and_closes_everything` | Failed before, pass now. With both dependencies frozen: 3 seconds and exit code 0. Before, with PostgreSQL frozen: 15 to 16 seconds and exit code 137. |
| F-05 (P2) Dashboard cut off on tablets | `system-map.tsx` changes to columns at 1024 px | `fits a screen … pixels wide`, at 360, 768, 1024 and 1280 px | Failed at 768 px before, passes now |
| F-06 (P2) Timeouts and hung dependencies untested | New tests with silent servers and frozen containers | `test_readiness_is_bounded_while_a_dependency_hangs`, `test_connections_to_a_silent_server_time_out`, `test_readiness_does_not_wait_for_a_hung_dependency` | Removing any of the four timeouts now fails a test |

## Original acceptance criteria

The audit found 14 of 15 met. The exception was number 13, "documentation matches the implementation",
because of F-02. F-02 is corrected. A small part of number 13 stays open: the testing guide leaves out two
type checks that CI runs (F-13). The owner's approval accepts that.

## Final check before the merge

| Check | Result |
| --- | --- |
| Pull request at the approved commit | Yes |
| Four CI jobs passed | Yes |
| Corrections and their tests read again | Yes |
| New blocking defects | None. One new finding that doesn't block: F-15. |
| Review comments | None exist |
| Conflicts with `main` | None |

## Not verified, or verified in part

- **Windows and Docker Desktop: not run.** The files were read for obvious problems only. Lockfiles
  include Windows packages and line endings are fixed to LF. Commands joined with `&&` fail in Windows
  PowerShell 5.1 (F-13).
- **Container images: scanned on 2026-12-22 with Trivy 0.77.0.** Nothing was found in FlowForge's own
  dependencies, but the images aren't free of findings: see F-16. The API and web images were built on
  the pinned versions plus this environment's proxy certificate.
- **Redis retries: measured, not resolved.** See F-17.
