"use client";

import { FORBIDDEN } from "@/lib/explain";
import { NeedsRole } from "@/components/needs-role";
import { Pause, Pencil, Play, Trash2 } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useState } from "react";
import { Dialog } from "@/components/dialog";
import { LoadState } from "@/components/load-state";
import { Pager, usePages } from "@/components/pager";
import { ScheduleDialog } from "@/components/schedule-dialog";
import {
  describeOutcome,
  NO_SCHEDULER,
  pausedWhy,
  ScheduleState,
} from "@/components/schedule-state";
import { Code } from "@/components/step-row";
import { BUTTON, PRIMARY } from "@/components/styles";
import { Cell, Table } from "@/components/table";
import { ApiError } from "@/lib/api";
import { plural } from "@/lib/format";
import { usePolling } from "@/lib/polling";
import {
  deleteSchedule,
  describeRule,
  formatInZone,
  getOccurrences,
  getSchedule,
  pauseSchedule,
  resumeSchedule,
  type Schedule,
} from "@/lib/schedules";
import { asApiError, getWorkflow, isUncertain } from "@/lib/workflows";

const often = () => 5_000;
const never = () => null;

export function ScheduleDetail({ id }: { id: string }) {
  const polled = usePolling(
    useCallback(() => getSchedule(id), [id]),
    often,
  );
  const gone = !polled.data && (polled.error?.status === 404 || polled.error?.status === 422);
  return (
    <>
      <div>
        <Link href="/schedules" className="text-accent text-sm underline">
          All schedules
        </Link>
        <h1 className="mt-2">{gone ? "There is no schedule with this ID" : "Schedule"}</h1>
      </div>
      {!gone && (
        <LoadState polled={polled} what="This schedule">
          {(schedule) => <Shown schedule={schedule} reload={polled.refresh} />}
        </LoadState>
      )}
    </>
  );
}

function Shown({ schedule, reload }: { schedule: Schedule; reload: () => void }) {
  const workflow = usePolling(
    useCallback(() => getWorkflow(schedule.workflow_id), [schedule.workflow_id]),
    never,
  );
  const zone = schedule.time_zone;
  const facts: [string, string][] = [
    ["Rule", describeRule(schedule)],
    ...(schedule.cron ? [["Cron expression", schedule.cron] as [string, string]] : []),
    ["Time zone", zone],
    ["Version that runs", String(schedule.workflow_version)],
    ["If a time is missed", schedule.missed === "skip" ? "Skip it" : "Run once, for the latest"],
    [
      "If the run before hasn't ended",
      schedule.overlap === "skip" ? "Skip this time" : "Start another one",
    ],
  ];
  return (
    <>
      <section aria-label="Summary" className="bg-surface border-line rounded-lg border p-4">
        <div role="status" className="grid gap-1 text-sm">
          <ScheduleState schedule={schedule} />
          {schedule.paused_reason && <p>{pausedWhy(schedule.paused_reason)}</p>}
          {schedule.overdue && <p>{NO_SCHEDULER}</p>}
        </div>
        <p className="mt-2 text-sm">
          Workflow:{" "}
          <Link href={`/workflows/${schedule.workflow_id}`} className="text-accent underline">
            {workflow.data?.name ?? schedule.workflow_id}
          </Link>
        </p>
        {schedule.latest_version > schedule.workflow_version && (
          <p className="mt-1 text-sm">
            Version {schedule.latest_version} is published. This schedule still runs version{" "}
            {schedule.workflow_version}: change the schedule to move it.
          </p>
        )}
        <dl className="mt-3 grid gap-x-8 gap-y-2 text-sm sm:grid-cols-2 lg:grid-cols-3">
          {facts.map(([name, value]) => (
            <div key={name}>
              <dt className="text-muted">{name}</dt>
              <dd className="[overflow-wrap:anywhere]">{value}</dd>
            </div>
          ))}
        </dl>
      </section>
      <NeedsRole role="editor" what="Changing a schedule">
        <Actions schedule={schedule} reload={reload} />
      </NeedsRole>
      {schedule.next_occurrences.length > 0 && (
        <section aria-labelledby="next" className="grid gap-2">
          <h2 id="next">Next times</h2>
          <ul className="text-sm">
            {schedule.next_occurrences.map((time) => (
              <li key={time}>{formatInZone(time, zone)}</li>
            ))}
          </ul>
        </section>
      )}
      <section aria-labelledby="input" className="grid gap-2">
        <h2 id="input">Input of every run</h2>
        <Code label="Input of every run">{JSON.stringify(schedule.input, null, 2)}</Code>
      </section>
      <section aria-labelledby="history" className="grid gap-3">
        <h2 id="history">What happened</h2>
        <History id={schedule.id} zone={zone} />
      </section>
    </>
  );
}

function Actions({ schedule, reload }: { schedule: Schedule; reload: () => void }) {
  const router = useRouter();
  const [open, setOpen] = useState<"edit" | "delete" | null>(null);
  const [state, setState] = useState<"idle" | "sending" | ApiError>("idle");
  const sending = state === "sending";
  const send = async (change: () => Promise<unknown>, done: () => void) => {
    setState("sending");
    try {
      await change();
      setState("idle");
      done();
    } catch (error) {
      setState(asApiError(error));
      reload();
    }
  };
  const problem = state instanceof ApiError && (
    <p role="alert" className="border-bad w-full border-l-2 pl-3 text-sm">
      {isUncertain(state)
        ? "The API didn't confirm it. Check the state above, then try again."
        : state.code === "forbidden"
          ? FORBIDDEN
          : `The API refused it: ${state.code ?? `HTTP ${state.status}`}.`}
    </p>
  );
  return (
    <div className="flex flex-wrap gap-2">
      <button
        type="button"
        disabled={sending || schedule.paused_reason === "workflow_archived"}
        className={BUTTON}
        onClick={() =>
          void send(() => (schedule.enabled ? pauseSchedule : resumeSchedule)(schedule.id), reload)
        }
      >
        {schedule.enabled ? (
          <Pause aria-hidden className="size-4" />
        ) : (
          <Play aria-hidden className="size-4" />
        )}
        {schedule.enabled ? "Pause" : "Resume"}
      </button>
      <button
        type="button"
        disabled={schedule.paused_reason === "workflow_archived"}
        className={BUTTON}
        onClick={() => setOpen("edit")}
      >
        <Pencil aria-hidden className="size-4" />
        Change
      </button>
      <button
        type="button"
        className={`${BUTTON} text-bad`}
        onClick={() => {
          setState("idle");
          setOpen("delete");
        }}
      >
        <Trash2 aria-hidden className="size-4" />
        Delete
      </button>
      {!open && problem}
      {open === "edit" && (
        <ScheduleDialog
          schedule={schedule}
          onClose={() => {
            setOpen(null);
            reload();
          }}
          onSaved={() => {
            setOpen(null);
            reload();
          }}
        />
      )}
      {open === "delete" && (
        <Dialog title="Delete this schedule?" onClose={() => setOpen(null)} locked={sending}>
          <p>
            No further runs are started by it. Its runs stay, but its history of what happened
            can&apos;t be seen any more. This can&apos;t be undone here.
          </p>
          {problem}
          <div className="flex gap-3">
            <button
              type="button"
              className={PRIMARY}
              disabled={sending}
              onClick={() =>
                void send(
                  () => deleteSchedule(schedule.id),
                  () => router.push("/schedules"),
                )
              }
            >
              Delete the schedule
            </button>
            <button type="button" className={BUTTON} onClick={() => setOpen(null)}>
              Keep it
            </button>
          </div>
        </Dialog>
      )}
    </div>
  );
}

function History({ id, zone }: { id: string; zone: string }) {
  const pages = usePages();
  return <HistoryPage key={pages.cursor} id={id} zone={zone} pages={pages} />;
}

function HistoryPage({
  id,
  zone,
  pages,
}: {
  id: string;
  zone: string;
  pages: ReturnType<typeof usePages>;
}) {
  const { cursor } = pages;
  const polled = usePolling(
    useCallback(() => getOccurrences(id, cursor), [id, cursor]),
    often,
  );
  return (
    <LoadState polled={polled} what="The history">
      {({ items, next_cursor }) =>
        items.length === 0 && pages.number === 1 ? (
          <p className="text-muted text-sm">Nothing yet. No time has been due.</p>
        ) : (
          <>
            <Table label="Occurrences" columns={["Due", "Outcome", "Run", "Left out"]}>
              {items.map((one) => (
                <tr key={one.due_at}>
                  <Cell name="Due" main>
                    {formatInZone(one.due_at, zone)}
                  </Cell>
                  <Cell name="Outcome">{describeOutcome(one.outcome, one.reason)}</Cell>
                  <Cell name="Run">
                    {one.run_id ? (
                      <Link
                        href={`/executions/${one.run_id}`}
                        className="text-accent font-mono underline"
                      >
                        {one.run_id.slice(0, 8)}
                      </Link>
                    ) : (
                      "None"
                    )}
                  </Cell>
                  <Cell name="Left out">
                    {one.missed
                      ? `${one.missed_at_least ? "At least " : ""}${plural(one.missed, "time")}`
                      : "None"}
                  </Cell>
                </tr>
              ))}
            </Table>
            <Pager pages={pages} next={next_cursor} label="Pages of occurrences" />
          </>
        )
      }
    </LoadState>
  );
}
