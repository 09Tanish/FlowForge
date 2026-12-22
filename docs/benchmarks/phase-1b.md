# Benchmark of the core, Phase 1B

Measured on 2026-12-22. No database, network or real work is involved, so this says how fast FlowForge
*decides*, not how fast it will run workflows. **It isn't a comparison with n8n or any other product.**

## Method

- **Machine:** cloud container with 4 virtual Intel Xeon cores at 2.1 GHz and 15 GiB of memory, Linux,
  Python 3.13.18. One process and one thread.
- **Shapes:** *linear* is a chain. *Wide* is one start, everything else side by side, and one merge.
  *Branching* is a chain of conditions with two paths each that meet again.
- **Times:** median of 15 repetitions, and of 5 for 10,000 nodes. Whole runs: median of 3, and a single one
  for 10,000 nodes.
- **Memory:** peak that Python allocated while reading and planning, measured with `tracemalloc`.
- The machine is shared. Times of the same step differed by up to a factor of two between two executions,
  so only the order of magnitude and the growth mean something.

To repeat it, which takes about half a minute:

```bash
uv run python packages/core/tools/benchmark.py
```

## Results

Times in milliseconds.

| Shape | Nodes | Edges | Read | Validate | Find cycles | Sort | Plan | Recover | Whole run | Per event | Memory in MiB |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Linear | 10 | 9 | 0.29 | 0.23 | 0.03 | 0.02 | 0.27 | 0.07 | 0.31 | 0.015 | 0.04 |
| Linear | 100 | 99 | 1.9 | 1.2 | 0.15 | 0.06 | 1.5 | 0.21 | 2.2 | 0.011 | 0.31 |
| Linear | 1,000 | 999 | 11 | 6.9 | 0.79 | 0.27 | 8.2 | 1.1 | 35 | 0.018 | 3.0 |
| Linear | 10,000 | 9,999 | 156 | 141 | 16 | 5.1 | 169 | 21 | 1,734 | 0.087 | 30 |
| Wide | 10 | 16 | 0.34 | 0.24 | 0.03 | 0.02 | 0.29 | 0.06 | 0.33 | 0.016 | 0.04 |
| Wide | 100 | 196 | 2.4 | 1.5 | 0.16 | 0.09 | 1.8 | 0.21 | 2.0 | 0.010 | 0.38 |
| Wide | 1,000 | 1,996 | 25 | 15 | 0.87 | 0.61 | 11 | 1.2 | 34 | 0.017 | 3.9 |
| Wide | 10,000 | 19,996 | 186 | 119 | 17 | 8.6 | 155 | 13 | 2,687 | 0.134 | 42 |
| Branching | 10 | 10 | 0.22 | 0.19 | 0.02 | 0.02 | 0.22 | 0.04 | 0.21 | 0.011 | 0.04 |
| Branching | 100 | 118 | 2.5 | 1.8 | 0.17 | 0.07 | 1.9 | 0.22 | 1.3 | 0.008 | 0.34 |
| Branching | 1,000 | 1,198 | 25 | 14 | 1.5 | 0.54 | 17 | 2.0 | 29 | 0.018 | 3.2 |
| Branching | 10,000 | 11,998 | 215 | 116 | 15 | 6.8 | 149 | 16 | 1,382 | 0.086 | 33 |

*Plan* includes validation. *Whole run* plays every event of a run, two for each step.

## What it shows

- **Reading, validating, planning and memory grow in proportion to the size**, apart from the noise.
- **A whole run doesn't.** Every event copies the state of all steps, so ten times the nodes take 40 to 80
  times as long at the upper end. At 10,000 nodes that is about 0.1 ms for each event, which is
  acceptable. The database will be slower than that.

## Found and corrected

The first execution took 14 seconds for a whole linear run of 10,000 nodes, or 0.7 ms for each event. The
copy of the state used a slow path in Python for read-only maps. It now takes 1.7 seconds.

## Remaining worst case

If the 9,998 parallel steps before one merge end in exactly the opposite order of the document, the merge is
read again almost completely each time. That run took 15 seconds, instead of 2.6 in the order of the
document and 2.4 in a random order. This is 0.8 ms for each event. It isn't corrected, because the case is
extreme and a counter in the saved state would be another thing that could be wrong.
