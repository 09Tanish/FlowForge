import { CircleAlert, CircleCheck, EyeOff, Search } from "lucide-react";
import type { Attempt, ReviewStatus } from "@/lib/api";

/** Why a run failed, if that wasn't because of a step. */
const RUN_ERRORS: Record<string, string> = {
  deadline_exceeded: "It wasn't finished at its deadline, so it was ended.",
};

export function RunError({ code }: { code: string }) {
  return (
    <p className="mt-1 text-sm">
      {RUN_ERRORS[code] ?? "The execution failed."}{" "}
      <span className="text-muted">
        Code: <span className="font-mono">{code}</span>
      </span>
    </p>
  );
}

/** Why there is no other attempt. */
const REASONS: Record<string, string> = {
  permanent: "This kind of failure isn't tried again.",
  outcome_unknown:
    "Nobody knows whether the step has already had an effect, so it isn't tried again.",
  not_in_policy: "The workflow has no retries for this failure.",
  retries_exhausted: "All of its retries are used up.",
  time_exhausted: "The time for its retries is over.",
  losses_exhausted: "Its workers stopped too often.",
  run_already_failed: "The execution had already failed.",
};

/** The same in few words, for lists. The last one belongs to the run, and not to a step. */
export const REASON_NAMES: Record<string, string> = {
  permanent: "Can't succeed by itself",
  not_in_policy: "No retries in the workflow",
  outcome_unknown: "Outcome unknown",
  retries_exhausted: "Retries used up",
  time_exhausted: "Time for retries over",
  losses_exhausted: "Workers stopped too often",
  run_already_failed: "Execution had already failed",
  deadline_exceeded: "Deadline passed",
};

/** Without "lease_lost", because such a step is tried again or fails with another code. */
export const CODES = [
  "invalid_configuration",
  "missing_input",
  "invalid_input_type",
  "input_too_large",
  "invalid_output",
  "output_too_large",
  "unsupported_node",
  "dependency_unavailable",
  "rate_limited",
  "service_failed",
  "authentication_failed",
  "node_failed",
  "timeout",
  "recovery_limit_exceeded",
  "outcome_unknown",
  "internal_error",
];

export function StepError({
  error,
  reason,
}: {
  error: NonNullable<Attempt["error"]>;
  reason: string | null;
}) {
  return (
    <div className="border-bad mt-3 border-l-2 pl-3 text-sm">
      <p>
        {error.message} {reason && (REASONS[reason] ?? `Not tried again: ${reason}.`)}
      </p>
      <p className="text-muted mt-0.5 [overflow-wrap:anywhere]">
        Code: <span className="font-mono">{error.code}</span>
        {error.reference && (
          <>
            {" "}
            · Reference in the worker&apos;s log:{" "}
            <span className="font-mono">{error.reference}</span>
          </>
        )}
      </p>
    </div>
  );
}

/** How an attempt ended. */
export const OUTCOMES: Record<NonNullable<Attempt["outcome"]> | "running", string> = {
  running: "running",
  succeeded: "succeeded",
  failed: "failed",
  retry_scheduled: "failed, with a retry",
  lost: "lost",
  cancelled: "cancelled",
};

export const REVIEWS: Record<
  ReviewStatus,
  { word: string; meaning: string; Icon: typeof Search; color: string }
> = {
  open: {
    word: "Open",
    meaning: "Nobody has looked at it.",
    Icon: CircleAlert,
    color: "text-bad",
  },
  investigating: {
    word: "Investigating",
    meaning: "Someone is looking at it.",
    Icon: Search,
    color: "text-wait",
  },
  resolved: { word: "Resolved", meaning: "It is done.", Icon: CircleCheck, color: "text-ok" },
  ignored: {
    word: "Ignored",
    meaning: "Nothing will be done.",
    Icon: EyeOff,
    color: "text-muted",
  },
};

export function ReviewLabel({ status }: { status: ReviewStatus }) {
  const { Icon, word, color } = REVIEWS[status];
  return (
    <span className={`inline-flex items-center gap-1.5 text-sm font-medium ${color}`}>
      <Icon aria-hidden className="size-4 shrink-0" />
      {word}
    </span>
  );
}
