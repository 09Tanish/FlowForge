"use client";

import { FORBIDDEN } from "@/lib/explain";
import { NeedsRole } from "@/components/needs-role";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useId, useRef, useState, type ReactNode } from "react";
import { UnknownOutcome } from "@/components/failure-text";
import { LoadState } from "@/components/load-state";
import { Pager, usePages } from "@/components/pager";
import { describeCounts, RunStateLabel } from "@/components/run-state";
import {
  ApiError,
  getChain,
  getRecovery,
  recoverRun,
  type Page,
  type PlannedStep,
  type Recovery as Plan,
  type Run,
} from "@/lib/api";
import { formatDate, formatDuration, plural } from "@/lib/format";
import { usePolling } from "@/lib/polling";

const rarely = () => 15_000;
const LINK = "text-accent underline";
const BUTTON =
  "border-line bg-surface hover:bg-canvas rounded-md border px-3 py-1.5 text-sm font-medium disabled:opacity-60";

/** Why a run can't be continued, by the error code of the API. */
const OBSTACLES: Record<string, string> = {
  retries_not_enabled: "Continuing executions is switched off in this installation.",
  workers_outdated: "Some workers are too old for it. Update them first.",
  workflow_archived: "The workflow is archived.",
  version_not_runnable: "This release of FlowForge can't execute this version of the workflow.",
  forbidden: FORBIDDEN,
  run_emptied: "An administrator removed the data of this execution.",
  run_not_recoverable: "What is saved of this execution is incomplete, so it can't be continued.",
};
const obstacle = (code: string) => OBSTACLES[code] ?? `The API refused it: ${code}.`;

type Props = {
  id: string;
  /** The workflow and its version. */
  title: string;
  /** Why the run ended. */
  children: ReactNode;
};

/** For a run that failed or was cancelled: what a new run would take over, and the way to start it. */
export function Recovery({ id, title, children }: Props) {
  const polled = usePolling(
    useCallback(() => getRecovery(id), [id]),
    rarely,
  );
  return (
    <section aria-labelledby="recovery" className="grid gap-3">
      <div>
        <h2 id="recovery">Continue in a new run</h2>
        <p className="text-muted mt-1 text-sm">
          A new execution takes over what succeeded, and executes the rest. This one stays as it is.
        </p>
      </div>
      <LoadState polled={polled} what="What would be continued">
        {(plan) => (
          <div className="bg-surface border-line grid gap-4 rounded-lg border p-4 text-sm">
            {plan.recovered_by_run_id ? (
              <p>
                It is continued already, in{" "}
                <Link
                  href={`/executions/${plan.recovered_by_run_id}`}
                  className={`${LINK} font-mono text-xs break-all`}
                >
                  {plan.recovered_by_run_id}
                </Link>
                . Each execution can be continued once. If that one ends without success, continue
                it there.
              </p>
            ) : (
              plan.obstacle && (
                <p role="status" className="border-wait border-l-2 pl-3">
                  Not possible at the moment. {obstacle(plan.obstacle)}
                </p>
              )
            )}
            <PlannedSteps plan={plan} />
            {!plan.recovered_by_run_id && (
              <NeedsRole role="operator" what="Continuing an execution">
                <Confirmation id={id} title={title} plan={plan} reload={polled.refresh}>
                  {children}
                </Confirmation>
              </NeedsRole>
            )}
          </div>
        )}
      </LoadState>
    </section>
  );
}

function PlannedSteps({ plan }: { plan: Plan }) {
  if (plan.reused_step_count === null) return null;
  return (
    <dl className="grid gap-4 sm:grid-cols-3">
      <Group
        state="reused"
        count={plan.reused_step_count}
        steps={plan.reused_steps}
        meaning="Succeeded. Their results are used again, and they aren't executed."
      />
      <Group
        state="skipped"
        count={plan.skipped_step_count ?? 0}
        steps={plan.skipped_steps}
        meaning="The execution took a different path. That stays so."
      />
      <Group
        state="pending"
        count={plan.repeated_step_count ?? 0}
        steps={plan.repeated_steps}
        meaning="Executed, with all of their attempts."
      />
    </dl>
  );
}

type GroupProps = {
  state: "reused" | "skipped" | "pending";
  count: number;
  steps: PlannedStep[];
  meaning: string;
};

function Group({ state, count, steps, meaning }: GroupProps) {
  return (
    <div className="min-w-0">
      <dt className="flex flex-wrap items-center gap-x-2">
        <RunStateLabel state={state} />
        <span>{plural(count, "step")}</span>
      </dt>
      <dd className="text-muted mt-1">
        {meaning}
        {steps.length > 0 && (
          <span className="text-ink mt-1 block max-h-40 overflow-y-auto [overflow-wrap:anywhere]">
            {steps.map((step) => step.name).join(", ")}
            {count > steps.length && ` and ${(count - steps.length).toLocaleString("en-GB")} more`}
          </span>
        )}
      </dd>
    </div>
  );
}

type ConfirmationProps = Props & { plan: Plan; reload: () => void };

/** A button and its dialog. The browser keeps the focus inside, and Escape closes it. */
function Confirmation({ id, title, plan, reload, children }: ConfirmationProps) {
  const router = useRouter();
  const dialog = useRef<HTMLDialogElement>(null);
  const [confirmed, setConfirmed] = useState<string[]>([]);
  const [state, setState] = useState<"idle" | "sending" | ApiError>("idle");
  const heading = useId();
  const { doubtful_steps: doubtful } = plan;
  // Something may have changed since a box was ticked, so only what is still asked for counts.
  const confirm = doubtful.map((step) => step.node_id).filter((node) => confirmed.includes(node));
  const ready = plan.possible && confirm.length === doubtful.length;
  const sending = state === "sending";
  const start = async () => {
    setState("sending");
    try {
      const run = await recoverRun(id, confirm);
      router.push(`/executions/${run.id}`); // Still sending until the new page is there.
    } catch (error) {
      setState(error instanceof ApiError ? error : new ApiError("unexpected", String(error)));
      reload();
    }
  };
  return (
    <div>
      <button
        type="button"
        disabled={!plan.possible}
        onClick={() => {
          setConfirmed([]);
          setState("idle");
          dialog.current?.showModal();
        }}
        className={BUTTON}
      >
        Continue in a new run
      </button>
      <dialog
        ref={dialog}
        aria-labelledby={heading}
        // While it is being sent, closing it would hide the answer.
        onCancel={(event) => sending && event.preventDefault()}
        className="bg-surface text-ink border-line m-auto w-full max-w-2xl rounded-lg border p-5 backdrop:bg-black/50"
      >
        <div className="grid gap-4 text-sm">
          <h2 id={heading}>Continue this execution in a new run?</h2>
          <dl className="grid gap-x-8 gap-y-2 sm:grid-cols-2">
            <Fact name="Workflow">{title}</Fact>
            <Fact name={plan.state === "failed" ? "Failed" : "Cancelled"}>
              {plan.finished_at && formatDate(plan.finished_at)}
              {plan.started_at &&
                plan.finished_at &&
                `, after ${formatDuration(plan.started_at, plan.finished_at)}`}
            </Fact>
            <Fact name="Why it ended">{children}</Fact>
          </dl>
          <PlannedSteps plan={plan} />
          <p>
            The new execution has the same version and input, and its deadline begins anew. Results
            that are reused may be out of date by now, such as prices, times or access tokens.
          </p>
          {doubtful.length > 0 && (
            <fieldset className="border-wait grid gap-3 border-l-2 pl-3">
              <legend className="float-left mb-1 w-full font-semibold">
                {doubtful.length === 1
                  ? "One step needs your decision"
                  : `${doubtful.length} steps need your decision`}
              </legend>
              <p className="clear-both">
                Nobody knows whether this already had its effect, for example whether an order was
                sent. Find out first. If it did happen, don&apos;t continue: the step would do it
                again, and its result is missing here.
              </p>
              {doubtful.map((step) => (
                <label key={step.node_id} className="flex items-start gap-2">
                  <input
                    type="checkbox"
                    checked={confirmed.includes(step.node_id)}
                    disabled={sending}
                    onChange={(event) =>
                      setConfirmed((all) =>
                        event.target.checked
                          ? [...all, step.node_id]
                          : all.filter((node) => node !== step.node_id),
                      )
                    }
                    className="mt-1 size-4 shrink-0"
                  />
                  <span className="min-w-0 [overflow-wrap:anywhere]">
                    Execute <span className="font-semibold">{step.name}</span> again, although it
                    may have happened already
                    <span className="mt-0.5 flex flex-wrap items-center gap-x-2">
                      <UnknownOutcome />
                      <span className="text-muted">
                        {step.cause === "failed"
                          ? "It ended with an error that leaves this open."
                          : "The execution ended while it was in progress."}{" "}
                        <span className="font-mono text-xs">{step.node_id}</span>
                      </span>
                    </span>
                  </span>
                </label>
              ))}
            </fieldset>
          )}
          {!plan.possible && plan.obstacle && (
            <p role="alert" className="border-wait border-l-2 pl-3">
              Not possible at the moment. {obstacle(plan.obstacle)}
            </p>
          )}
          {state instanceof ApiError && (
            <p role="alert" className="border-bad border-l-2 pl-3">
              {describeProblem(state)}
            </p>
          )}
          <div className="flex flex-wrap gap-3">
            <button
              type="button"
              disabled={!ready || sending}
              onClick={() => void start()}
              className="bg-accent text-surface rounded-md px-3 py-1.5 text-sm font-medium disabled:opacity-60"
            >
              {sending ? "Starting" : "Start the new run"}
            </button>
            <button
              type="button"
              disabled={sending}
              onClick={() => dialog.current?.close()}
              className={BUTTON}
            >
              Close
            </button>
            <p role="status" className="sr-only">
              {sending && "The new run is being created."}
            </p>
          </div>
        </div>
      </dialog>
    </div>
  );
}

function describeProblem(error: ApiError): string {
  if (!error.status || error.status >= 500 || error.status < 400) {
    return "The API didn't confirm it, so it isn't certain whether the new run exists. Trying again is safe: each execution is continued only once.";
  }
  if (error.code === "confirmation_required") {
    return "Nothing was started, because another step needs your decision.";
  }
  return `Nothing was started. ${obstacle(error.code ?? `HTTP ${error.status}`)}`;
}

function Fact({ name, children }: { name: string; children: ReactNode }) {
  return (
    <div className="min-w-0 last:sm:col-span-2">
      <dt className="text-muted">{name}</dt>
      <dd className="[overflow-wrap:anywhere]">{children}</dd>
    </div>
  );
}

const isActive = (run: Run) => run.state === "pending" || run.state === "running";
const soonIfActive = (page: Page<Run>) => (page.items.some(isActive) ? 3_000 : 15_000);

/** All executions that continue each other. Nothing if there is only this one. */
export function Chain({ id }: { id: string }) {
  const pages = usePages();
  return <ChainPage key={pages.cursor} id={id} pages={pages} />;
}

function ChainPage({ id, pages }: { id: string; pages: ReturnType<typeof usePages> }) {
  const { cursor } = pages;
  const polled = usePolling(
    useCallback(() => getChain(id, cursor), [id, cursor]),
    soonIfActive,
  );
  if (polled.data && polled.data.items.length < 2 && pages.number === 1) return null;
  return (
    <section aria-labelledby="chain" className="grid gap-3">
      <div>
        <h2 id="chain">Executions that continue each other</h2>
        <p className="text-muted mt-1 text-sm">The latest first.</p>
      </div>
      <LoadState polled={polled} what="The other executions">
        {({ items, next_cursor }) => (
          <>
            <ol className="border-line bg-surface divide-line divide-y rounded-lg border text-sm">
              {items.map((run) => (
                <li key={run.id} className="flex flex-wrap items-center gap-x-4 gap-y-1 p-3">
                  <Link
                    href={`/executions/${run.id}`}
                    title={run.id}
                    aria-current={run.id === id ? "true" : undefined}
                    className={`${LINK} font-mono`}
                  >
                    {run.id.slice(0, 8)}
                  </Link>
                  <RunStateLabel state={run.state} />
                  <span className="text-muted">{formatDate(run.created_at)}</span>
                  <span className="text-muted">{describeCounts(run.step_counts)}</span>
                  {run.id === id && <span className="font-medium">Shown here</span>}
                  {!run.recovers_run_id && <span className="text-muted">The original</span>}
                </li>
              ))}
            </ol>
            <Pager pages={pages} next={next_cursor} label="Pages of these executions" />
          </>
        )}
      </LoadState>
    </section>
  );
}
