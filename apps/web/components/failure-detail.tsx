"use client";

import { FORBIDDEN } from "@/lib/explain";
import { useCan } from "@/lib/session";
import { NeedsRole } from "@/components/needs-role";
import Link from "next/link";
import { useCallback, useId, useState, type FormEvent } from "react";
import {
  OUTCOMES,
  REVIEWS,
  ReviewLabel,
  RunError,
  StepError,
  WhatHappened,
} from "@/components/failure-text";
import { Chain, Recovery } from "@/components/recovery";
import { LoadState } from "@/components/load-state";
import { Pager, usePages } from "@/components/pager";
import {
  ApiError,
  getAttempts,
  getFailure,
  REVIEW_STATUSES,
  saveReview,
  type FailedStep,
  type Failure,
  type Review,
  type ReviewStatus,
} from "@/lib/api";
import { formatDate, formatDuration, plural } from "@/lib/format";
import { usePolling } from "@/lib/polling";

const rarely = () => 15_000;
const never = () => null;
const LINK = "text-accent text-sm underline";
const BUTTON =
  "border-line bg-surface hover:bg-canvas rounded-md border px-3 py-1.5 text-sm font-medium disabled:opacity-60";

export function FailureDetail({ id }: { id: string }) {
  const polled = usePolling(
    useCallback(() => getFailure(id), [id]),
    rarely,
  );
  // What was saved here counts until something newer than the last answer arrives.
  const [written, setWritten] = useState<{ review: Review; after?: Failure }>();
  if (!polled.data && (polled.error?.status === 404 || polled.error?.status === 422)) {
    return (
      <div>
        <h1>There is no failed execution with this ID</h1>
        <BackLink />
      </div>
    );
  }
  return (
    <>
      <div>
        <BackLink />
        <h1 className="mt-2">{polled.data?.workflow_name ?? "Failure"}</h1>
      </div>
      <LoadState polled={polled} what="This failure">
        {(failure) => (
          <>
            <Summary failure={failure} />
            <Steps failure={failure} />
            <Recovery
              id={id}
              title={`${failure.workflow_name}, version ${failure.workflow_version}`}
            >
              <WhatHappened failure={failure} />
            </Recovery>
            {(failure.recovers_run_id || failure.recovered_by_run_id) && <Chain id={id} />}
            <ReviewForm
              id={id}
              saved={written?.after === failure ? written.review : failure.review}
              onSaved={(review) => {
                setWritten({ review, after: failure });
                polled.refresh();
              }}
            />
          </>
        )}
      </LoadState>
    </>
  );
}

function BackLink() {
  return (
    <Link href="/failures" className={LINK}>
      All failures
    </Link>
  );
}

function Summary({ failure }: { failure: Failure }) {
  const facts = [
    ["Execution ID", failure.run_id],
    ["Version", String(failure.workflow_version)],
    ["Failed", formatDate(failure.failed_at)],
  ];
  return (
    <section aria-label="Summary" className="bg-surface border-line rounded-lg border p-4">
      {failure.error_code && <RunError code={failure.error_code} />}
      <dl className="grid gap-x-8 gap-y-2 text-sm sm:grid-cols-2 lg:grid-cols-3">
        {facts.map(([name, value]) => (
          <div key={name}>
            <dt className="text-muted">{name}</dt>
            <dd className="[overflow-wrap:anywhere]">{value}</dd>
          </div>
        ))}
      </dl>
      <p className="mt-3 flex flex-wrap gap-x-6 gap-y-1">
        <Link href={`/executions/${failure.run_id}`} className={LINK}>
          Execution with its data and timeline
        </Link>
        <Link href={`/failures?workflow_id=${failure.workflow_id}`} className={LINK}>
          All failures of this workflow
        </Link>
      </p>
    </section>
  );
}

function Steps({ failure }: { failure: Failure }) {
  const { failed_steps, failed_step_count } = failure;
  return (
    <section aria-labelledby="steps" className="grid gap-3">
      <div>
        <h2 id="steps">Failed steps</h2>
        <p className="text-muted mt-1 text-sm">
          {failed_step_count === 0
            ? "No step failed."
            : failed_step_count > failed_steps.length
              ? `The first ${failed_steps.length} of ${failed_step_count}.`
              : "The one that failed first is the first one here."}
        </p>
      </div>
      {failed_steps.length > 0 && (
        <ul className="border-line bg-surface divide-line divide-y rounded-lg border">
          {failed_steps.map((step) => (
            <StepRow key={step.node_id} id={failure.run_id} step={step} />
          ))}
        </ul>
      )}
    </section>
  );
}

function StepRow({ id, step }: { id: string; step: FailedStep }) {
  const [open, setOpen] = useState(false);
  const attempts = useId();
  const parts = [
    step.retries > 0 && (step.retries === 1 ? "1 retry" : `${step.retries} retries`),
    step.lost_attempts > 0 && `${step.lost_attempts} lost`,
  ].filter(Boolean);
  return (
    <li className="p-4">
      <p className="font-semibold [overflow-wrap:anywhere]">{step.name}</p>
      <p className="text-muted font-mono text-xs [overflow-wrap:anywhere]">
        {step.node_id} · {step.type}
      </p>
      <StepError error={step.error} reason={step.reason} />
      <p className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-1 text-sm">
        <span>
          {plural(step.attempts, "attempt")}
          {parts.length > 0 && `, with ${parts.join(" and ")}`}
        </span>
        <button
          type="button"
          aria-expanded={open}
          aria-controls={open ? attempts : undefined}
          aria-label={`${open ? "Hide" : "Show"} the attempts of ${step.name}`}
          onClick={() => setOpen(!open)}
          className={LINK}
        >
          {open ? "Hide the attempts" : "Show the attempts"}
        </button>
      </p>
      {open && (
        <div id={attempts} className="mt-3 grid gap-3">
          <Attempts id={id} node={step.node_id} />
        </div>
      )}
    </li>
  );
}

function Attempts({ id, node }: { id: string; node: string }) {
  const pages = usePages();
  return <AttemptPage key={pages.cursor} id={id} node={node} pages={pages} />;
}

type AttemptProps = {
  id: string;
  node: string;
  pages: ReturnType<typeof usePages>;
};

function AttemptPage({ id, node, pages }: AttemptProps) {
  const { cursor } = pages;
  const polled = usePolling(
    useCallback(() => getAttempts(id, node, cursor), [id, node, cursor]),
    never,
  );
  return (
    <LoadState polled={polled} what="The attempts">
      {({ items, next_cursor }) => (
        <>
          <ul aria-label="Attempts, newest first" className="grid gap-2 text-sm">
            {items.map((attempt) => (
              <li key={attempt.attempt} className="[overflow-wrap:anywhere]">
                {attempt.attempt}: {OUTCOMES[attempt.outcome ?? "running"]}
                <span className="text-muted">
                  , started {formatDate(attempt.started_at)}
                  {attempt.finished_at &&
                    `, took ${formatDuration(attempt.started_at, attempt.finished_at)}`}
                </span>
                {attempt.error && (
                  <span className="text-muted block">
                    {attempt.error.message}{" "}
                    <span className="font-mono text-xs">
                      {attempt.error.code}
                      {attempt.error.reference && ` ${attempt.error.reference}`}
                    </span>
                  </span>
                )}
              </li>
            ))}
          </ul>
          <Pager pages={pages} next={next_cursor} label="Pages of attempts" />
        </>
      )}
    </LoadState>
  );
}

type FormProps = {
  id: string;
  saved: Review;
  onSaved: (review: Review) => void;
};

/** Shows what is saved, until someone begins to change it here. */
function ReviewForm({ id, saved, onSaved }: FormProps) {
  const [draft, setDraft] = useState<{
    status: ReviewStatus;
    note: string;
    of: string | null;
  }>();
  const [state, setState] = useState<"idle" | "saving" | "saved" | ApiError>("idle");
  const status = useId();
  const note = useId();
  const shown = draft ?? saved;
  const may = useCan("operator");
  const change = (part: Partial<Review>) => {
    setDraft({ of: saved.updated_at, ...shown, ...part });
    setState("idle");
  };
  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setState("saving");
    try {
      onSaved(await saveReview(id, shown.status, shown.status === "open" ? "" : shown.note));
      setDraft(undefined);
      setState("saved");
    } catch (error) {
      setState(error instanceof ApiError ? error : new ApiError("unexpected", String(error)));
    }
  };
  return (
    <section aria-labelledby="review" className="grid gap-3">
      <div>
        <h2 id="review">Review</h2>
        <p className="text-muted mt-1 text-sm">For people only: it never changes the execution.</p>
      </div>
      <p className="flex flex-wrap items-center gap-x-3 text-sm">
        <ReviewLabel status={saved.status} />
        <span className="text-muted">
          {saved.updated_at ? `Last changed ${formatDate(saved.updated_at)}` : "Not reviewed yet"}
        </span>
      </p>
      {!may && saved.note && <p className="text-sm [overflow-wrap:anywhere]">{saved.note}</p>}
      <NeedsRole role="operator" what="Reviewing a failure">
        <form
          onSubmit={(event) => void submit(event)}
          className="bg-surface border-line grid gap-4 rounded-lg border p-4 text-sm"
        >
          {draft && draft.of !== saved.updated_at && (
            <p role="alert" className="border-wait border-l-2 pl-3">
              Somebody else has changed this review meanwhile: {REVIEWS[saved.status].word}.{" "}
              {saved.note && `“${saved.note}” `}
              Saving yours replaces it.
            </p>
          )}
          <div className="grid justify-items-start gap-1">
            <label htmlFor={status} className="font-medium">
              Status
            </label>
            <select
              id={status}
              value={shown.status}
              disabled={state === "saving"}
              onChange={(event) => change({ status: event.target.value as ReviewStatus })}
              className="border-line bg-canvas rounded-md border px-2 py-1.5"
            >
              {REVIEW_STATUSES.map((value) => (
                <option key={value} value={value}>
                  {REVIEWS[value].word}
                </option>
              ))}
            </select>
            <p className="text-muted">{REVIEWS[shown.status].meaning}</p>
          </div>
          {shown.status === "open" ? (
            saved.status !== "open" && <p>Saving this removes the review with its note.</p>
          ) : (
            <div className="grid gap-1">
              <label htmlFor={note} className="font-medium">
                Note
              </label>
              <textarea
                id={note}
                rows={4}
                maxLength={2000}
                value={shown.note}
                disabled={state === "saving"}
                aria-describedby={`${note}-hint`}
                onChange={(event) => change({ note: event.target.value })}
                className="border-line bg-canvas w-full rounded-md border px-2 py-1.5"
              />
              <p id={`${note}-hint`} className="text-muted">
                At most 2,000 characters, readable for everybody. Don&apos;t put passwords in it.
              </p>
            </div>
          )}
          <div className="flex flex-wrap items-center gap-3">
            <button type="submit" disabled={!draft || state === "saving"} className={BUTTON}>
              {state === "saving" ? "Saving" : "Save the review"}
            </button>
            <p role="status">{state === "saved" && "The review is saved."}</p>
          </div>
          {state instanceof ApiError && (
            <p role="alert" className="border-bad border-l-2 pl-3">
              {state.code === "forbidden"
                ? FORBIDDEN
                : state.status && state.status < 500
                  ? "The API refused this review. Nothing was changed."
                  : "The API didn't confirm it, so it isn't certain whether the review was saved. Saving again is safe."}
            </p>
          )}
        </form>
      </NeedsRole>
    </section>
  );
}
