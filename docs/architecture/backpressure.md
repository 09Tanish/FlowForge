# Backpressure and fairness

Ready steps wait in PostgreSQL, which has room and knows all of them. Only a few wait in Redis.

| Limit | Where | Default |
| --- | --- | --- |
| Runs in progress | Orchestrator, `ENGINE_MAX_ACTIVE_RUNS`. New runs stay `pending` until one has ended, and due retries of [parked](retry-scheduling.md#places) ones `waiting`. | 1,000 |
| Steps at the same time | Each worker, `ENGINE_CONCURRENCY` | 4 |
| Messages in the memory of a worker | Never more than its free places | 4 |
| Steps that wait in Redis | Dispatcher, `ENGINE_DISPATCH_BACKLOG` | 20 |
| Messages for each batch | Dispatcher, `ENGINE_DISPATCH_BATCH` | 20 |
| Age of a message | Two intervals of the reconciliation | 60 s |
| Pause after errors | Every loop | 1 to 5 s |

## Counting what waits

The dispatcher counts steps that are `ready` and were sent within the last interval, **in PostgreSQL**. It doesn't use the length of the
stream. That length also contains duplicates, messages about cancelled runs and whatever else someone wrote into it. If it were the
measure, enough such messages would stop the delivery for good. A step that isn't claimed for a whole interval no longer counts. So
even if a worker disappears with messages, or none of them is ever answered, places become free again.

## The stream can't grow without limit

A step is sent at most once for each interval, and only 20 steps count as waiting at any time. Messages older than two intervals
are removed, whether they were delivered or not: a step that is still ready was sent again after one interval. So without
any worker, the stream holds about as many messages as fit into two to four backlogs. A test measures that.

## Fairness

A stream is first in, first out. Whatever is in it can't be overtaken, so **few messages may wait**. New work of a small run
waits behind at most 20 others, not behind 10,000. The [rank](dispatch-reconciliation.md#which-steps-first) decides who gets
the next free place, and counts what a run already has in the stream.

The price of a small backlog is that workers could run dry. So the dispatcher refills early: an acknowledgement also tells the worker how many messages are
left, and whoever leaves exactly half of the backlog sends a [signal](distributed-workers.md#the-way-of-one-step). If the dispatcher then finds as much
as there is room for, it looks again at once.

**The default of 20 is also right for more places.** With 8 workers, which have 32 places, backlogs of 20, 64 and 200 were equally fast within the
noise. But with 200, messages waited more than ten times as long. See the [benchmark](../benchmarks/phase-2b.md#the-backlog). Raise it if steps are so
short, and Redis so far away, that workers wait for messages although steps are ready.

## Several workers

A worker asks for as many messages as it has free places, so a fast one gets more than a slow one. Whatever is limited is limited for each process, and
nothing depends on how many there are: see [limits of everything](distributed-workers.md#limits-of-everything). A handler that exceeded its time keeps
its place until it really ends, in the [registry](worker-registry.md) as `busy`, too.

## Choosing the interval

`ENGINE_RECONCILE_SECONDS` should be longer than a step normally waits in Redis: the backlog, divided by the places, times the duration of
a step. With the defaults and steps of 6 seconds that is 30 seconds. If steps take longer, some are sent again before their turn. That
costs a refused claim for each copy, and changes nothing else. The [benchmark](../benchmarks/phase-2a.md) shows it.

## Not built

Priorities between workflows, and limits for each workflow.

## Proof

| Claim | Test in `test_delivery_backpressure.py` |
| --- | --- |
| The backlog is limited, and small runs get the next places | `test_the_backlog_is_limited_and_shared_fairly`, `test_equal_runs_get_equal_shares` |
| 20 small runs end long before one with 600 steps | `test_a_large_run_beside_many_small_ones` |
| No more is received than there are places, also with slow steps | `test_a_worker_takes_no_more_than_it_has_places` |
| Without a worker the stream stays small | `test_without_any_worker_the_stream_stays_small` |
| 2,000 invalid and outdated messages don't block the way | `test_invalid_and_outdated_messages_do_not_block_the_way` |
| Runs that can't continue don't fill the backlog | `test_runs_that_cannot_continue_do_not_fill_the_backlog` |
| No busy loop during an outage | `test_an_outage_causes_no_busy_loop` |

With several workers, in `test_distributed_workers.py`: `test_a_large_run_does_not_delay_small_ones`, `test_no_more_runs_than_allowed_are_active` and
`test_few_connections_are_enough`.
