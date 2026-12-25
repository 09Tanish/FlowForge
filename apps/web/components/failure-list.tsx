"use client";

import { CircleCheck, SearchX } from "lucide-react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useCallback, useId } from "react";
import { EmptyState } from "@/components/empty-state";
import { CODES, REASON_NAMES, REVIEWS, ReviewLabel } from "@/components/failure-text";
import { LoadState } from "@/components/load-state";
import { Pager, usePages } from "@/components/pager";
import { Cell, Table } from "@/components/table";
import { getFailures, REVIEW_STATUSES, type Failure } from "@/lib/api";
import { formatDate, plural } from "@/lib/format";
import { usePolling } from "@/lib/polling";

const rarely = () => 15_000;
const NAMES = ["review", "reason", "code", "workflow_id"] as const;

const LINK = "text-accent text-sm underline";

export function FailureList() {
  const address = useSearchParams();
  const wanted = NAMES.flatMap((name) => {
    const value = address.get(name);
    return value ? [[name, value]] : [];
  });
  const filter = new URLSearchParams(wanted);
  const change = (name: string, value: string) => {
    const next = new URLSearchParams(filter);
    if (value) next.set(name, value);
    else next.delete(name);
    // Next.js notices this, and gives the new address to useSearchParams().
    window.history.replaceState(null, "", `/failures${next.size ? `?${next}` : ""}`);
  };
  const workflow = filter.get("workflow_id");
  return (
    <>
      <search aria-label="Filters" className="flex flex-wrap items-end gap-4">
        <Choice
          label="Review"
          value={filter.get("review")}
          options={REVIEW_STATUSES.map((status) => [status, REVIEWS[status].word])}
          onChange={(value) => change("review", value)}
        />
        <Choice
          label="Not tried again because"
          value={filter.get("reason")}
          options={Object.entries(REASON_NAMES)}
          onChange={(value) => change("reason", value)}
        />
        <Choice
          label="Error code"
          value={filter.get("code")}
          options={CODES.map((code) => [code, code])}
          onChange={(value) => change("code", value)}
        />
        {workflow && (
          <p className="text-sm">
            Only the workflow <span className="font-mono text-xs break-all">{workflow}</span>.{" "}
            <button type="button" className={LINK} onClick={() => change("workflow_id", "")}>
              Show all workflows
            </button>
          </p>
        )}
      </search>
      <Pages key={String(filter)} filter={String(filter)} />
    </>
  );
}

function Choice({
  label,
  value,
  options,
  onChange,
}: {
  label: string;
  value: string | null;
  options: [string, string][];
  onChange: (value: string) => void;
}) {
  const id = useId();
  // The address may have a value from another release. Then it has to be visible, too.
  const unknown = value && !options.some(([known]) => known === value);
  return (
    <div className="grid max-w-full gap-1 text-sm">
      <label htmlFor={id} className="text-muted">
        {label}
      </label>
      <select
        id={id}
        value={value ?? ""}
        onChange={(event) => onChange(event.target.value)}
        className="border-line bg-surface max-w-full rounded-md border px-2 py-1.5"
      >
        <option value="">All</option>
        {options.map(([option, words]) => (
          <option key={option} value={option}>
            {words}
          </option>
        ))}
        {unknown && <option value={value}>{value}</option>}
      </select>
    </div>
  );
}

function Pages({ filter }: { filter: string }) {
  const pages = usePages();
  return <FailurePage key={pages.cursor} filter={filter} pages={pages} />;
}

function FailurePage({ filter, pages }: { filter: string; pages: ReturnType<typeof usePages> }) {
  const { cursor } = pages;
  const polled = usePolling(
    useCallback(() => getFailures(filter, cursor), [filter, cursor]),
    rarely,
  );
  if (!polled.data && polled.error?.status === 422) {
    return (
      <div role="alert">
        <h2>The API doesn&apos;t know this filter</h2>
        <Link href="/failures" className={LINK}>
          Show all failures
        </Link>
      </div>
    );
  }
  return (
    <LoadState polled={polled} what="The failures">
      {({ items, next_cursor }) =>
        items.length === 0 && pages.number === 1 ? (
          filter ? (
            <EmptyState icon={SearchX} title="No failure fits these filters">
              Change a filter to see others.
            </EmptyState>
          ) : (
            <EmptyState icon={CircleCheck} title="No failures">
              An execution that fails appears here within seconds.
            </EmptyState>
          )
        ) : (
          <>
            <Table
              label="Failures"
              columns={["Execution", "Workflow", "Failed", "What happened", "Review"]}
            >
              {items.map((failure) => (
                <tr key={failure.run_id}>
                  <Cell name="Execution">
                    <Link
                      href={`/failures/${failure.run_id}`}
                      title={failure.run_id}
                      className="text-accent font-mono underline"
                    >
                      {failure.run_id.slice(0, 8)}
                    </Link>
                  </Cell>
                  <Cell name="Workflow">
                    <span className="font-semibold">{failure.workflow_name}</span>, version{" "}
                    {failure.workflow_version}
                  </Cell>
                  <Cell name="Failed">{formatDate(failure.failed_at)}</Cell>
                  <Cell name="What happened">
                    <WhatHappened failure={failure} />
                  </Cell>
                  <Cell name="Review">
                    <ReviewLabel status={failure.review.status} />
                  </Cell>
                </tr>
              ))}
            </Table>
            <Pager pages={pages} next={next_cursor} label="Pages of failures" />
          </>
        )
      }
    </LoadState>
  );
}

/** The first step that failed is the cause, or the deadline. */
function WhatHappened({ failure }: { failure: Failure }) {
  const { error_code, failed_steps, failed_step_count } = failure;
  const first = failed_steps[0];
  return (
    <>
      {error_code && (
        <span className="block">{REASON_NAMES[error_code] ?? `Code: ${error_code}`}</span>
      )}
      {first && (
        <>
          <span className="font-semibold">{first.name}</span>: {first.error.message}
          <span className="text-muted block">
            {first.reason && `${REASON_NAMES[first.reason] ?? first.reason}. `}
            {failed_step_count > 1 &&
              `${plural(failed_step_count - 1, "other step")} failed as well.`}
          </span>
        </>
      )}
    </>
  );
}
