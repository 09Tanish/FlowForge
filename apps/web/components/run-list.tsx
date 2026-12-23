"use client";

import { ListChecks } from "lucide-react";
import Link from "next/link";
import { useCallback } from "react";
import { EmptyState } from "@/components/empty-state";
import { LoadState } from "@/components/load-state";
import { Pager, usePages } from "@/components/pager";
import { describeCounts, RunStateLabel } from "@/components/run-state";
import { Cell, Table } from "@/components/table";
import { getRuns, type Page, type Run } from "@/lib/api";
import { formatDate, formatDuration } from "@/lib/format";
import { usePolling } from "@/lib/polling";

const isActive = (run: Run) => run.state === "pending" || run.state === "running";
/** Often while something happens, and rarely otherwise. */
const soonIfActive = (page: Page<Run>) => (page.items.some(isActive) ? 3_000 : 15_000);

export function RunList() {
  const pages = usePages();
  return <RunPage key={pages.cursor} pages={pages} />;
}

function RunPage({ pages }: { pages: ReturnType<typeof usePages> }) {
  const { cursor } = pages;
  const polled = usePolling(
    useCallback(() => getRuns(cursor), [cursor]),
    soonIfActive,
  );
  return (
    <LoadState polled={polled} what="The executions">
      {({ items, next_cursor }) =>
        items.length === 0 && pages.number === 1 ? (
          <EmptyState icon={ListChecks} title="No executions yet">
            Start one with the API: see docs/api/runs.md. It appears here within seconds.
          </EmptyState>
        ) : (
          <>
            <Table
              label="Executions"
              columns={[
                "Execution",
                "Workflow",
                "Status",
                "Started",
                "Finished",
                "Duration",
                "Steps",
              ]}
            >
              {items.map((run) => (
                <tr key={run.id}>
                  <Cell name="Execution">
                    <Link
                      href={`/executions/${run.id}`}
                      title={run.id}
                      className="text-accent font-mono underline"
                    >
                      {run.id.slice(0, 8)}
                    </Link>
                  </Cell>
                  <Cell name="Workflow">
                    <span className="font-semibold">{run.workflow_name}</span>, version{" "}
                    {run.workflow_version}
                  </Cell>
                  <Cell name="Status">
                    <RunStateLabel state={run.state} />
                  </Cell>
                  <Cell name="Started">
                    {run.started_at ? formatDate(run.started_at) : "Not started"}
                  </Cell>
                  <Cell name="Finished">
                    {run.finished_at ? formatDate(run.finished_at) : "Not finished"}
                  </Cell>
                  <Cell name="Duration">
                    {run.started_at && run.finished_at
                      ? formatDuration(run.started_at, run.finished_at)
                      : "–"}
                  </Cell>
                  <Cell name="Steps">{describeCounts(run.step_counts)}</Cell>
                </tr>
              ))}
            </Table>
            <Pager pages={pages} next={next_cursor} label="Pages of executions" />
          </>
        )
      }
    </LoadState>
  );
}
