# F-24: Lost attempts in a run that is always in use

Date: 2026-12-25. Severity P2. Examined commit: `f4d3856`, the merge of [PR 11](https://github.com/09Tanish/FlowForge/pull/11). The defect is in the
accepted code of milestone 2B, and older: Phase 1 had the same statement.

> **Limit on independence.** The same AI session wrote the engine, found the defect and corrected it. No other person or separate session has
> reviewed the correction.

**The owner accepted the correction on 2026-12-25**, with the [limits that remain](#limits-that-remain). One of them: beside a run that somebody keeps
locked, the target of two seconds isn't met.

## In short

| | |
| --- | --- |
| **What was wrong** | A worker dies, and the lease of its step ends. The orchestrator looked twice a second whether the run was free. In a run that several workers use, it hardly ever was. |
| **Effect** | The step was repeated much later than it should. **Nothing was lost, and nothing was executed wrongly.** |
| **Correction** | The orchestrator queues for the run like everybody else, with a limit, in a loop of its own |
| **Before and after** | One run with 4,000 parallel steps and 8 workers: P95 **51.7 → 0.64 s**, longest **56.0 → 0.80 s** after the end of the lease. The [benchmark](../benchmarks/f24-recovery.md) has all loads. |
| **Rules for the future** | [When a run is always in use](../architecture/transaction-boundaries.md#when-a-run-is-always-in-use) |

## Reproduction

Real processes, an isolated PostgreSQL and Redis, the unchanged engine, and one run with 4,000 parallel steps. Attempts of a worker that doesn't exist
are added all the time, with the functions of the product. Their lease is 0.5 seconds. **Everything below begins when a lease has ended**, so the
lease itself is never part of a delay.

| Run and workers | Losses | First look: median, P95, P99, longest | **Saved as lost**: median, P95, P99, longest |
| --- | --- | --- | --- |
| 4,000 steps, 1 worker | 358 | 0.25, 0.48, 0.50, 0.51 s | **38.76, 49.40, 51.63, 52.58 s** |
| 2 workers | 304 | 0.27, 0.48, 0.51, 0.51 s | **34.96, 43.48, 44.66, 45.27 s** |
| 4 workers | 310 | 0.25, 0.48, 0.50, 0.51 s | **37.40, 46.58, 48.52, 49.26 s** |
| 8 workers | 301 | 0.25, 0.48, 0.50, 0.51 s | **39.09, 51.74, 55.25, 56.04 s** |
| 3,000 steps and 12 small runs, 4 workers | 35 | 0.28, 0.49, 0.50, 0.51 s | **0.95, 22.38, 27.50, 29.26 s** |
| 3,000 steps, 32 losses at once, 4 workers | 448 | 0.31, 0.48, 0.50, 0.51 s | **36.68, 41.79, 43.60, 44.67 s** |
| 3,000 steps, 8 workers with 32 places each | 214 | 0.22, 0.49, 0.50, 0.51 s | **27.59, 36.47, 37.74, 38.56 s** |

- **The orchestrator looks in time, and finds nothing.** The first look after the end of a lease comes within about half a second, as intended. It is
  in vain.
- Once an attempt is noticed, everything else takes milliseconds. The only problem is getting the lock.
- **It also continues at the end.** After each attempt that is given up, a worker claims the step at once and locks the run, so that the next look is
  in vain again. The last part of such a run therefore consisted mainly of waiting.
- More workers make little difference, because the steps of one run wait for each other anyway. One worker with four places is enough.

## Root cause

```sql
SELECT runs.id FROM runs JOIN step_attempts ON … WHERE outcome IS NULL AND lease_expires_at < clock_timestamp()
ORDER BY lease_expires_at LIMIT 1 FOR UPDATE OF runs SKIP LOCKED
```

1. Workers lock a run twice for each step: for the claim and for the result. They **wait in the queue** of PostgreSQL for it.
2. If somebody waits, PostgreSQL passes the lock on. Between two owners the run is free only for a moment.
3. `SKIP LOCKED` never joins the queue. It gets the run only if it looks in exactly that moment. Otherwise it reports nothing, as if no lease had
   ended.
4. The orchestrator then pauses for 0.5 seconds.

So it isn't slow, it is **starved**, and it depends on chance. PostgreSQL's [documentation](https://www.postgresql.org/docs/17/sql-select.html) says
that `SKIP LOCKED` gives an inconsistent view and suits tables that work like a queue: there, somebody else does the skipped work. Here nobody does.

What was examined, and what wasn't the reason:

| Part | Finding |
| --- | --- |
| End of the lease, clock | Right. Only the clock of PostgreSQL counts. |
| Search for ended leases | Right and fast: 1.3 to 1.8 ms, and 6.8 ms in 99 of 100 cases, with the index `ix_step_attempts_lease` |
| Pause of the orchestrator | 0.5 s, as intended |
| Claims and results | They hold the lock for 5 to 10 ms each, and never during the execution of a node |
| Cache of the states | Works. When it can't help, loading 4,000 steps takes 30 to 45 ms with the lock. That makes the queue longer, but isn't the reason. |
| Dispatcher | Doesn't lock runs |
| Leadership | Not involved. The same happens with one orchestrator. |

## Strategies

All of them were built in throwaway copies and measured with 4 workers. Each cell has the seconds until the loss was saved: median, P95 and maximum.

| | One busy run | 32 losses at once | Beside a run that stays locked | There, small runs start after, P95 |
| --- | --- | --- | --- | --- |
| Before | 37.8, 48.4, 49.2 | 37.0, 42.0, 44.1 | 20.1, 32.2, 33.8 | 0.50 s |
| **A.** Always queue for the run, 1 s at most | 0.30, 0.54, 0.58 | 1.08, 1.90, 2.13 | 0.42, **6.42**, 7.44 | **4.87 s** |
| **B.** `SKIP LOCKED` first, then queue | 0.31, 0.56, 0.67 | 1.18, 2.04, 2.47 | 0.36, 1.00, 1.90 | **1.52 s** |
| **D.** Search, then queue for one run, in a loop of its own | 0.30, 0.50, 0.54 | 1.20, 1.97, 2.13 | 0.47, 4.71, 5.42 | 0.49 s |
| **D and E.** The same, and all losses of the run in one turn | 0.28, 0.54, 0.61 | **0.34, 0.52, 0.54** | 0.32, 0.90, 1.88 | 0.49 s |

These are single measurements, made for choosing. The [benchmark](../benchmarks/f24-recovery.md) of the final code repeats each one three times.

- **A alone is enough for one busy run.** But in the old loop, everything else waits with it. While one run stayed locked, new runs started up to 5
  seconds later.
- **B** adds a second way to the same goal. `SKIP LOCKED` saves a wait only when the run is free, and then there is none.
- **C, a fair choice,** isn't a correction by itself, because choosing another run doesn't help the busy one. It is needed as soon as there is a wait.
  See below.
- **D** keeps the start of runs independent of recovery.
- **E.** The transactions were short already. What helps is fewer turns: a turn in the queue takes about as long as the queue, so 32 losses need one
  instead of 32.

**Chosen: D and E, with the fair choice of C.** It needs one more loop and one more connection.

## The correction

`end_next_lost_attempt` in `services/engine/flowforge_engine/orchestrator.py`. How it works is described in [crash
recovery](../architecture/crash-recovery.md#when-a-lost-attempt-is-noticed).

| Requirement | How it is met |
| --- | --- |
| No unlimited wait | `lock_timeout` for this transaction: a tenth of `DATABASE_TIMEOUT_SECONDS`, so 1 second. The next time for the same run a quarter, 2.5 seconds. It also covers the attempts and steps. |
| No permanent starvation of a busy run | It is in the queue. If the queue is longer than a second, the next wait is longer. |
| No permanent starvation of other runs | A run without success gets its next turn after those that were waiting then |
| No lock on unrelated runs | One transaction locks one run |
| Nothing is given up too early | The leases are read again with the lock. A renewal needs only the attempt, so it can come during the wait. |
| No second accepted result | As before: the core decides under the lock on the run, by the number of the attempt |
| No deadlock | Who waits for a run holds nothing. A renewal locks one attempt and waits for nothing else. |
| Rollback after a limit | The transaction ends, nothing was changed, and the next search finds the attempt again |
| No network inside a transaction | As before. The dispatcher is woken after the commit. |

**Nothing in memory decides anything.** The orchestrator remembers only which runs already had their turn. If it ends, the next one begins with what
is in PostgreSQL.

### Found in my own first version

- **A new kind of starvation.** A run without success had to wait until no other run had a loss. With a steady stream of losses elsewhere, that never
  happens. `test_new_losses_do_not_keep_a_run_from_its_next_turn` failed with it: one turn, and never another. Now only losses from before count.
- **A limit that was too long counted as a problem of the run**, which would have left it alone for 60 seconds.
  `test_the_wait_for_a_step_has_the_same_limit` covers it.

## Evidence

### Tests first

| Suite | What it does | Unchanged engine | Corrected |
| --- | --- | --- | --- |
| `test_engine_contention.py` | 21 tests, step by step. The test itself holds the locks, and `pg_stat_activity` shows who waits. | 21 fail | 21 pass |
| `test_distributed_contention.py` | 12 tests with real processes: 1, 2, 4 and 8 workers on one run with 4,000 steps, small runs beside a large one, and orchestrators and databases that disappear | 12 fail | 12 pass |

Why they fail on the unchanged engine: **8 show the delay itself**: the loss isn't noticed for 5 seconds, or while the run is used 40 times in a row.
24 find that the recovery never waits for the run. One needs the new log entry. **So the tests about renewals, results and cancellations don't show
that the old engine was unsafe there.** It never got into the situation that they check.

### The scenarios

| | Scenario | Result | Proof |
| --- | --- | --- | --- |
| 1 | A lease ends while everybody wants the run | PASS | `test_a_lost_attempt_in_a_run_that_is_never_free`, `test_one_large_run_that_is_always_in_use` |
| 2 | The worker renews its lease before the recovery gets the run | PASS: it keeps its step | `test_a_renewal_while_the_recovery_waits` |
| 3 | The worker saves its result meanwhile | PASS: the result counts, whoever is first. The other changes nothing. | `test_a_result_while_the_recovery_waits` |
| 4 | Cancellation during the recovery | PASS: in both orders | `test_a_cancellation_while_the_recovery_waits` |
| 5 | A newer attempt has replaced the old one | PASS: the newer one is left alone | `test_a_newer_attempt_while_the_recovery_waits` |
| 6 | A late result after the replacement | PASS: ignored | `test_a_result_while_the_recovery_waits`, `test_engine_recovery.py` |
| 7 | PostgreSQL is away or frozen for a while | PASS: noticed afterwards, once | `test_postgres_goes_away_while_the_recovery_waits`, `test_the_connection_ends_while_the_recovery_waits` |
| 8 | The orchestrator is killed or stopped while it waits | PASS: the next one does it | `test_the_orchestrator_ends_while_its_recovery_waits` |
| 9 | The leadership changes while the recovery waits | PASS: one of the two ends the attempt, the other finds nothing | The same test, `test_two_orchestrators_wait_for_the_same_run` |
| 10 | Several workers finish steps at the same time | PASS | `test_one_large_run_that_is_always_in_use` |
| 11 | The run ends while the recovery waits | PASS: it stays as it is | `test_a_cancellation_while_the_recovery_waits`, `test_a_result_while_the_recovery_waits` |
| 12 | A step that must not be repeated loses its worker | PASS: `outcome_unknown`, and it isn't executed again | `test_a_run_that_is_always_in_use`, `test_many_attempts_with_effects` |
| 13 | Several runs have losses | PASS: each has its turn | `test_new_losses_do_not_keep_a_run_from_its_next_turn` |
| 14 | A run that is always in use beside small ones | PASS | `test_small_runs_beside_a_large_one` |
| 15 | The wait reaches its limit | PASS: rolled back, reported, repeated | `test_the_wait_has_a_limit`, `test_a_queue_that_is_longer_than_the_first_wait` |

Besides that:

- **No deadlock and no forgotten connection.** After each of the 33 tests, every connection to the database has to be gone, and PostgreSQL must not
  have counted a deadlock. The check itself was tried with a real deadlock and with a connection that stays, and notices both.
- **One accepted result for each step.** Whenever a test waits for the end of a run, everything that was saved about it is compared: events without
  gaps, one end for each attempt, no step that starts again after its success. With 1 to 8 workers, the attempts of all 4,000 steps are counted too.

### Broken on purpose

Each protection was removed in a separate copy, and `test_engine_contention.py` ran there. **All 11 are noticed.**

| What was changed | Tests that fail |
| --- | --- |
| The limit of the wait removed | 6 |
| The lease isn't looked at again with the lock | 2 |
| The number of the attempt isn't compared | 1 |
| A cancellation is ignored in the core | 2 |
| The recovery takes attempts that have already ended | 1 |
| `SKIP LOCKED` again, so the old defect | 18 |
| No rounds: new losses come first | 1 |
| Always the same limit | 1 |
| One attempt for each turn | 2 |
| Recovery in the same loop as the start of runs | 1 |
| A lock counts as a problem of the run | 1 |

### Everything else

All on a fresh checkout of `3b9a846` on 2026-12-25. Later commits change only documents.

| Check | Result |
| --- | --- |
| Ruff, formatting, mypy in strict mode | PASS |
| Tests without services: core, shared parts, engine, API | PASS, 464. The core is covered to 98 %, including branches. |
| Integration: API, storage, migrations, real connections, stopping | PASS, 138 |
| Integration: delivery through Redis, and the registry | PASS, 61 |
| Integration: execution, crashes, cancellation, limits | PASS, 67 |
| Integration: leadership and several workers | PASS, 47 |
| Integration: containers | PASS, 12 |
| Integration: the 33 new tests | PASS, 33 |
| Frontend: lint, formatting, types, tests | PASS, 39 |
| `docker compose up --build --wait --scale worker=4`, then the browser tests | PASS, 17 |
| 95 tests of contention, recovery and leadership, repeated two to four times. Five groups ran at once, with a load of up to 12 on 4 cores. | PASS, 275 of 275 |

These are 878 tests. All 845 from before still exist.

Three older tests were adapted, none was weakened: the orchestrator may have three connections for its loops instead of two, its health check needs
one part more, and one test calls the recovery directly instead of the loop that contained it. What they check about the results is unchanged.

## Limits that remain

- **No guarantee of a time.** PostgreSQL usually serves the queue in order, but not strictly: whoever finds a changed row has to wait for the new
  version of it. All numbers belong to the measured loads.
- **While somebody keeps a run locked and stands still**, each turn of that run may take up to 2.5 seconds, and losses of other runs wait for it.
  PostgreSQL ends such a transaction of a FlowForge process after 10 seconds. For a person with another program, such as `psql`, there is no such
  limit.
- **One recovery at a time.** Many different runs with losses are handled one after another.
- **During the end of 100 attempts** nobody else can use the run: 0.25 seconds, and 0.29 at most in five measurements with 4,000 steps.
- **After a new orchestrator became active**, it still checks each unfinished run once, and waits for each up to 10 seconds. New runs start only as
  quickly as that. Recovery no longer waits for it. That isn't new, and wasn't changed.
- The orchestrator needs one connection more: 4 instead of 3.

## For milestone 2C

Due retries, woken steps and deadlines have the same problem: something is due, and its run is in use. The rules are written down in [transaction
boundaries](../architecture/transaction-boundaries.md#when-a-run-is-always-in-use). **Nothing of 2C was built, and no code was made general for it.**
When a second user exists, 2C.2 decides whether they share code.

| 2C needs | What this shows |
| --- | --- |
| Wake due retries | `SKIP LOCKED` for many free runs together is fine, with queueing for the oldest one as the way out |
| Storms of retries | Many steps of one run need one turn |
| Deadlines | The same queue, the same limit, and the same look again after the wait |
| Change of the orchestrator | Nothing is only in memory |
| Fairness | Rounds with a fixed end |
