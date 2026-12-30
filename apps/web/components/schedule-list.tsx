"use client";

import { NeedsRole } from "@/components/needs-role";
import { CalendarClock, Plus } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useCallback, useState } from "react";
import { Choice } from "@/components/choice";
import { EmptyState } from "@/components/empty-state";
import { LoadState } from "@/components/load-state";
import { Pager, usePages } from "@/components/pager";
import { ScheduleDialog } from "@/components/schedule-dialog";
import { describeOutcome, NO_SCHEDULER, ScheduleState } from "@/components/schedule-state";
import { PRIMARY } from "@/components/styles";
import { Cell, Table } from "@/components/table";
import { getAllWorkflows, type WorkflowItem } from "@/lib/api";
import { usePolling } from "@/lib/polling";
import { describeRule, formatInZone, getOccurrences, getSchedules } from "@/lib/schedules";

const never = () => null;
const often = () => 10_000;

export function ScheduleList() {
  const router = useRouter();
  const address = useSearchParams();
  const filter = new URLSearchParams(
    ["workflow_id", "enabled"].flatMap((name) => {
      const value = address.get(name);
      return value ? [[name, value]] : [];
    }),
  );
  const change = (name: string, value: string) => {
    const next = new URLSearchParams(filter);
    if (value) next.set(name, value);
    else next.delete(name);
    window.history.replaceState(null, "", `/schedules${next.size ? `?${next}` : ""}`);
  };
  const workflows = usePolling(getAllWorkflows, never);
  const [creating, setCreating] = useState(false);
  return (
    <>
      <div className="flex flex-wrap items-end justify-between gap-4">
        <search aria-label="Filters" className="flex flex-wrap items-end gap-4">
          <Choice
            label="Workflow"
            value={filter.get("workflow_id")}
            options={(workflows.data ?? []).map((workflow) => [workflow.id, workflow.name])}
            onChange={(value) => change("workflow_id", value)}
          />
          <Choice
            label="State"
            value={filter.get("enabled")}
            options={[
              ["true", "Active"],
              ["false", "Paused"],
            ]}
            onChange={(value) => change("enabled", value)}
          />
        </search>
        <NeedsRole role="editor" what="Creating a schedule">
          <button
            type="button"
            disabled={!workflows.data}
            onClick={() => setCreating(true)}
            className={PRIMARY}
          >
            <Plus aria-hidden className="size-4" />
            New schedule
          </button>
        </NeedsRole>
      </div>
      <Pages key={String(filter)} filter={String(filter)} workflows={workflows.data ?? []} />
      {creating && (
        <ScheduleDialog
          workflows={workflows.data}
          workflowId={filter.get("workflow_id") ?? undefined}
          onClose={() => setCreating(false)}
          onSaved={(schedule) => router.push(`/schedules/${schedule.id}`)}
        />
      )}
    </>
  );
}

type Shared = { filter: string; workflows: WorkflowItem[] };

function Pages(props: Shared) {
  const pages = usePages();
  return <SchedulePage key={pages.cursor} {...props} pages={pages} />;
}

function SchedulePage({
  filter,
  workflows,
  pages,
}: Shared & { pages: ReturnType<typeof usePages> }) {
  const { cursor } = pages;
  const polled = usePolling(
    useCallback(() => getSchedules(cursor, filter), [cursor, filter]),
    often,
  );
  return (
    <LoadState polled={polled} what="The schedules">
      {({ items, next_cursor }) =>
        items.length === 0 && pages.number === 1 ? (
          <EmptyState icon={CalendarClock} title={filter ? "No schedule fits" : "No schedules yet"}>
            {filter
              ? "Change a filter to see others."
              : "Publish a workflow, then make a schedule that runs it."}
          </EmptyState>
        ) : (
          <>
            {items.some((schedule) => schedule.overdue) && (
              <p role="alert" className="border-bad border-l-2 pl-3 text-sm">
                {NO_SCHEDULER}
              </p>
            )}
            <Table
              label="Schedules"
              columns={["Workflow", "Rule", "Time zone", "Next time", "State", "Last result"]}
            >
              {items.map((schedule) => (
                <tr key={schedule.id}>
                  <Cell name="Workflow" main>
                    <Link href={`/schedules/${schedule.id}`} className="text-accent underline">
                      {workflows.find((one) => one.id === schedule.workflow_id)?.name ??
                        schedule.workflow_id.slice(0, 8)}
                    </Link>
                  </Cell>
                  <Cell name="Rule">{describeRule(schedule)}</Cell>
                  <Cell name="Time zone">{schedule.time_zone}</Cell>
                  <Cell name="Next time">
                    {schedule.next_at
                      ? formatInZone(schedule.next_at, schedule.time_zone)
                      : "None while paused"}
                  </Cell>
                  <Cell name="State">
                    <ScheduleState schedule={schedule} />
                  </Cell>
                  <Cell name="Last result">
                    <LastResult id={schedule.id} />
                  </Cell>
                </tr>
              ))}
            </Table>
            <Pager pages={pages} next={next_cursor} label="Pages of schedules" />
          </>
        )
      }
    </LoadState>
  );
}

// shortcut: one request for each row, until the list of the API has the last occurrence.
function LastResult({ id }: { id: string }) {
  const polled = usePolling(
    useCallback(() => getOccurrences(id, null, 1), [id]),
    often,
  );
  if (!polled.data) return polled.error ? "Not known" : "Loading";
  const [last] = polled.data.items;
  return last ? describeOutcome(last.outcome, last.reason) : "Not run yet";
}
