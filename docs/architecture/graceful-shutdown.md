# Graceful shutdown

`SIGTERM` and `SIGINT` ask a process to stop. It finishes what it can within a fixed time, and leaves the rest in a state that others can
continue. The code is `services/engine/flowforge_engine/main.py`.

## A worker

```mermaid
sequenceDiagram
  participant C as Compose
  participant W as Worker
  participant P as PostgreSQL
  participant R as Redis
  C->>W: SIGTERM
  W->>P: Registry: draining
  Note over W: Reads and claims nothing more
  W->>R: Gives back messages that it hasn't claimed
  loop At most 10 s, ENGINE_SHUTDOWN_SECONDS
    W->>P: Renews its leases
    W->>P: Saves the results of steps that end
  end
  Note over W,P: What still runs is left to its lease
  W->>P: Registry: offline, "stopped"
  W->>R: Closes the connections
  W->>P: Closes the connections
  W-->>C: Exit code 0
```

| Asked for | How |
| --- | --- |
| Accept no new work | The loop ends. A blocking read is interrupted, a claim in progress gets at most 2 seconds. |
| Give back what wasn't claimed | `XNACK`, so that others get it at once instead of after 10 seconds |
| Keep the leases during the wait | The renewal goes on until the end |
| Finish active steps, within a limit | `ENGINE_SHUTDOWN_SECONDS` |
| Keep committed results | They are in PostgreSQL. Nothing is held back until the end. |
| Leave unfinished attempts recoverable | The attempt stays open with its lease. The orchestrator ends it when the lease is over, and another worker repeats it. It isn't ended earlier: the handler may still be at work until the process is gone. |
| Release connections and memory | The end of the process does it in any case |
| End in time | Every part below has a limit of its own |

## An orchestrator

It stops its loops, which may finish the transaction or the command that they are in. **Then** it releases the leadership, so that nothing
overlaps, and closes its connections. It has no steps, so there is nothing to wait for.

## How long it takes at most

With `DEPENDENCY_TIMEOUT_SECONDS` = 2, even if PostgreSQL and Redis accept connections and never answer:

| Worker | Seconds | | Orchestrator | Seconds |
| --- | --- | --- | --- | --- |
| Steps in progress. The end of the last claim and giving messages back happen at the same time, and take 4 at most. | 10 | | A question about the leadership that has just been sent | 3.3 |
| Goodbye to the registry | 2 | | The end of the loops | 2 |
| Closing the connections | 2 | | Releasing the leadership | 3.3 |
| Waiting for commands that were cancelled | 2 | | Closing, and waiting for what was cancelled | 4 |
| **Together** | **16** | | **Together** | **12.6** |

Compose waits for 20 seconds (`stop_grace_period`) before it sends `SIGKILL`. **If you raise `ENGINE_SHUTDOWN_SECONDS`, raise that too**, to at least 8
seconds more. With [metrics](metrics.md), closing their port takes up to 1 second longer: 17 and 13.6. Without an outage an idle worker ends within half a second, or within one with metrics.

One thing isn't covered: resolving a host name happens in a thread of Python that can't be interrupted. If the name server hangs at exactly that moment,
the process may wait for it. Then `SIGKILL` is the limit, and it does no harm.

## Stopped or killed?

| | Graceful | Forced: `SIGKILL`, a crash, no memory |
| --- | --- | --- |
| Log of the process | `Stopping, without taking new steps`, then `Engine stopped` with `shutdown` | Ends in the middle |
| Registry | `offline`, `stopped` | `offline`, `silent`, after 15 seconds |
| Log of the orchestrator | Nothing | `Worker silent`, and `Attempt lost` for each step |
| Numbers | `counts` of the last report | `worker_silent` and `attempt_lost` are counted |
| Unclaimed messages | Given back at once | Taken over after 10 seconds |
| Steps in progress | Finished if possible | Repeated after their leases end |

`shutdown` in the last entry of the log says how it ended:

| Value | Meaning | Exit code |
| --- | --- | --- |
| `graceful` | Everything was finished | 0 |
| `steps_left` | Some steps took too long. Before it stands `Stopped during steps` with their number. | 0 |
| `stuck` | Every place was held by a handler that never ends. The process stopped by itself, so that Compose starts a new one. | 1 |
| `failed` | An error that nobody expected | 1 |

## Handlers that never end

They run in threads that don't keep the process alive. At the end of the time the process exits, and they end with it.

## Proof

In `tests/integration/test_worker_shutdown.py`, with real processes and signals:

| Claim | Test |
| --- | --- |
| Idle | `test_an_idle_worker_stops_at_once` |
| During execution: finishes, and takes nothing new | `test_it_finishes_its_steps_and_takes_no_new_ones` |
| Steps that take too long | `test_steps_that_take_too_long_are_left_to_their_leases` |
| `SIGTERM` and `SIGKILL` can be told apart | `test_a_killed_worker_looks_different_from_a_stopped_one` |
| In time without PostgreSQL, without Redis or without both, closed or frozen, with handlers that end or hang: 12 combinations | `test_it_ends_in_time_during_an_outage` |
| In time if the goodbye of an idle worker hangs | `test_an_idle_worker_ends_in_time_when_postgresql_hangs` |
| In time if results can't be saved any more | `test_results_that_cannot_be_saved_do_not_delay_the_end` |
| The orchestrator during an outage | `test_an_orchestrator_stops_in_time_during_an_outage` |
| Replacing all workers one after another loses no attempt | `test_stopping_workers_one_after_another` |
| Containers end before Compose kills them, without PostgreSQL | `test_they_stop_in_time_without_postgresql` in `test_distributed_container.py` |
