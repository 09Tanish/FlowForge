"use client";

import { ChevronDown, ChevronRight } from "lucide-react";
import Link from "next/link";
import { useCallback, useId, useState } from "react";
import { OUTCOMES, StepError } from "@/components/failure-text";
import { LoadState } from "@/components/load-state";
import { RunStateLabel } from "@/components/run-state";
import { getStep, type Preview, type Step } from "@/lib/api";
import { formatBytes, formatDate, formatDuration, formatTime, plural } from "@/lib/format";
import { usePolling } from "@/lib/polling";

const never = () => null;

export function Code({ label, children }: { label: string; children: string }) {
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

export function StepRow({ id, step }: { id: string; step: Step }) {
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
