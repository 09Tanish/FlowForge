# Phase 2D.1: metrics and their tests

Date: 2026-12-27. Which test proves each of the 72 metrics of the [catalogue](../architecture/metrics-catalogue.md).

> **Result: PASS for all 72**, on 2026-12-27, with the merged branch on one Linux computer, with real PostgreSQL, Redis and processes. The integration tests of the metrics by the developers: 32
> passed. `test_metrics_catalogue.py`: 5 passed, three times in a row. Unit tests of the shared package: 259 passed. PASS means that every test in the row was run and passed. It doesn't mean
> that a value is exact where the table says *plausible* and names no other test.

> **Again on 2026-12-28**, with the finished code from a fresh checkout: all of them PASS, in the complete run of 674 integration and 1,116 unit tests.

> **Limit on independence.** The tests of this page were written from the catalogue, before the code that they test was finished. Only the middleware of the API
> was read before, to count its series. But the same AI wrote both, and no other person has reviewed them.

## Tests for all metrics together

| Test | What it proves |
| --- | --- |
| `packages/shared/tests/test_metric_catalogue.py` | Document and code agree for each metric: name, type, labels with all their values, roles, collection, unit, buckets. No label is on the forbidden list. The number of series of each metric, the sums and the limit of node types in the document are right. A process in which everything has happened that can happen has fewer than 5,000 series. |
| `test_every_metric_has_a_check` | Every metric of the catalogue is in one of the two lists of checks below |
| `test_every_number_is_right` | The numbers themselves, with real processes: see below |
| `test_a_message_that_waits_for_the_worker_is_seen` | The number of messages that a worker has received and not claimed |
| `test_the_api_measures_an_outage` | The API too says that PostgreSQL is away, and counts one outage when it is back |
| `test_without_a_port_nothing_is_there` | Without `METRICS_PORT` no process opens a port, and the library isn't even loaded |

## What `test_every_number_is_right` does

One API, two orchestrators and three workers, each with a port. They execute every built-in node type, and runs that succeed, skip a branch, fail, retry, use up their retries, miss
their deadline, run into the time limit, are cancelled during a step and while waiting, and are continued. A worker is killed during two steps, and the active orchestrator is killed as well. One
worker loses PostgreSQL for a while. Redis loses its group, and then everything. Six kinds of outdated messages arrive.

- **Equal to PostgreSQL**: the metric, added up over all processes including the killed ones, is what SQL counts in `runs`, `steps`, `step_attempts` and `run_events`.
- **Plausible**: PostgreSQL doesn't know this number. The test checks that it was seen, from each role that has it, with the values of the labels that this story causes, and in a sensible range.

In every answer of every process, several times a second, it also checks that only metrics of this role are there, with exactly the labels and values of the catalogue. At the end it searches everything that
was ever answered for IDs, the password, and a word that is in all names, inputs, outputs, keys and errors.

## What no test proves exactly

- `flowforge_db_deadlocks_total` was compared with PostgreSQL, but nothing here causes a deadlock.
- `flowforge_db_rollbacks_total` is only known to be above 0 and never compared.
- `process_*`, `flowforge_process_threads`, `flowforge_event_loop_delay_seconds` and `flowforge_gc_pause_seconds` have only been checked for being there and sensible.
- `stopped` and `stuck` of `flowforge_worker_ends_total` are counted, but Prometheus almost never sees them: the port closes a moment later.

## The metrics

Letters in the column of the other tests: **L** `test_metrics_lifecycle.py`, **O** `test_metrics_orchestrator.py`, **W** `test_metrics_worker.py`, **D** `test_metrics_database.py`,
**R** `test_metrics_delivery.py`, **A** `test_metrics_api.py`, **C** `test_metrics_catalogue.py`, all in `tests/integration`; **m** `packages/shared/tests/test_metrics.py`,
**s** `services/engine/tests/test_snapshot.py`, **n** `services/engine/tests/test_monitoring.py`, **a** `apps/api/tests/test_api_metrics.py`. `test_metrics_infrastructure.py` tests Compose and Prometheus, no
single metric.

### Runs

| Metric | Type | From | Value proven by `test_every_number_is_right` | Other tests | Status |
| --- | --- | --- | --- | --- | --- |
| `flowforge_runs_created_total` | Counter | A | **Equal to PostgreSQL**, each combination of labels | L `test_every_number_is_what_was_saved`, L `test_what_is_not_committed_is_not_counted` | PASS |
| `flowforge_runs_started_total` | Counter | O | **Equal to PostgreSQL**, each combination of labels | L `test_every_number_is_what_was_saved` | PASS |
| `flowforge_runs_finished_total` | Counter | A, O, W | **Equal to PostgreSQL**, each combination of labels | L `test_every_number_is_what_was_saved`, L `test_what_is_not_committed_is_not_counted`, L `test_a_run_can_be_cancelled_whatever_happens_to_its_numbers` | PASS |
| `flowforge_runs` | Gauge | O | Plausible, and **equal to PostgreSQL** after the takeover | O `test_the_state_is_that_of_postgresql`, O `test_only_the_active_one_says_how_much_there_is`, s `test_the_state_is_hidden_as_soon_as_the_time_is_over` | PASS |
| `flowforge_runs_limit` | Gauge | O | Plausible | O `test_the_state_is_that_of_postgresql` | PASS |
| `flowforge_oldest_pending_run_seconds` | Gauge | O | Plausible, and **equal to PostgreSQL** after the takeover. Only 0: see the next column | O `test_the_state_is_that_of_postgresql` | PASS |
| `flowforge_run_queue_seconds` | Histogram | O | **Equal to PostgreSQL**, each combination of labels, and the seconds | L `test_every_number_is_what_was_saved` | PASS |
| `flowforge_run_duration_seconds` | Histogram | A, O, W | **Equal to PostgreSQL**, each combination of labels, and the seconds | L `test_every_number_is_what_was_saved` | PASS |
| `flowforge_workflow_versions_published_total` | Counter | A | **Equal to PostgreSQL** | A `test_a_version_is_counted_once_and_only_if_it_exists`, A `test_a_version_that_was_rolled_back_is_not_counted` | PASS |

### Steps

| Metric | Type | From | Value proven by `test_every_number_is_right` | Other tests | Status |
| --- | --- | --- | --- | --- | --- |
| `flowforge_steps` | Gauge | O | Plausible, and **equal to PostgreSQL** after the takeover | O `test_the_state_is_that_of_postgresql` | PASS |
| `flowforge_oldest_ready_step_seconds` | Gauge | O | Plausible. Only its range: see the next column | O `test_the_state_is_that_of_postgresql` | PASS |
| `flowforge_steps_finished_total` | Counter | A, O, W | **Equal to PostgreSQL**, each combination of labels | L `test_every_number_is_what_was_saved`, L `test_a_run_can_be_cancelled_whatever_happens_to_its_numbers` | PASS |
| `flowforge_steps_failed_total` | Counter | O, W | **Equal to PostgreSQL**, each combination of labels | L `test_every_number_is_what_was_saved` | PASS |
| `flowforge_step_attempts_total` | Counter | A, O, W | **Equal to PostgreSQL**, each combination of labels | L `test_every_number_is_what_was_saved`, L `test_what_is_not_committed_is_not_counted`, L `test_a_run_can_be_cancelled_whatever_happens_to_its_numbers` | PASS |
| `flowforge_node_execution_seconds` | Histogram | W | Plausible | W `test_the_time_of_a_step_is_told_by_phase`, W `test_a_handler_that_goes_on_is_measured_once`, W `test_every_extension_of_a_lease_has_a_result` | PASS |
| `flowforge_step_phase_seconds` | Histogram | O, W | Plausible | W `test_the_time_of_a_step_is_told_by_phase`, R `test_every_message_is_counted_once`, R `test_what_happens_to_messages_that_come_again`, R `test_a_lost_stream` | PASS |

### Delivery through Redis

| Metric | Type | From | Value proven by `test_every_number_is_right` | Other tests | Status |
| --- | --- | --- | --- | --- | --- |
| `flowforge_messages_sent_total` | Counter | O | Plausible | R `test_every_message_is_counted_once`, R `test_a_lost_stream` | PASS |
| `flowforge_messages_failed_total` | Counter | O, W | Plausible | R `test_what_happens_to_messages_that_come_again`, R `test_a_lost_stream`, R `test_redis_refuses_is_away_and_comes_back`, n `test_an_error_is_logged_by_its_type_and_measured_by_its_cause` | PASS |
| `flowforge_messages_reclaimed_total` | Counter | W | Plausible | R `test_what_happens_to_messages_that_come_again` | PASS |
| `flowforge_messages_expired_total` | Counter | O | Plausible | R `test_a_lost_stream` | PASS |
| `flowforge_claims_total` | Counter | W | Plausible | R `test_every_message_is_counted_once`, R `test_what_happens_to_messages_that_come_again`, n `test_every_report_gets_a_series_of_its_own` | PASS |
| `flowforge_stream_messages` | Gauge | O | Plausible | O `test_the_state_is_that_of_postgresql` | PASS |
| `flowforge_redis_command_seconds` | Histogram | O, W | Plausible | R `test_every_message_is_counted_once`, R `test_redis_refuses_is_away_and_comes_back` | PASS |
| `flowforge_reconciliations_total` | Counter | O | Plausible | R `test_every_message_is_counted_once`, R `test_a_lost_stream` | PASS |
| `flowforge_dependency_up` | Gauge | A, O, W | Plausible | D `test_an_outage`, R `test_redis_refuses_is_away_and_comes_back`, m `test_an_outage_has_a_length`, C `test_the_api_measures_an_outage` | PASS |
| `flowforge_dependency_outage_seconds` | Histogram | A, O, W | Plausible | D `test_an_outage`, R `test_redis_refuses_is_away_and_comes_back`, m `test_an_outage_has_a_length`, C `test_the_api_measures_an_outage` | PASS |

### Workers

| Metric | Type | From | Value proven by `test_every_number_is_right` | Other tests | Status |
| --- | --- | --- | --- | --- | --- |
| `flowforge_workers` | Gauge | O | Plausible, and **equal to PostgreSQL** after the takeover | O `test_the_state_is_that_of_postgresql` | PASS |
| `flowforge_worker_heartbeat_age_seconds` | Gauge | O | Plausible | O `test_the_state_is_that_of_postgresql` | PASS |
| `flowforge_worker_places` | Gauge | W | Plausible | W `test_a_handler_that_goes_on_is_measured_once` | PASS |
| `flowforge_worker_places_used` | Gauge | W | Plausible | W `test_a_handler_that_goes_on_is_measured_once` | PASS |
| `flowforge_worker_messages_received` | Gauge | W | Plausible. Only its range: see the next column | C `test_a_message_that_waits_for_the_worker_is_seen`, m `test_a_source_that_fails_hides_only_itself` | PASS |
| `flowforge_handlers_abandoned_total` | Counter | W | Plausible | W `test_a_handler_that_goes_on_is_measured_once` | PASS |
| `flowforge_worker_ends_total` | Counter | O, W | Plausible. `silent` only: see the next column | W `test_a_handler_that_goes_on_is_measured_once`, W `test_a_worker_says_whether_it_was_stuck`, O `test_a_lost_worker` | PASS |
| `flowforge_lease_renewals_total` | Counter | W | Plausible. `renewed` and `gone`: see the next column | W `test_every_extension_of_a_lease_has_a_result` | PASS |
| `flowforge_leases` | Gauge | O | Plausible, and **equal to PostgreSQL** after the takeover. Only 0: see the next column | O `test_the_state_is_that_of_postgresql` | PASS |
| `flowforge_attempts_lost_total` | Counter | O | **Equal to PostgreSQL**, each combination of labels | O `test_a_lost_worker` | PASS |
| `flowforge_loss_detection_seconds` | Histogram | O | **Equal to PostgreSQL**, each combination of labels, and the seconds | O `test_a_lost_worker` | PASS |

### PostgreSQL

| Metric | Type | From | Value proven by `test_every_number_is_right` | Other tests | Status |
| --- | --- | --- | --- | --- | --- |
| `flowforge_db_pool_connections` | Gauge | A, O, W | Plausible | D `test_the_pool` | PASS |
| `flowforge_db_checkout_seconds` | Histogram | A, O, W | Plausible | D `test_the_pool`, m `test_the_numbers_can_be_read` | PASS |
| `flowforge_db_transaction_seconds` | Histogram | A, O, W | Plausible | D `test_the_commit_decides`, D `test_the_lock_on_a_run`, m `test_whoever_locks_a_run_waits_and_holds` | PASS |
| `flowforge_db_statement_seconds` | Histogram | A, O, W | Plausible | D `test_the_commit_decides`, D `test_the_lock_on_a_run`, m `test_whoever_locks_a_run_waits_and_holds` | PASS |
| `flowforge_db_run_lock_wait_seconds` | Histogram | A, O, W | Plausible | D `test_the_lock_on_a_run`, m `test_whoever_locks_a_run_waits_and_holds` | PASS |
| `flowforge_db_run_lock_held_seconds` | Histogram | A, O, W | Plausible | D `test_the_lock_on_a_run`, m `test_whoever_locks_a_run_waits_and_holds` | PASS |
| `flowforge_state_loads_total` | Counter | O, W | Plausible | D `test_the_lock_on_a_run` | PASS |
| `flowforge_db_server_connections` | Gauge | O | Plausible | O `test_the_state_is_that_of_postgresql` | PASS |
| `flowforge_db_server_waiting` | Gauge | O | Plausible. Only its range: see the next column | O `test_the_state_is_that_of_postgresql` | PASS |
| `flowforge_db_oldest_transaction_seconds` | Gauge | O | Plausible. Only its range: see the next column | O `test_the_state_is_that_of_postgresql` | PASS |
| `flowforge_db_deadlocks_total` | Counter | O | Plausible. Only 0: nothing here may cause a deadlock | O `test_the_state_is_that_of_postgresql` | PASS |
| `flowforge_db_rollbacks_total` | Counter | O | Plausible | – | PASS |
| `flowforge_db_size_bytes` | Gauge | O | Plausible | O `test_the_state_is_that_of_postgresql` | PASS |

### Retries and recovery

| Metric | Type | From | Value proven by `test_every_number_is_right` | Other tests | Status |
| --- | --- | --- | --- | --- | --- |
| `flowforge_step_retries_total` | Counter | W | **Equal to PostgreSQL**, each combination of labels | L `test_every_number_is_what_was_saved` | PASS |
| `flowforge_step_retries_due_total` | Counter | O | **Equal to PostgreSQL**, each combination of labels | L `test_every_number_is_what_was_saved`, L `test_a_retry_is_late_by_the_time_until_it_is_ready` | PASS |
| `flowforge_retried_steps_total` | Counter | O, W | **Equal to PostgreSQL**, each combination of labels | L `test_every_number_is_what_was_saved` | PASS |
| `flowforge_retry_lag_seconds` | Histogram | O | **Equal to PostgreSQL**, each combination of labels | L `test_every_number_is_what_was_saved`, L `test_a_retry_is_late_by_the_time_until_it_is_ready` | PASS |
| `flowforge_steps_overdue` | Gauge | O | Plausible, and **equal to PostgreSQL** after the takeover. Only 0: see the next column | O `test_the_state_is_that_of_postgresql` | PASS |
| `flowforge_oldest_overdue_step_seconds` | Gauge | O | Plausible. Only its range: see the next column | O `test_the_state_is_that_of_postgresql` | PASS |
| `flowforge_recovery_runs_finished_total` | Counter | A, O, W | **Equal to PostgreSQL**, each combination of labels | L `test_every_number_is_what_was_saved` | PASS |
| `flowforge_failures_open` | Gauge | O | Plausible, and **equal to PostgreSQL** after the takeover | O `test_the_state_is_that_of_postgresql` | PASS |

### Process and system

| Metric | Type | From | Value proven by `test_every_number_is_right` | Other tests | Status |
| --- | --- | --- | --- | --- | --- |
| `process_cpu_seconds_total` | Counter | A, O, W | Plausible | m `test_the_numbers_can_be_read` | PASS |
| `process_resident_memory_bytes` | Gauge | A, O, W | Plausible | m `test_the_numbers_can_be_read` | PASS |
| `process_open_fds` | Gauge | A, O, W | Plausible | m `test_the_numbers_can_be_read` | PASS |
| `process_start_time_seconds` | Gauge | A, O, W | Plausible | m `test_the_numbers_can_be_read` | PASS |
| `flowforge_process_threads` | Gauge | A, O, W | Plausible | m `test_the_numbers_can_be_read` | PASS |
| `flowforge_event_loop_delay_seconds` | Histogram | A, O, W | Plausible | m `test_a_collection_is_measured_later` | PASS |
| `flowforge_gc_pause_seconds` | Histogram | A, O, W | Plausible | m `test_a_collection_is_measured_later` | PASS |
| `flowforge_loop_pass_seconds` | Histogram | O, W | Plausible | s `test_a_pass_is_measured_without_its_waiting`, O `test_a_lost_worker`, O `test_a_snapshot_that_fails_stops_nothing` | PASS |
| `flowforge_loop_last_success_seconds` | Gauge | O, W | Plausible | s `test_a_pass_is_measured_without_its_waiting`, O `test_a_lost_worker` | PASS |
| `flowforge_snapshot_age_seconds` | Gauge | O | Plausible | O `test_a_snapshot_that_fails_stops_nothing`, m `test_a_snapshot_belongs_to_the_active_orchestrator`, s `test_the_state_is_hidden_as_soon_as_the_time_is_over` | PASS |
| `flowforge_leader` | Gauge | O | Plausible | O `test_only_the_active_one_says_how_much_there_is`, m `test_a_snapshot_belongs_to_the_active_orchestrator`, s `test_the_state_is_hidden_as_soon_as_the_time_is_over` | PASS |
| `flowforge_build_info` | Gauge | A, O, W | Plausible | m `test_the_numbers_can_be_read` | PASS |

### API

| Metric | Type | From | Value proven by `test_every_number_is_right` | Other tests | Status |
| --- | --- | --- | --- | --- | --- |
| `flowforge_http_request_seconds` | Histogram | A | Plausible | a `test_requests_are_counted_by_pattern_method_and_status`, a `test_what_a_caller_invents_never_becomes_a_label`, a `test_an_error_of_the_api_is_5xx_and_a_client_that_left_is_not`, A `test_a_version_is_counted_once_and_only_if_it_exists` | PASS |
| `flowforge_http_requests_in_progress` | Gauge | A | Plausible. Only its range: see the next column | a `test_requests_in_progress_always_end` | PASS |
