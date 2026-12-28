import {
  Ban,
  CircleCheck,
  CircleDashed,
  CircleDot,
  CircleX,
  History,
  LoaderCircle,
  SkipForward,
  Timer,
} from "lucide-react";
import type { StepState } from "@/lib/api";

const LOOK = {
  pending: { Icon: CircleDashed, word: "Pending", color: "text-muted" },
  ready: { Icon: CircleDot, word: "Ready", color: "text-wait" },
  running: { Icon: LoaderCircle, word: "Running", color: "text-wait" },
  waiting: { Icon: Timer, word: "Waiting", color: "text-wait" },
  succeeded: { Icon: CircleCheck, word: "Succeeded", color: "text-ok" },
  reused: { Icon: History, word: "Reused", color: "text-accent" },
  failed: { Icon: CircleX, word: "Failed", color: "text-bad" },
  cancelled: { Icon: Ban, word: "Cancelled", color: "text-muted" },
  skipped: { Icon: SkipForward, word: "Skipped", color: "text-muted" },
};

export function RunStateLabel({ state }: { state: StepState }) {
  const { Icon, word, color } = LOOK[state];
  return (
    <span className={`inline-flex items-center gap-1.5 text-sm font-medium ${color}`}>
      <Icon
        aria-hidden
        className={`size-4 shrink-0 ${state === "running" ? "motion-safe:animate-spin" : ""}`}
      />
      {word}
    </span>
  );
}

const ORDER: StepState[] = [
  "succeeded",
  "reused",
  "failed",
  "running",
  "ready",
  "waiting",
  "pending",
  "skipped",
  "cancelled",
];

/** Such as "4 succeeded, 1 skipped". */
export function describeCounts(counts: Partial<Record<StepState, number>>): string {
  return ORDER.filter((state) => counts[state])
    .map((state) => `${counts[state]?.toLocaleString("en-GB")} ${state}`)
    .join(", ");
}

const TRIGGERS: Record<string, string> = {
  manual: "A request to the API",
  schedule: "A schedule",
  webhook: "A webhook",
  recovery: "Continuing another execution",
};
/** Undefined if the API doesn't say, or says something new: then nothing is shown. */
export const startedBy = (trigger: string | undefined) => TRIGGERS[trigger ?? ""];
