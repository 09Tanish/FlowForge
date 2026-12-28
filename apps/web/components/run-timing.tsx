"use client";

import { useCallback } from "react";
import { LoadState } from "@/components/load-state";
import { Pager, usePages } from "@/components/pager";
import { Cell, Table } from "@/components/table";
import { plural } from "@/lib/format";
import { usePolling } from "@/lib/polling";
import { getTiming, PHASES, type Phase, type Timing, type TimelineEntry } from "@/lib/workflows";

const never = () => null;
const soon = () => 3_000;

const WORDS: Record<Phase, { name: string; reason: string; color: string }> = {
  place: {
    name: "Waiting to start",
    reason: "waiting to be started, behind other runs or for an orchestrator",
    color: "bg-muted",
  },
  queue: { name: "Waiting for a worker", reason: "waiting for a free worker", color: "bg-wait" },
  executing: { name: "Executing", reason: "executing steps", color: "bg-accent" },
  lost: { name: "Lost workers", reason: "attempts whose worker disappeared", color: "bg-bad" },
  retry: { name: "Waiting for a retry", reason: "waiting for the next attempt", color: "bg-ok" },
  other: { name: "Other", reason: "other work, such as saving results", color: "bg-line" },
};

const ms = (value: number | null) =>
  value === null
    ? "not known"
    : value < 1000
      ? `${Math.round(value)} ms`
      : `${(value / 1000).toFixed(1)} s`;

const PHASE_WORDS: Record<TimelineEntry["phase"], string> = {
  finished: "Finished",
  waiting_for_worker: "Waiting for a worker",
  executing: "Executing",
  waiting_for_retry: "Waiting for a retry",
};

/** Answers "why is my run slow?" from GET /runs/{id}/timeline. */
export function RunTiming({ id, active }: { id: string; active: boolean }) {
  const pages = usePages();
  return (
    <section aria-labelledby="timing" className="grid gap-3">
      <div>
        <h2 id="timing">Timeline</h2>
        <p className="text-muted mt-1 text-sm">Where the time went.</p>
      </div>
      <TimingPage key={pages.cursor} id={id} active={active} pages={pages} />
    </section>
  );
}

type Props = { id: string; active: boolean; pages: ReturnType<typeof usePages> };

function TimingPage({ id, active, pages }: Props) {
  const { cursor } = pages;
  const polled = usePolling(
    useCallback(() => getTiming(id, cursor), [id, cursor]),
    active ? soon : never,
  );
  if (!polled.data && polled.error?.status === 404) {
    return <p className="text-muted text-sm">This API doesn&apos;t provide timing yet.</p>;
  }
  return (
    <LoadState polled={polled} what="The timeline">
      {(timing) => (
        <>
          <Phases timing={timing} />
          <Attempts timing={timing} />
          <Pager pages={pages} next={timing.next_cursor} label="Pages of attempts" />
        </>
      )}
    </LoadState>
  );
}

function Phases({ timing }: { timing: Timing }) {
  const { phases, main_phase: main, elapsed_ms: elapsed } = timing;
  const shown = PHASES.filter((phase) => phases[phase] > 0);
  return (
    <div className="bg-surface border-line grid gap-3 rounded-lg border p-4 text-sm">
      <p className="font-semibold">
        {main
          ? `Most of the time went into ${WORDS[main].reason}: ${ms(phases[main])} of ${ms(elapsed)}.`
          : "Nothing has taken measurable time yet."}
      </p>
      <div aria-hidden className="bg-canvas flex h-4 gap-0.5 overflow-hidden rounded">
        {shown.map((phase) => (
          <span
            key={phase}
            className={`min-w-0.5 ${WORDS[phase].color}`}
            style={{ flexGrow: phases[phase], flexBasis: 0 }}
          />
        ))}
      </div>
      <dl className="flex flex-wrap gap-x-6 gap-y-1">
        {shown.map((phase) => (
          <div key={phase} className="flex items-center gap-1.5">
            <span aria-hidden className={`size-2.5 rounded-sm ${WORDS[phase].color}`} />
            <dt className="text-muted">{WORDS[phase].name}</dt>
            <dd>{ms(phases[phase])}</dd>
          </div>
        ))}
      </dl>
      <p className="text-muted">
        {plural(timing.attempts, "attempt")}, {timing.lost_attempts} lost,{" "}
        {plural(timing.retries, "retry").replace("retrys", "retries")}. All steps together executed
        for {ms(timing.work.executing)}.
      </p>
    </div>
  );
}

function Attempts({ timing }: { timing: Timing }) {
  if (!timing.items.length) return <p className="text-muted text-sm">No attempt has started.</p>;
  const longest = Math.max(1, ...timing.items.map((item) => item.executing_ms ?? 0));
  return (
    <Table
      label="Attempts"
      columns={["Step", "State", "Queue", "Executing", "Retry wait", "Executing, compared"]}
    >
      {timing.items.map((item) => (
        <tr key={`${item.node_id} ${item.attempt}`}>
          <Cell name="Step" main>
            {item.name}
            {item.attempt > 1 && `, attempt ${item.attempt}`}
          </Cell>
          <Cell name="State">
            {item.phase === "finished"
              ? (item.outcome?.replaceAll("_", " ") ?? "Finished")
              : PHASE_WORDS[item.phase]}
            {item.error_code && ` (${item.error_code})`}
          </Cell>
          <Cell name="Queue">{ms(item.queue_ms)}</Cell>
          <Cell name="Executing">{ms(item.executing_ms)}</Cell>
          <Cell name="Retry wait">{ms(item.retry_ms)}</Cell>
          <Cell name="Compared">
            <span aria-hidden className="bg-canvas block h-2 w-32 rounded">
              <span
                className="bg-accent block h-2 rounded"
                style={{ width: `${((item.executing_ms ?? 0) / longest) * 100}%` }}
              />
            </span>
            <span className="sr-only">
              {item.executing_ms === null
                ? "not known"
                : `${Math.round((item.executing_ms / longest) * 100)}% of the longest here`}
            </span>
          </Cell>
        </tr>
      ))}
    </Table>
  );
}
