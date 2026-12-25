"use client";

import { ChevronDown, ChevronRight } from "lucide-react";
import Link from "next/link";
import { useCallback, useId, useState } from "react";
import { OUTCOMES, RunError, StepError } from "@/components/failure-text";
import { LoadState } from "@/components/load-state";
import { Pager, usePages } from "@/components/pager";
import { Chain, Recovery } from "@/components/recovery";
import { describeCounts, RunStateLabel } from "@/components/run-state";
import {
  getEvents,
  getRun,
  getStep,
  getSteps,
  type Preview,
  type Run,
  type RunEvent,
  type Step,
} from "@/lib/api";
import { formatBytes, formatDate, formatDuration, formatTime, plural } from "@/lib/format";
import { usePolling } from "@/lib/polling";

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
            <section aria-labelledby="input" className="grid gap-3">
              <h2 id="input">Input</h2>
              <InputText input={run.input} />
            </section>
            <Steps id={id} active={isActive(run)} />
            {run.state === "cancelled" && (
              <Recovery id={id} title={`${run.workflow_name}, version ${run.workflow_version}`}>
                Somebody cancelled it.
              </Recovery>
            )}
            {(run.recovers_run_id || run.recovered_by_run_id) && <Chain id={id} />}
            <Timeline id={id} active={isActive(run)} />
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

function Code({ label, children }: { label: string; children: string }) {
  return (
    <pre
      tabIndex={0}
      aria-label={label}
      className="border-line bg-canvas max-h-72 overflow-auto rounded-md border p-3 font-mono text-xs whitespace-pre-wrap [overflow-wrap:anywhere]"
    >
      {children}
    </pre>
  );
}

function Steps({ id, active }: { id: string; active: boolean }) {
  const pages = usePages();
  return (
    <section aria-labelledby="steps" className="grid gap-3">
      <div>
        <h2 id="steps">Steps</h2>
        <p className="text-muted mt-1 text-sm">
          Sorted by their IDs. The timeline below shows the order of execution.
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

function StepRow({ id, step }: { id: string; step: Step }) {
  const [open, setOpen] = useState(false);
  const details = useId();
  const last = step.last_attempt;
  const Chevron = open ? ChevronDown : ChevronRight;
  return (
    <li className="p-4">
      <button
        type="button"
        aria-expanded={open}
        aria-controls={open ? details : undefined}
        onClick={() => setOpen(!open)}
        className="flex w-full flex-wrap items-center gap-x-4 gap-y-1 text-left"
      >
        <Chevron aria-hidden className="text-muted size-4 shrink-0" />
        <span className="min-w-0 flex-1 basis-40">
          <span className="font-semibold [overflow-wrap:anywhere]">{step.name}</span>{" "}
          <span className="text-muted block font-mono text-xs">{step.type}</span>
        </span>
        <span className="w-28">
          <RunStateLabel state={step.state} />
        </span>
        <span className="text-muted w-24 text-sm">{plural(step.attempt, "attempt")}</span>
        <span className="text-muted w-20 text-sm">
          {last?.finished_at ? formatDuration(last.started_at, last.finished_at) : "–"}
        </span>
      </button>
      {step.state === "skipped" && (
        <p className="text-muted mt-2 text-sm">The execution took a different path.</p>
      )}
      {step.reused_from_run_id && (
        <p className="text-muted mt-2 text-sm">
          Not executed here. Its result comes from{" "}
          <Link
            href={`/executions/${step.reused_from_run_id}`}
            className="text-accent font-mono text-xs underline"
          >
            {step.reused_from_run_id.slice(0, 8)}
          </Link>{" "}
          and may be out of date.
        </p>
      )}
      {step.retry_at && (
        <p className="mt-2 text-sm">
          The last attempt failed. The next one is due at{" "}
          <time dateTime={step.retry_at}>{formatDate(step.retry_at)}</time>.
        </p>
      )}
      {last?.error && <StepError error={last.error} reason={last.reason} />}
      {open && (
        <div id={details} className="mt-4">
          {/* A change of the step loads its data again. */}
          <StepData key={`${step.state} ${step.attempt}`} id={id} node={step.node_id} />
        </div>
      )}
    </li>
  );
}

function StepData({ id, node }: { id: string; node: string }) {
  const polled = usePolling(
    useCallback(() => getStep(id, node), [id, node]),
    never,
  );
  return (
    <LoadState polled={polled} what="The data of this step">
      {(step) => (
        <div className="grid gap-5">
          <div className="grid gap-5 lg:grid-cols-2">
            <div className="grid min-w-0 content-start gap-2">
              <h3 className="text-sm font-semibold">Input</h3>
              {step.inputs.length === 0 && (
                <p className="text-muted text-sm">Nothing arrived from another step.</p>
              )}
              {step.inputs.map((input, index) => (
                <Data
                  key={index}
                  preview={input}
                  title={`From ${input.source}${input.source_port === "main" ? "" : `, output ${input.source_port}`}`}
                />
              ))}
              {step.input_count > step.inputs.length && (
                <p className="text-muted text-sm">
                  The first {step.inputs.length} of {plural(step.input_count, "input")}.
                </p>
              )}
            </div>
            <div className="grid min-w-0 content-start gap-2">
              <h3 className="text-sm font-semibold">Output</h3>
              {step.outputs.length === 0 && <p className="text-muted text-sm">No output.</p>}
              {step.outputs.map((output) => (
                <Data key={output.port} preview={output} title={`Output ${output.port}`} />
              ))}
            </div>
          </div>
          {step.attempts.length > 0 && (
            <div>
              <h3 className="text-sm font-semibold">Attempts, newest first</h3>
              <ul className="mt-1 grid gap-1 text-sm">
                {step.attempts.map((attempt) => (
                  <li key={attempt.attempt}>
                    {attempt.attempt}: {OUTCOMES[attempt.outcome ?? "running"]},{" "}
                    <span className="text-muted">
                      started {formatTime(attempt.started_at)}
                      {attempt.error && `. ${attempt.error.message}`}
                    </span>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      )}
    </LoadState>
  );
}

function readable(preview: Preview): string {
  if (!preview.is_complete) return preview.text;
  try {
    return JSON.stringify(JSON.parse(preview.text), null, 2);
  } catch {
    return preview.text;
  }
}

function Data({ preview, title }: { preview: Preview; title: string }) {
  return (
    <div>
      <p className="text-muted mb-1 text-xs [overflow-wrap:anywhere]">
        {title} · {formatBytes(preview.size_bytes)}
        {!preview.is_complete && " · Only the beginning is shown"}
      </p>
      <Code label={title}>{readable(preview)}</Code>
    </div>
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

function Timeline({ id, active }: { id: string; active: boolean }) {
  const pages = usePages();
  return (
    <section aria-labelledby="timeline" className="grid gap-3">
      <h2 id="timeline">Timeline</h2>
      <TimelinePage key={pages.cursor} id={id} active={active} pages={pages} />
    </section>
  );
}

function TimelinePage({ id, active, pages }: PageProps) {
  const { cursor } = pages;
  const polled = usePolling(
    useCallback(() => getEvents(id, cursor), [id, cursor]),
    active ? soon : never,
  );
  return (
    <LoadState polled={polled} what="The timeline">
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
          <Pager pages={pages} next={next_cursor} label="Pages of the timeline" />
        </>
      )}
    </LoadState>
  );
}
