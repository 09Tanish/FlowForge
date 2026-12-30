"use client";

import { FORBIDDEN } from "@/lib/explain";
import { useCan } from "@/lib/session";
import { NeedsRole } from "@/components/needs-role";
import { Ban, Play } from "lucide-react";
import Link from "next/link";
import { useCallback, useState } from "react";
import { Dialog } from "@/components/dialog";
import { EmptyRun } from "@/components/empty-run";
import { RunError } from "@/components/failure-text";
import { LoadState } from "@/components/load-state";
import { Pager, usePages } from "@/components/pager";
import { Chain, Recovery } from "@/components/recovery";
import { RunButton } from "@/components/run-dialog";
import { RunGraph } from "@/components/run-graph";
import { describeCounts, RunStateLabel, startedBy } from "@/components/run-state";
import { RunTiming } from "@/components/run-timing";
import { Code, StepRow } from "@/components/step-row";
import { BUTTON, PRIMARY } from "@/components/styles";
import {
  ApiError,
  getEvents,
  getRun,
  getSteps,
  type Run,
  type RunEvent,
  type RunWithInput,
} from "@/lib/api";
import { formatDate, formatDuration, formatTime } from "@/lib/format";
import { usePolling } from "@/lib/polling";
import { asApiError, cancelRun } from "@/lib/workflows";

const isActive = (run: Run) => run.state === "pending" || run.state === "running";
const whileActive = (run: Run) => (isActive(run) ? 2_000 : null);
const soon = () => 2_000;
const never = () => null;

export function RunDetail({ id }: { id: string }) {
  const polled = usePolling(
    useCallback(() => getRun(id), [id]),
    whileActive,
  );
  // An ID that isn't one gives 422, and an unknown one 404. For a reader, both are the same.
  if (!polled.data && (polled.error?.status === 404 || polled.error?.status === 422)) {
    return (
      <div>
        <h1>There is no execution with this ID</h1>
        <BackLink />
      </div>
    );
  }
  return (
    <>
      <div>
        <BackLink />
        <h1 className="mt-2">{polled.data?.workflow_name ?? "Execution"}</h1>
      </div>
      <LoadState polled={polled} what="This execution">
        {(run) => (
          <>
            <Summary run={run} />
            <Actions run={run} reload={polled.refresh} />
            <NeedsRole role="operator" what="Cancelling or repeating an execution">
              {null}
            </NeedsRole>
            <RunGraph
              runId={id}
              workflowId={run.workflow_id}
              version={run.workflow_version}
              active={isActive(run)}
            />
            <section aria-labelledby="input" className="grid gap-3">
              <h2 id="input">Input</h2>
              {run.emptied_at ? (
                <p className="border-wait border-l-2 pl-3 text-sm">
                  An administrator removed the input and all outputs on {formatDate(run.emptied_at)}
                  . The steps show <code>null</code> instead of them.
                </p>
              ) : (
                <InputText input={run.input} />
              )}
            </section>
            <Steps id={id} active={isActive(run)} />
            {run.state === "cancelled" && (
              <Recovery id={id} title={`${run.workflow_name}, version ${run.workflow_version}`}>
                Somebody cancelled it.
              </Recovery>
            )}
            {(run.recovers_run_id || run.recovered_by_run_id) && <Chain id={id} />}
            <RunTiming id={id} active={isActive(run)} />
            <Events id={id} active={isActive(run)} />
          </>
        )}
      </LoadState>
    </>
  );
}

function BackLink() {
  return (
    <Link href="/executions" className="text-accent text-sm underline">
      All executions
    </Link>
  );
}

function Summary({ run }: { run: Run }) {
  const facts = [
    ["Execution ID", run.id],
    ["Version", String(run.workflow_version)],
    ...(startedBy(run.trigger) ? [["Started by", startedBy(run.trigger)!]] : []),
    ["Created", formatDate(run.created_at)],
    ["Started", run.started_at ? formatDate(run.started_at) : "Not started"],
    ["Finished", run.finished_at ? formatDate(run.finished_at) : "Not finished"],
    [
      "Duration",
      run.started_at && run.finished_at ? formatDuration(run.started_at, run.finished_at) : "–",
    ],
    ...(run.deadline_at ? [["Deadline", formatDate(run.deadline_at)]] : []),
    ["Steps", describeCounts(run.step_counts)],
  ];
  return (
    <section aria-label="Summary" className="bg-surface border-line rounded-lg border p-4">
      <div role="status">
        <RunStateLabel state={run.state} />
        {run.error_code && <RunError code={run.error_code} />}
      </div>
      {run.state === "failed" && (
        <Link
          href={`/failures/${run.id}`}
          className="text-accent mt-1 inline-block text-sm underline"
        >
          Failure, review and continuing it
        </Link>
      )}
      <RunLink id={run.recovers_run_id}>Continues</RunLink>
      <RunLink id={run.recovered_by_run_id}>Continued in</RunLink>
      <dl className="mt-3 grid gap-x-8 gap-y-2 text-sm sm:grid-cols-2 lg:grid-cols-3">
        {facts.map(([name, value]) => (
          <div key={name}>
            <dt className="text-muted">{name}</dt>
            <dd className="[overflow-wrap:anywhere]">{value}</dd>
          </div>
        ))}
      </dl>
    </section>
  );
}

function Actions({ run, reload }: { run: RunWithInput; reload: () => void }) {
  const canRun = useCan("operator");
  const [confirming, setConfirming] = useState(false);
  const [state, setState] = useState<"idle" | "sending" | ApiError>("idle");
  const cancel = async () => {
    setState("sending");
    try {
      await cancelRun(run.id);
      setState("idle");
      setConfirming(false);
    } catch (error) {
      setState(asApiError(error));
    }
    reload();
  };
  return (
    <div className="flex flex-wrap gap-2">
      {isActive(run) && canRun && (
        <button
          type="button"
          className={BUTTON}
          onClick={() => {
            setState("idle");
            setConfirming(true);
          }}
        >
          <Ban aria-hidden className="size-4" />
          Cancel execution
        </button>
      )}
      {!run.emptied_at && (
        <RunButton
          workflowId={run.workflow_id}
          label="Run again"
          version={run.workflow_version}
          input={run.input}
          icon={<Play aria-hidden className="size-4" />}
        />
      )}
      {run.finished_at && !run.emptied_at && <EmptyRun id={run.id} reload={reload} />}
      <Link href={`/workflows/${run.workflow_id}`} className={BUTTON}>
        Open the workflow
      </Link>
      {confirming && (
        <Dialog
          title="Cancel this execution?"
          onClose={() => setConfirming(false)}
          locked={state === "sending"}
        >
          <p>
            No further steps are started. What a step has already done outside FlowForge can&apos;t
            be undone.
          </p>
          {state instanceof ApiError && (
            <p role="alert" className="border-bad border-l-2 pl-3">
              {state.code === "run_finished"
                ? "It has ended already."
                : state.code === "forbidden"
                  ? FORBIDDEN
                  : "The API didn't confirm it. Trying again is safe."}
            </p>
          )}
          <div className="flex gap-3">
            <button
              type="button"
              className={PRIMARY}
              disabled={state === "sending"}
              onClick={() => void cancel()}
            >
              Yes, cancel it
            </button>
            <button type="button" className={BUTTON} onClick={() => setConfirming(false)}>
              Close
            </button>
          </div>
        </Dialog>
      )}
    </div>
  );
}

function RunLink({ id, children }: { id: string | null; children: string }) {
  if (!id) return null;
  return (
    <p className="mt-1 text-sm">
      {children}{" "}
      <Link
        href={`/executions/${id}`}
        className="text-accent font-mono text-xs break-all underline"
      >
        {id}
      </Link>
    </p>
  );
}

const MAX_INPUT_CHARACTERS = 16 * 1024;

function InputText({ input }: { input: Record<string, unknown> }) {
  const text = JSON.stringify(input, null, 2);
  return (
    <>
      <Code label="Input of the execution">{text.slice(0, MAX_INPUT_CHARACTERS)}</Code>
      {text.length > MAX_INPUT_CHARACTERS && (
        <p className="text-muted text-sm">Only the beginning is shown.</p>
      )}
    </>
  );
}

function Steps({ id, active }: { id: string; active: boolean }) {
  const pages = usePages();
  return (
    <section aria-labelledby="steps" className="grid gap-3">
      <div>
        <h2 id="steps">Steps</h2>
        <p className="text-muted mt-1 text-sm">
          Sorted by their IDs. The events below show the order of execution.
        </p>
      </div>
      <StepsPage key={pages.cursor} id={id} active={active} pages={pages} />
    </section>
  );
}

type PageProps = {
  id: string;
  active: boolean;
  pages: ReturnType<typeof usePages>;
};

function StepsPage({ id, active, pages }: PageProps) {
  const { cursor } = pages;
  // When the run ends, the other function makes it load the final state once more.
  const polled = usePolling(
    useCallback(() => getSteps(id, cursor), [id, cursor]),
    active ? soon : never,
  );
  return (
    <LoadState polled={polled} what="The steps">
      {({ items, next_cursor }) => (
        <>
          <ul className="border-line bg-surface divide-line divide-y rounded-lg border">
            {items.map((step) => (
              <StepRow key={step.node_id} id={id} step={step} />
            ))}
          </ul>
          <Pager pages={pages} next={next_cursor} label="Pages of steps" />
        </>
      )}
    </LoadState>
  );
}

const EVENTS: Record<string, string> = {
  run_created: "Execution created",
  run_started: "Execution started",
  run_recovered: "Execution completed after a restart",
  run_cancelled: "Execution cancelled",
  run_expired: "Execution ended at its deadline",
  step_started: "started",
  step_succeeded: "succeeded",
  step_failed: "failed",
  step_retry_scheduled: "failed, and waits for a retry",
  step_retry_due: "waited long enough and is ready again",
  step_lost: "was lost, because its worker stopped",
};

function describeEvent({ type, node_id, attempt }: RunEvent): string {
  const words = EVENTS[type] ?? type;
  if (!node_id) return words;
  return `${node_id}: ${words}${attempt && attempt > 1 ? `, attempt ${attempt}` : ""}`;
}

function Events({ id, active }: { id: string; active: boolean }) {
  const pages = usePages();
  return (
    <section aria-labelledby="events" className="grid gap-3">
      <h2 id="events">Events</h2>
      <EventsPage key={pages.cursor} id={id} active={active} pages={pages} />
    </section>
  );
}

function EventsPage({ id, active, pages }: PageProps) {
  const { cursor } = pages;
  const polled = usePolling(
    useCallback(() => getEvents(id, cursor), [id, cursor]),
    active ? soon : never,
  );
  return (
    <LoadState polled={polled} what="The events">
      {({ items, next_cursor }) => (
        <>
          <ol className="border-line ml-1 border-l text-sm">
            {items.map((event) => (
              <li key={event.sequence} className="relative flex flex-wrap gap-x-4 py-1 pl-4">
                <span
                  aria-hidden
                  className="bg-muted absolute top-2.5 -left-[3px] size-1.5 rounded-full"
                />
                <time
                  dateTime={event.occurred_at}
                  className="text-muted font-mono text-xs leading-5"
                >
                  {formatTime(event.occurred_at)}
                </time>
                <span className="[overflow-wrap:anywhere]">{describeEvent(event)}</span>
              </li>
            ))}
          </ol>
          <Pager pages={pages} next={next_cursor} label="Pages of the events" />
        </>
      )}
    </LoadState>
  );
}
