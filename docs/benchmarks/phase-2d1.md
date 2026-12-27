# Phase 2D.1: what the metrics cost

## The rules, written before the second series

The first series (12 rounds of the code of `ca4babe`) didn't prove the goal. A profile then showed that entering single durations cost most, and `9c4bbe7` made that cheaper. So everything is measured again:

| | |
| --- | --- |
| Compared | The release before this milestone (`8966341`), and `9c4bbe7` with `METRICS_PORT` and a reader every 15 seconds. That is the whole price: new code and measuring. |
| Rounds | **40 for each load.** The number is fixed now, and nobody stops earlier because the result is good, or goes on because it is bad. |
| Result of a load | The median of the differences within a round, with a 95 % interval by resampling |
| Passed | The upper end of the interval is at most 5 % |
| Left out | Nothing. Every complete round counts. |
