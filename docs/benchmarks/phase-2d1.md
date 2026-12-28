# Phase 2D.1: what the metrics cost

Three series of the engine, each of all six loads, and two of the API. **The goal: at most 5 % less throughput, and the whole 95 % interval has to say so.** The first two didn't prove it for every load. After each of them the metrics became cheaper, and everything was measured again. No metric was removed for it.

## The rules, written before each series

| | Second series | Third series |
| --- | --- | --- |
| Compared | The release before this milestone (`8966341`), and `9c4bbe7` with `METRICS_PORT` and a reader every 15 seconds. That is the whole price: new code and measuring. | The same, with the code of `a01c845` |
| Rounds | 40 for each load | 40, but **80 for "one fan-out of 1000" with 4 workers and "40 fan-outs of 25" with 1 worker.** Both were not provable in the second series, and differ so much from round to round that 40 are too few. |
| Number of rounds | Fixed before the start. Nobody stops earlier because the result is good, or goes on because it is bad. | The same |
| Result of a load | The median of the differences within a round, with a 95 % interval by resampling | The same |
| Passed | The upper end of the interval is at most 5 % | The same |
| Left out | Nothing. Every complete round counts. | The same. Rounds of the second series don't count, because their code was another one. |

## The second series: four of six loads

| Load | Workers | Loss | Interval | At most 5 % |
| --- | --- | --- | --- | --- |
| one fan-out of 1000 | 1 | 2.0 % | 0.9 to 3.4 % | PASS |
| one fan-out of 1000 | 4 | 2.7 % | -0.2 to 5.2 % | **NOT PROVABLE** |
| 40 fan-outs of 25 | 1 | 2.9 % | 2.0 to 5.1 % | **NOT PROVABLE** |
| 40 fan-outs of 25 | 4 | 2.4 % | 1.8 to 4.6 % | PASS |
| 100 chains of 10 | 4 | 2.2 % | 1.2 to 3.4 % | PASS |
| 40 chains of 10, 100 ms each | 4 | 1.5 % | 1.1 to 2.2 % | PASS |

40 rounds each, 480 measurements. Every run succeeded, and the metrics counted exactly the steps that PostgreSQL has.

## The API, and the rules of its second series

The first series of the API had 12 rounds. Five of six kinds of requests were below 5 % with the whole interval. **`GET /operations` with 10 at once was not provable: 4.0 %, 0.1 to 5.2 %.** With 10 runs started at once, the slowest 1 % of the requests took 124 ms and not 84 ms.

A probe explains both. Each process of the API does a full garbage collection, of about 60 ms, twice in the whole measurement, **with metrics, without them and in the release before.** Each part took only 2 to 6 seconds, so a collection was in it or wasn't. In the samples of the profile, the metrics have about 1.5 % of the processor time.

So nothing was changed in the metrics. The second series, whose rules were written before it, measures longer:

- the release before this milestone and the code of `a01c845` with a reader every 15 seconds, no third variant
- four times as many requests in each part, and 24 rounds. The number is fixed.
- `GET /operations` comes before the runs are started. It then has less to do, and the share of the metrics can only be larger.
- passed, if the upper end of the interval is at most 5 %, for each of the six. The first series doesn't count.
