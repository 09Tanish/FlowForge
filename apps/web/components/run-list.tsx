"use client";

import { ListChecks } from "lucide-react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useCallback } from "react";
import { Choice } from "@/components/choice";
import { EmptyState } from "@/components/empty-state";
import { LoadState } from "@/components/load-state";
import { Pager, usePages } from "@/components/pager";
import { describeCounts, RunStateLabel } from "@/components/run-state";
import { Cell, Table } from "@/components/table";
import { getRuns, getWorkflows, type Page, type Run, type WorkflowItem } from "@/lib/api";
import { formatDate, formatDuration } from "@/lib/format";
import { usePolling } from "@/lib/polling";

const isActive = (run: Run) => run.state === "pending" || run.state === "running";
/** Often while something happens, and rarely otherwise. */
const soonIfActive = (page: Page<Run>) => (page.items.some(isActive) ? 3_000 : 15_000);

const loadWorkflows = async () => {
  const all: WorkflowItem[] = [];
  let cursor: string | null = null;
  // shortcut: the first 200 workflows can be chosen. Search when somebody has more.
  for (let page = 0; page < 10; page += 1) {
    const found: Page<WorkflowItem> = await getWorkflows(cursor);
    all.push(...found.items);
    cursor = found.next_cursor;
    if (!cursor) break;
  }
  return all;
};
const never = () => null;
const STATES = ["pending", "running", "succeeded", "failed", "cancelled"] as const;

export function RunList() {
  const address = useSearchParams();
  const filter = new URLSearchParams(
    ["workflow_id", "state"].flatMap((name) => {
      const value = address.get(name);
      return value ? [[name, value]] : [];
    }),
  );
  const change = (name: string, value: string) => {
    const next = new URLSearchParams(filter);
    if (value) next.set(name, value);
    else next.delete(name);
    window.history.replaceState(null, "", `/executions${next.size ? `?${next}` : ""}`);
  };
  const workflows = usePolling(loadWorkflows, never);
  return (
    <>
      <search aria-label="Filters" className="flex flex-wrap items-end gap-4">
        <Choice
          label="Workflow"
          value={filter.get("workflow_id")}
          options={(workflows.data ?? []).map((workflow) => [workflow.id, workflow.name])}
          onChange={(value) => change("workflow_id", value)}
        />
        <Choice
          label="State"
          value={filter.get("state")}
          options={STATES.map((state) => [state, state[0]!.toUpperCase() + state.slice(1)])}
          onChange={(value) => change("state", value)}
        />
      </search>
      <Pages key={String(filter)} filter={String(filter)} />
    </>
  );
}

function Pages({ filter }: { filter: string }) {
  const pages = usePages();
  return <RunPage key={pages.cursor} filter={filter} pages={pages} />;
}

function RunPage({ filter, pages }: { filter: string; pages: ReturnType<typeof usePages> }) {
  const { cursor } = pages;
  const polled = usePolling(
    useCallback(() => getRuns(cursor, filter), [cursor, filter]),
    soonIfActive,
  );
  return (
    <LoadState polled={polled} what="The executions">
      {({ items, next_cursor }) =>
        items.length === 0 && pages.number === 1 ? (
          <EmptyState icon={ListChecks} title={filter ? "No execution fits" : "No executions yet"}>
            {filter
              ? "Change a filter to see others."
              : "Publish a workflow and run it. It appears here within seconds."}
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
