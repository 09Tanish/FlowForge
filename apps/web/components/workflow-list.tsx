"use client";

import { Workflow } from "lucide-react";
import { useCallback } from "react";
import { EmptyState } from "@/components/empty-state";
import { LoadState } from "@/components/load-state";
import { Pager, usePages } from "@/components/pager";
import { Cell, Table } from "@/components/table";
import { getWorkflows, type WorkflowItem } from "@/lib/api";
import { formatDate } from "@/lib/format";
import { usePolling } from "@/lib/polling";

const everyHalfMinute = () => 30_000;

export function WorkflowList() {
  const pages = usePages();
  return <WorkflowPage key={pages.cursor} pages={pages} />;
}

function describe(workflow: WorkflowItem): string {
  if (workflow.archived_at) return "Archived";
  return workflow.latest_version === null ? "Draft only" : "Published";
}

function WorkflowPage({ pages }: { pages: ReturnType<typeof usePages> }) {
  const { cursor } = pages;
  const polled = usePolling(
    useCallback(() => getWorkflows(cursor), [cursor]),
    everyHalfMinute,
  );
  return (
    <LoadState polled={polled} what="The workflows">
      {({ items, next_cursor }) =>
        items.length === 0 && pages.number === 1 ? (
          <EmptyState icon={Workflow} title="No workflows yet">
            Create one with the API: see docs/api/workflows.md. The visual builder is planned for
            Phase 3.
          </EmptyState>
        ) : (
          <>
            <Table
              label="Workflows"
              columns={["Name", "Status", "Published version", "Draft revision", "Last updated"]}
            >
              {items.map((workflow) => (
                <tr key={workflow.id}>
                  <Cell name="Name" main>
                    {workflow.name}
                  </Cell>
                  <Cell name="Status">{describe(workflow)}</Cell>
                  <Cell name="Published version">{workflow.latest_version ?? "None"}</Cell>
                  <Cell name="Draft revision">{workflow.revision}</Cell>
                  <Cell name="Last updated">{formatDate(workflow.updated_at)}</Cell>
                </tr>
              ))}
            </Table>
            <Pager pages={pages} next={next_cursor} label="Pages of workflows" />
          </>
        )
      }
    </LoadState>
  );
}
