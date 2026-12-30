# How a milestone is built by a team

The owner asked for this way of working on 2026-12-27, for every milestone from 2D.1 on. The approval policy in `CLAUDE.md` stays as it is.

## Rules

1. **One lead, up to ten developers.** The lead owns the shared contract, the files that everybody needs, lock files and merging. A small change needs fewer developers. Don't invent tasks to reach a number.
2. **The contract comes first.** The lead writes and tests the shared interface, commits it, and only then does everybody start at the same time.
3. **Each developer has an own worktree, branch and list of files.** Nobody edits a file of somebody else, except for one to three lines that they name in their report.
4. **Everything disposable is separate.** Each developer has an own `TEST_SLOT`, which gives Docker projects, volumes and ports of their own.
5. **The machine is the limit, not the number of developers.** On 4 cores, two integration tests run at the same time. **Nothing else runs beside a benchmark.**
6. **Merge early.** The lead merges each branch when it is ready, and runs the tests of what it touched. The complete suite runs before the delivery, from a fresh checkout.
7. **Somebody who wrote none of it reviews it**, reads the code instead of only running the tests, and reports findings with a way to reproduce them.
8. **Reports say what was run.** PASS, FAIL, BLOCKED or NOT RUN, measured or estimated. How many worked at the same time, how long it took, and what held it up is part of the report.

## GitHub Actions

The account has a limited quota. While the owner hasn't confirmed that there is some left, nothing is pushed, because a push to a pull request starts the workflow. Every job of
`.github/workflows/ci.yml` is run locally instead, commits stay local, and a Git bundle keeps the work. The workflow itself is never switched off or weakened.
