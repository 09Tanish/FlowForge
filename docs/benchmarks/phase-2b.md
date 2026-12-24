# How FlowForge scales with several workers, milestone 2B

Measured on 2026-12-24 on **one machine with 4 virtual cores** (Intel Xeon, 2.3 GHz) and 16 GB. PostgreSQL 17.12 and Redis 8.12.2 run in Docker with the
settings of the tests, and **share the four cores with all workers**. So from about four workers on, this measures the machine as much as
FlowForge. Nothing else ran meanwhile.

| Release | Code | What a "worker" is |
| --- | --- | --- |
| **Phase 1** | `4a44c42` | A complete engine process. PostgreSQL hands out the steps. |
| **2A** | `3a4fe9e` | A complete engine process with its own dispatcher. Redis delivers. |
| **2B** | `c78cc0c` | A worker. One orchestrator with the dispatcher runs beside them. |

Every figure in the comparisons is the **median of three measurements**, with the lowest and the highest behind it.

**This virtual machine wasn't equally fast all the time.** The releases took turns in three rounds, each time in another order. In the later rounds, the same code of Phase 1 was typically 30 % faster than in
its first one, 2B 15 to 22 % and 2A 2 to 9 %. The measurement that was farthest from its median was typically 13 % away from it, in one of ten cases more than 29 %, and in the worst
53 %. **So read differences below 20 % as noise.** For the most important loads, the releases were also measured [directly one after another](#directly-one-after-another).

**All processes start first and wait, then all runs begin at the same moment.** An earlier series started them while the runs were already waiting, so starting Python was part of the result. It was
thrown away, and everything was measured again.

The code of 2B changed once more afterwards, in one line that only matters for events of a newer release. The profile, the backlog, the recovery and the idle numbers below are from
earlier commits of the same day. Since then, the only change that every step notices is the [limit for transactions](../architecture/transaction-boundaries.md#when-a-transaction-doesnt-end).
Four measurements each of four loads, with and without it, differed by −6 to +3 %, which is noise.

The [raw results](phase-2b.jsonl) contain every single measurement, and can be turned into one table:

```bash
uv run python tests/benchmarks/scaling.py --table docs/benchmarks/phase-2b.jsonl
```

To measure again:

```bash
uv run python tests/benchmarks/scaling.py > results.jsonl
```

```bash
uv run python tests/benchmarks/profiling.py 1000 1 2 4 8
```

```bash
uv run python tests/benchmarks/failures.py
```

Unless something else is written, the nodes do almost nothing, so this measures FlowForge alone. Each worker has 4 places.

## In short

| | |
| --- | --- |
| **One large run, several processes** | The regression is gone. With four of them **32 → 112 steps per second**, with eight 30 → 104. Phase 1 reached 59 and 57. |
| Many runs, or steps that take a while | More workers help. 40 chains with steps of 100 ms: 36, 68, 122 and 144 steps per second with 1, 2, 4 and 8 workers. |
| One chain | More workers can't help, and cost something: 71 steps per second with one worker, 50 with eight |
| One worker alone | Faster than one engine of 2A in every load: 1.1 to 1.6 times in the [direct comparison](#directly-one-after-another) |
| Statements for PostgreSQL | About half as many for each step |
| Superfluous work | Of 69,612 steps, **none was sent twice and no claim was refused**. In 2A, 27,624 claims were refused for the same steps. |
| What limits it | One run: the lock on it. One process: one processor. Everything together: this machine. |

**2B was the fastest release in every load with every number of workers, or as fast as Phase 1 within the noise.** The second is true for work that can't be shared, and
for chains of slow steps. There, Phase 1 has an advantage: whoever saves a result takes the next step itself, without a message.

## Why it was slow

One run with 1,000 parallel steps, profiled inside the processes. Medians in milliseconds.

| Release 2A | 1 engine | 2 | 4 |
| --- | --- | --- | --- |
| Steps per second | 92 | 66 | 44 |
| Claims for each step, of which one succeeds | 1.00 | 1.02 | **2.39** |
| The whole state is loaded, times per step | 0.00 | **1.06** | **1.73** |
| Lock held by a claim | 4.4 | 8.2 | 2.5, of which many were refused |
| Lock held by a result | 5.8 | 6.2 | 9.0 |
| Waiting for the lock before saving a result | 2.0 | 20.4 | 34.9 |
| Saving a result, everything | 10.2 | 27.6 | 44.7 |
| Statements for each step | 13.3 | 16.6 | 23.3 |

**All steps of a run need the lock on it twice**, to be claimed and to save the result. So whatever happens under the lock limits the whole
run. Two things made it longer:

1. **Everything was loaded again.** Each engine remembers the state of a run. When another engine had changed it, the memory was out of date, and all 1,000 steps
   were loaded **under the lock**. With two engines, that is after nearly every change.
2. **Every engine sent the steps.** Four dispatchers sent the same steps, and most claims came too late.

What was looked at besides, with four engines of release 2A:

| Suspect | Measured | Verdict |
| --- | --- | --- |
| Deciding in the core | 0.05 ms for each event | Not a reason |
| Turning messages and small outputs into text and back | 0.05 ms for each step, measured separately | Not a reason |
| Redis | 1.0 ms to send up to 20 messages, 0.5 ms to acknowledge one | Not a reason |
| Processor time of PostgreSQL | 30 % of a core | Not a reason. It waited too. |
| Processor time of the engines | 97 % of a core, for all four together | A reason only for a single engine: Python uses one core for each process, and one engine of 2A gets to about 100 steps per second with it |
| Reading the inputs | 4.2 ms, outside the lock | Costs time, but nobody waits for it |

## What was corrected

Each row contains the ones before it. The same run and the same profile. One measurement each, so read small differences as noise.

| | Steps per second with 1, 2, 4 processes | Lock held: claim / result, 4 processes | Claims per step, 4 | Loaded completely, 4 | Statements per step, 4 |
| --- | --- | --- | --- | --- | --- |
| Release 2A | 92, 66, 44 | 2.5 / 9.0 ms | 2.39 | 1.73 | 23.3 |
| + **catch up from the events** instead of loading | 103, 113, 87 | 4.2 / 5.0 ms | 1.04 | 0 | 13.6 |
| + **one statement for each event** | 118, 145, 48 | 3.2 / 4.0 ms | 1.92 | 0 | 11.6 |
| + **one active dispatcher**, workers as processes of their own | 94, 123, 104 | 4.2 / 4.5 ms | **1.00** | 0.01 | 8.6 |

The third row with 4 processes shows why the dispatchers had to go as well: as soon as everything else was quick, four of them got in each other's way,
and each step was claimed twice. In the last row, one orchestrator runs beside the workers and needs processor time of its own, which one
worker alone doesn't gain anything from.

One more correction came afterwards. Before each transaction, the pool of connections asked PostgreSQL whether the connection still works, which took three
round trips. Now it looks at the state of the connection, which it knows anyway. Two measurements each, statements counted by PostgreSQL:

| | Statements per step, before | After | Steps per second, before | After |
| --- | --- | --- | --- | --- |
| Chain of 200, 1 worker | 37.0 | 23.6 | 45 | 51 |
| 40 runs × 25 parallel steps, 4 workers | 26.6 | 17.7 | 165 | 182 |
| 1,000 parallel steps, 4 workers | 25.1 | 16.7 | 100 | 97 |

What was evaluated and not built is in [decision 0010](../decisions/0010-distributed-workers.md#alternatives), with the numbers.

## Work that several workers can share

Steps per second. The columns are the number of workers, or of engines before 2B.

| Load | Release | 1 worker | 2 workers | 4 workers | 8 workers |
| --- | --- | --- | --- | --- | --- |
| 40 runs × 25 parallel steps | Phase 1 | 99 (66–100) | 130 (98–166) | 182 (127–184) | 166 (118–189) |
|  | 2A | 75 (72–82) | 117 (115–120) | 98 (91–99) | 112 (92–116) |
|  | **2B** | **114** (102–128) | **196** (158–204) | **227** (183–231) | **215** (178–236) |
| 100 chains × 10 steps | Phase 1 | 82 (62–98) | 147 (99–169) | 148 (109–194) | 167 (110–173) |
|  | 2A | 74 (69–74) | 90 (86–104) | 92 (91–106) | 78 (75–80) |
|  | **2B** | **116** (93–121) | **180** (149–195) | **200** (177–217) | **182** (172–209) |
| One run, 400 parallel steps of 100 ms | Phase 1 | 29 (29–32) | 39 (37–44) | 45 (40–48) | 48 (38–55) |
|  | 2A | 31 (30–31) | 51 (43–54) | 42 (40–44) | 39 (38–41) |
|  | **2B** | **33** (32–33) | **64** (64–65) | **99** (97–101) | **85** (82–88) |
| 40 chains × 10 steps of 100 ms | Phase 1 | 31 (31–35) | 61 (58–68) | 102 (92–123) | 108 (102–165) |
|  | 2A | 32 (31–33) | 59 (55–62) | 90 (73–96) | 87 (67–88) |
|  | **2B** | **36** (35–36) | **68** (67–69) | **122** (119–129) | **144** (138–146) |
| 20 runs × 50, every fifth step takes 200 ms | Phase 1 | 45 (44–50) | 87 (86–104) | 128 (121–153) | 134 (117–178) |
|  | 2A | 53 (47–53) | 89 (85–102) | 104 (92–117) | 104 (68–127) |
|  | **2B** | **60** (59–61) | **123** (114–125) | **198** (180–207) | **231** (210–244) |

- **Steps that take a while get the most out of it.** 40 chains with steps of 100 ms are 1.9 times as fast with two workers, 3.4 with four and 4.1 with eight. That is the
  case that FlowForge is made for, because real nodes will wait for other services.
- **Steps that do nothing only measure the overhead.** Then four workers are 2.0 times as fast as one, and eight aren't faster than four. The machine is 84 % busy
  with four and 91 % with eight, of which PostgreSQL needs a whole core.
- **One run with slow steps** gets faster up to four workers. Then it reaches the limit of a single run: see the next table.
- **2A was at its best with two or four engines** in these loads. More didn't help, or harmed.

## One large run with very short steps

| Load | Release | 1 worker | 2 workers | 4 workers | 8 workers |
| --- | --- | --- | --- | --- | --- |
| 1,000 parallel steps | Phase 1 | 63 (55–73) | 62 (51–62) | 59 (51–71) | 57 (48–63) |
|  | 2A | 66 (64–71) | 42 (40–44) | 32 (31–36) | 30 (26–31) |
|  | **2B** | **118** (102–124) | **122** (106–136) | **112** (100–114) | **104** (79–105) |
| 500, joined at the end | Phase 1 | 67 (53–69) | 67 (51–73) | 69 (48–69) | 62 (48–65) |
|  | 2A | 69 (63–75) | 49 (47–53) | 38 (37–41) | 38 (35–41) |
|  | **2B** | **115** (97–122) | **117** (94–129) | **103** (81–112) | **94** (81–100) |

**More workers don't make one such run faster.** Each step changes the run twice, and both times under the lock on it: claimed, and finished. In the profile, the
lock was held for 7.6 ms for each step with two workers, and for 9.8 with eight. That leaves room for 130 and 100 steps per second, which is about what was measured. The rest of the
time, workers wait for each other: 52 ms for each step with four workers, 115 with eight. In 2A it was 180 and 396.

**With eight workers it is 15 % slower than with two.** Each worker keeps its own copy of the state, so each has to follow the changes of all the others.
And nine processes share four cores. In 2A, one run was 2.2 times slower with eight engines than with one. In Phase 1 the additional engines did nearly
nothing.

**This only matters for short steps.** A worker has 4 places, so it reaches 100 steps per second by itself if they take 40 ms or less. With steps of 100 ms it
takes between two and three workers, and with steps of one second it would take 25. The last number is calculated, not measured.

## Work that can't be shared

Only one step is ready at a time, so more workers can't help. The question is whether they harm.

| Load | Release | 1 worker | 2 workers | 4 workers | 8 workers |
| --- | --- | --- | --- | --- | --- |
| Chain of 100 | Phase 1 | 47 (46–51) | 47 (45–51) | 45 (44–48) | 47 (43–52) |
|  | 2A | 35 (32–37) | 31 (28–34) | 30 (30–31) | 28 (26–29) |
|  | **2B** | **71** (56–78) | **63** (43–66) | **55** (39–61) | **50** (37–51) |
| 100 times a condition with two branches | Phase 1 | 46 (38–47) | 48 (34–51) | 52 (34–57) | 47 (34–49) |
|  | 2A | 35 (31–37) | 30 (27–32) | 29 (28–30) | 27 (26–29) |
|  | **2B** | **56** (47–67) | **51** (39–61) | **48** (37–59) | **48** (40–52) |

They do: eight workers are 29 % slower than one on a chain of 100 steps. Each worker has to open its connections and to load the workflow when it gets its first
step, which takes 30 to 45 ms and matters for 8 of 100 steps. On a chain of 400, eight workers are 23 % slower: 67 → 52. What
remains is that every step goes to another process, which first has to be woken and to catch up. In Phase 1, whoever saved a result took the next step itself, so additional engines had no effect.

## Directly one after another

Here the three releases took turns about every two minutes, four times and each time in another order. So it hardly matters whether the machine becomes faster or slower. Steps per second, median of four:

| Load | Workers | Phase 1 | 2A | **2B** | 2B compared with 2A, each time | 2B compared with Phase 1, each time |
| --- | --- | --- | --- | --- | --- | --- |
| 1,000 parallel steps | 1 | 53 | 73 | 96 | **1.3 times** (1.3 to 1.4) | **1.9 times** (1.7 to 1.9) |
|  | 4 | 49 | 36 | 99 | **2.9 times** (2.5 to 3.0) | **2.0 times** (1.9 to 2.2) |
| 40 runs × 25 parallel steps | 1 | 78 | 78 | 112 | **1.5 times** (1.3 to 1.6) | **1.5 times** (1.4 to 1.5) |
|  | 4 | 146 | 78 | 192 | **2.5 times** (2.0 to 3.3) | **1.3 times** (1.3 to 1.4) |
| 40 chains × 10 steps of 100 ms | 1 | 32 | 32 | 35 | **1.1 times** (1.1 to 1.1) | **1.1 times** (1.1 to 1.2) |
|  | 4 | 101 | 84 | 115 | **1.4 times** (1.3 to 1.6) | **1.2 times** (1.0 to 1.2) |
| Chain of 100 | 1 | 44 | 34 | 56 | **1.6 times** (1.6 to 1.7) | **1.4 times** (1.1 to 1.5) |
|  | 4 | 45 | 30 | 45 | **1.5 times** (1.4 to 1.6) | **1.1 times** (0.9 to 1.2) |

- **2B was faster than 2A in all 32 pairs**, and faster than Phase 1 in 30 of them. The two others are the single chain with four workers, where both are about equally fast.
- **The regression is gone:** with four processes, one large run is 2.9 times as fast as in 2A, and twice as fast as in Phase 1.
- One worker alone does 1.1 to 1.6 times as much as one engine of 2A.

## Size of a workflow

Steps per second for one run, all steps parallel.

| Load | Release | 1 worker | 4 workers |
| --- | --- | --- | --- |
| 10 steps | Phase 1 | 57 (44–64) | 55 (43–56) |
|  | 2A | 60 (57–61) | 38 (37–45) |
|  | **2B** | **70** (68–78) | **54** (49–57) |
| 100 | Phase 1 | 63 (56–67) | 55 (51–71) |
|  | 2A | 80 (75–84) | 48 (48–49) |
|  | **2B** | **112** (106–119) | **101** (83–101) |
| 1,000 | Phase 1 | 63 (55–73) | 59 (51–71) |
|  | 2A | 66 (64–71) | 32 (31–36) |
|  | **2B** | **118** (102–124) | **112** (100–114) |
| 10,000 | Phase 1 | 57 | – |
|  | 2A | 73 | – |
|  | **2B** | **104** | **91** |

A run of 10,000 steps, the largest that is allowed, was measured once: 96 seconds with one worker and 110 with four. 2A needed 137 with one engine, Phase 1 174. 2A with
several engines wasn't measured at this size, because each engine would load 10,000 steps for nearly every change. The largest process needed 128 MiB.

The size makes little difference. With 10 steps, four workers are slower than one, because each of them loads the workflow for two or three steps.

## The way of a step in 2B

Median / 95th / 99th percentile in milliseconds. A step is measured from its claim to its saved result. "Places in use" is the time in which steps were in
progress, compared with all places.

| Load | Workers | Step ms | Run ms | From sending to the claim, ms | Waiting for a lock, ms per step | Statements per step | Most messages waiting | Places in use | Runs per second |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 40 runs × 25 parallel steps | 1 | 10 / 14 / 18 | 8,388 / 8,434 / 8,443 | 135 / 186 / 222 | 0.0 | 17.5 | 20 | 31 % | 4.6 |
|  | 4 | 20 / 30 / 48 | 4,028 / 4,165 / 4,189 | 67 / 102 / 184 | 1.2 | 16.7 | 20 | 30 % | 9.1 |
|  | 8 | 40 / 67 / 98 | 3,933 / 4,135 / 4,209 | 62 / 119 / 164 | 3.4 | 16.5 | 21 | 28 % | 8.6 |
| 100 chains × 10 steps | 1 | 10 / 14 / 16 | 7,716 / 7,787 / 7,803 | 158 / 196 / 208 | 0.0 | 22.6 | 20 | 31 % | 11.6 |
|  | 4 | 22 / 33 / 38 | 3,335 / 3,561 / 3,573 | 78 / 108 / 118 | 0.0 | 18.4 | 21 | 28 % | 20.0 |
|  | 8 | 42 / 70 / 84 | 2,354 / 2,807 / 2,830 | 61 / 137 / 170 | 0.0 | 18.0 | 21 | 25 % | 18.2 |
| One run, 400 parallel steps of 100 ms | 1 | 111 / 114 / 116 | 12,040 | 460 / 586 / 595 | 0.9 | 18.2 | 20 | 92 % | 0.08 |
|  | 4 | 124 / 144 / 154 | 4,095 | 144 / 201 / 242 | 27.1 | 15.8 | 20 | 77 % | 0.25 |
|  | 8 | 154 / 282 / 361 | 4,776 | 152 / 337 / 482 | 120.7 | 16.2 | 20 | 45 % | 0.21 |
| 40 chains × 10 steps of 100 ms | 1 | 110 / 114 / 117 | 10,500 / 10,830 / 10,910 | 581 / 611 / 616 | 0.0 | 25.7 | 20 | 89 % | 3.5 |
|  | 4 | 114 / 126 / 140 | 2,636 / 2,730 / 2,732 | 140 / 163 / 180 | 0.0 | 21.1 | 21 | 81 % | 12.2 |
|  | 8 | 132 / 158 / 178 | 1,910 / 2,027 / 2,081 | 42 / 87 / 112 | 0.1 | 19.4 | 20 | 56 % | 14.4 |
| 20 runs × 50, every fifth step takes 200 ms | 1 | 10 / 211 / 214 | 16,430 / 16,450 / 16,460 | 140 / 748 / 914 | 0.0 | 17.1 | 20 | 75 % | 1.2 |
|  | 4 | 17 / 220 / 226 | 4,843 / 4,896 / 4,952 | 70 / 153 / 193 | 1.0 | 16.2 | 20 | 69 % | 4.0 |
|  | 8 | 35 / 250 / 268 | 3,962 / 4,141 / 4,174 | 56 / 101 / 157 | 3.6 | 16.0 | 22 | 55 % | 4.6 |
| 1,000 parallel steps | 1 | 12 / 15 / 17 | 8,575 | 125 / 168 / 188 | 2.1 | 15.7 | 20 | 36 % | 0.12 |
|  | 4 | 33 / 74 / 102 | 9,016 | 129 / 213 / 262 | 51.7 | 15.6 | 20 | 25 % | 0.11 |
|  | 8 | 48 / 180 / 297 | 9,712 | 130 / 296 / 413 | 114.8 | 15.8 | 20 | 21 % | 0.10 |
| 500, joined at the end | 1 | 13 / 15 / 17 | 4,436 | 126 / 168 / 176 | 1.9 | 15.9 | 20 | 36 % | 0.23 |
|  | 4 | 36 / 75 / 97 | 4,941 | 140 / 239 / 314 | 52.2 | 15.8 | 20 | 25 % | 0.21 |
|  | 8 | 57 / 206 / 296 | 5,385 | 139 / 342 / 480 | 122.7 | 16.2 | 20 | 20 % | 0.19 |
| Chain of 100 | 1 | 6 / 8 / 14 | 1,453 | 2 / 3 / 8 | 0.0 | 21.8 | 1 | 12 % | 0.71 |
|  | 4 | 8 / 12 / 15 | 1,871 | 4 / 7 / 32 | 0.0 | 23.1 | 1 | 3 % | 0.55 |
|  | 8 | 7 / 15 / 16 | 2,028 | 4 / 32 / 34 | 0.0 | 23.7 | 1 | 1 % | 0.50 |
| 100 times a condition with two branches | 1 | 8 / 11 / 14 | 7,223 | 3 / 4 / 4 | 0.1 | 21.7 | 1 | 12 % | 0.14 |
|  | 4 | 9 / 12 / 19 | 8,417 | 4 / 6 / 10 | 0.0 | 22.0 | 1 | 3 % | 0.12 |
|  | 8 | 9 / 14 / 21 | 8,485 | 4 / 6 / 54 | 0.0 | 22.2 | 1 | 1 % | 0.12 |

- **A step that does nothing takes about 10 ms**: claim it, load its inputs, execute it, save the result. With 8 workers it takes about four times as long, because 32 places
  share four cores.
- **Steps of one run also wait for the lock on it**: 52 ms for each step with four workers, 115 with eight. Many runs hardly wait for each other, 3 ms with eight workers.
- **From sending to the claim, a message mostly queues.** 20 of them always wait, and one worker needs about 135 ms for as many. If nothing is in front of it, as in a chain, a step is
  claimed 2 to 4 ms after it was sent.
- **A place isn't a processor.** Steps that do nothing use only about 30 % of the places, because all places of a worker share one processor. If they wait for 100 ms, as for another service,
  one worker uses about 90 %.
- **The 99th percentile of the chains** shows the first step of each worker, which opens the connections and loads the workflow.

## What it costs

| Load | Workers | Release | Statements per step | Waiting for a lock, ms per step | Refused claims | Sent again | Connections | MiB, largest process |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1,000 parallel steps | 1 | Phase 1 | 35.0 | 0.8 | 0 | 0 | 5 | 74 |
|  |  | 2A | 29.8 | 2.3 | 0 | 0 | 5 | 81 |
|  |  | **2B** | 15.7 | 2.1 | 0 | 0 | 7 | 80 |
|  | 4 | Phase 1 | 37.1 | 1.3 | 0 | 0 | 17 | 73 |
|  |  | 2A | 47.8 | 180.1 | 805 | 0 | 19 | 84 |
|  |  | **2B** | 15.6 | 51.7 | 0 | 0 | 19 | 80 |
|  | 8 | Phase 1 | 39.2 | 1.7 | 0 | 0 | 30 | 73 |
|  |  | 2A | 53.5 | 396.1 | 684 | 0 | 39 | 84 |
|  |  | **2B** | 15.8 | 114.8 | 0 | 0 | 36 | 80 |
| 40 runs × 25 parallel steps | 1 | Phase 1 | 29.4 | 0.0 | 0 | 0 | 4 | 70 |
|  |  | 2A | 30.5 | 0.0 | 0 | 0 | 5 | 78 |
|  |  | **2B** | 17.5 | 0.0 | 0 | 0 | 6 | 77 |
|  | 4 | Phase 1 | 31.2 | 0.2 | 0 | 0 | 17 | 69 |
|  |  | 2A | 35.5 | 1.9 | 341 | 0 | 19 | 77 |
|  |  | **2B** | 16.7 | 1.2 | 0 | 0 | 19 | 76 |
|  | 8 | Phase 1 | 31.7 | 0.5 | 0 | 0 | 35 | 69 |
|  |  | 2A | 38.0 | 7.5 | 558 | 0 | 38 | 76 |
|  |  | **2B** | 16.5 | 3.4 | 0 | 0 | 30 | 76 |
| 40 chains × 10 steps of 100 ms | 1 | Phase 1 | 36.7 | 0.0 | 0 | 0 | 5 | 69 |
|  |  | 2A | 44.6 | 0.0 | 0 | 0 | 6 | 77 |
|  |  | **2B** | 25.7 | 0.0 | 0 | 0 | 8 | 76 |
|  | 4 | Phase 1 | 34.3 | 0.0 | 0 | 0 | 17 | 68 |
|  |  | 2A | 48.9 | 1.3 | 313 | 0 | 20 | 76 |
|  |  | **2B** | 21.1 | 0.0 | 0 | 0 | 17 | 75 |
|  | 8 | Phase 1 | 35.0 | 0.0 | 0 | 0 | 37 | 68 |
|  |  | 2A | 56.5 | 7.4 | 608 | 0 | 40 | 75 |
|  |  | **2B** | 19.4 | 0.1 | 0 | 0 | 30 | 75 |

Fewer statements and shorter locks are the reason for the speed. A process needs about the same memory in every release, whatever the load.

## Where the processor time goes

How many of the four cores each part used, from the first claim to the last result:

| Load | Workers | Release | Workers, all together | Orchestrator | PostgreSQL | Redis | The whole machine is busy | FlowForge, ms of a core for each step |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1,000 parallel steps | 1 | Phase 1 | 0.76 |  | 0.34 | 0.01 | 35 % | 12.0 |
|  |  | 2A | 0.85 |  | 0.41 | 0.03 | 40 % | 12.6 |
|  |  | **2B** | 0.80 | 0.09 | 0.42 | 0.04 | 39 % | 7.5 |
|  | 4 | Phase 1 | 0.81 |  | 0.37 | 0.02 | 37 % | 13.8 |
|  |  | 2A | 1.06 |  | 0.37 | 0.03 | 45 % | 31.9 |
|  |  | **2B** | 1.04 | 0.07 | 0.49 | 0.03 | 47 % | 9.9 |
|  | 8 | Phase 1 | 0.86 |  | 0.38 | 0.02 | 40 % | 14.9 |
|  |  | 2A | 1.07 |  | 0.42 | 0.02 | 46 % | 35.3 |
|  |  | **2B** | 1.06 | 0.07 | 0.51 | 0.03 | 49 % | 11.2 |
| 40 runs × 25 parallel steps | 1 | Phase 1 | 0.93 |  | 0.42 | 0.02 | 39 % | 9.5 |
|  |  | 2A | 0.91 |  | 0.45 | 0.03 | 43 % | 12.2 |
|  |  | **2B** | 0.86 | 0.16 | 0.54 | 0.04 | 46 % | 8.6 |
|  | 4 | Phase 1 | 2.09 |  | 0.90 | 0.02 | 81 % | 12.1 |
|  |  | 2A | 1.46 |  | 0.65 | 0.03 | 62 % | 14.8 |
|  |  | **2B** | 1.83 | 0.23 | 0.99 | 0.05 | 84 % | 9.5 |
|  | 8 | Phase 1 | 2.40 |  | 0.94 | 0.02 | 93 % | 14.5 |
|  |  | 2A | 2.12 |  | 0.93 | 0.04 | 89 % | 19.0 |
|  |  | **2B** | 2.19 | 0.19 | 1.01 | 0.05 | 91 % | 11.1 |
| 40 chains × 10 steps of 100 ms | 1 | Phase 1 | 0.49 |  | 0.26 | 0.02 | 25 % | 15.8 |
|  |  | 2A | 0.55 |  | 0.29 | 0.03 | 29 % | 17.4 |
|  |  | **2B** | 0.35 | 0.14 | 0.28 | 0.03 | 25 % | 13.6 |
|  | 4 | Phase 1 | 1.67 |  | 0.72 | 0.02 | 65 % | 16.4 |
|  |  | 2A | 1.70 |  | 0.77 | 0.05 | 68 % | 18.7 |
|  |  | **2B** | 1.29 | 0.31 | 0.74 | 0.06 | 64 % | 13.1 |
|  | 8 | Phase 1 | 2.20 |  | 0.95 | 0.03 | 83 % | 20.4 |
|  |  | 2A | 2.15 |  | 0.97 | 0.05 | 86 % | 24.7 |
|  |  | **2B** | 1.81 | 0.27 | 0.82 | 0.06 | 75 % | 14.4 |

- **Python needs the most.** With many runs and eight workers, FlowForge uses 2.4 cores, PostgreSQL 1.0 and Redis nearly nothing. The machine is 91 % busy. **That is why eight workers aren't
  faster than four here.** On a machine with more cores they may be, which wasn't measured.
- **One large run uses at most half of the machine**, whatever the number of workers. They wait for the lock.
- **The orchestrator with its dispatcher is cheap**: 0.4 of a core at most. It needs the most for chains, where it is woken for every single step.
- **2B needs less processor time for each step** than 2A and Phase 1, in each of these loads. 2A needed up to three times as much, because it loaded states and refused claims.

## The backlog

How many messages should wait in Redis for 32 places? Eight workers, `ENGINE_DISPATCH_BACKLOG` with 20, 64 and 200, three measurements each:

| Load | Steps per second: 20 | 64 | 200 | Median from sending to the claim, ms: 20 | 64 | 200 |
| --- | --- | --- | --- | --- | --- | --- |
| 40 runs × 25 parallel steps | 210 | 205 | 193 | 61 | 242 | 849 |
| One run, 400 parallel steps of 100 ms | 78 | 83 | 81 | 165 | 528 | 1,850 |
| 40 chains × 10 steps of 100 ms | 141 | 145 | 138 | 38 | 49 | 47 |

**The default stays at 20.** A longer queue isn't faster, because it is refilled when half of it was claimed. It only makes steps wait longer in Redis, where the order can't
be changed any more: a small run that starts then has to wait behind all of them.

## Recovery

Four workers execute 60 chains whose steps take 0.1 seconds, with the default settings. In the middle of it something ends. Three times each, **median and longest, in seconds
by the clock of PostgreSQL**:

| What happens | Next message | Next claim | The last lost step starts again | Lost attempts | Steps per second: before, in the 5 s after it, at the end |
| --- | --- | --- | --- | --- | --- |
| One of four workers is killed | 0.0, 0.0 | 0.0, 0.0 | 30.4, 30.6 | 4 / 4 / 3 | 123, 95, 94 with three workers |
| All workers are killed, and four others start | 0.7, 0.7 | 0.6, 0.6 | 30.6, 30.8 | 14 / 15 / 15 | 123, 103, 122 |
| The orchestrator is killed, a standby waits | 0.4, 0.5 | 0.0, 0.0 | – | 0 | 127, 118, 126 |
| The orchestrator is killed and starts again | 0.6, 0.6 | 0.0, 0.0 | – | 0 | 127, 116, 124 |
| The orchestrator is frozen, a standby waits | 8.8, 8.8 | 0.0, 0.0 | – | 0 | 127, 7, 125 |
| PostgreSQL restarts, counted from its first answer | 0.7, 0.7 | 0.2, 0.2 | – | 0 | 124, 111, 123 |
| Redis loses everything | 0.0, 0.0 | 0.0, 0.0 | – | 0 | 124, 125, 124 |

- **Only the steps that a dead worker had in progress wait**, for the rest of their lease of 30 seconds. Everything else goes on at once. A shorter `ENGINE_LEASE_SECONDS` shortens it.
- **A dead orchestrator is hardly noticeable**, because the workers go on with what is already in Redis.
- **A frozen one is worse than a dead one.** Its connection stays open, so nobody can know that it won't continue. A standby takes over when PostgreSQL ends the connection,
  and until then only the 20 steps that wait in Redis are executed.

**This measurement found a defect.** At first, the last number in the row of the frozen orchestrator was 0 instead of 125. It had been frozen in the middle of a transaction, whose locks
PostgreSQL would have kept for as long as the process stood still. All workers waited for them, one after another. Since then PostgreSQL
[ends such a transaction](../architecture/transaction-boundaries.md#when-a-transaction-doesnt-end) after 10 seconds. The row shows the measurement after the correction. In 14 more
attempts, everything ran at full speed 13 seconds after the freezing. The other rows are from before it, and nothing in them was frozen.

## Waiting for work

One orchestrator with one worker, and with four, for 20 seconds each:

| | 1 worker | 4 workers | Phase 1 and 2A, one engine |
| --- | --- | --- | --- |
| Transactions of PostgreSQL per second | 7.2 | 7.1 | 6.4 |
| Processor, orchestrator | 1.3 % of a core | 1.4 % | 2.0 % and 1.8 % |
| Processor, each worker | 0.1 % | 0.1 % | |
| Memory of each process | 73 MiB | 73 MiB | |

**An idle worker costs nearly nothing** but its memory: it waits for Redis, and reports every 5 seconds.

## Not measured

- More than one machine. PostgreSQL, Redis and all workers shared four cores, so nobody can conclude from this how eight workers behave on machines of their own.
- PostgreSQL with other settings, a slower disk, or a network between the parts.
- Large outputs with several workers. The [limits of Phase 1](phase-1-load.md) for one engine still apply to each worker.
- Loads over hours. That is milestone 2D.
