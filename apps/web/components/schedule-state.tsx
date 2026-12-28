import { CirclePause, CirclePlay, TriangleAlert } from "lucide-react";
import type { ScheduleSummary } from "@/lib/schedules";

const PAUSED: Record<string, string> = {
  by_person: "Somebody paused it.",
  workflow_archived: "The workflow is archived, so it can't run again.",
  invalid_version:
    "No run may be created from this version: retries are switched off for a workflow that uses " +
    "them, or this release can't run it. Mend the cause, then resume.",
};

export const pausedWhy = (reason: string | null) =>
  reason ? (PAUSED[reason] ?? `Paused: ${reason}.`) : "";

export function ScheduleState({ schedule }: { schedule: ScheduleSummary }) {
  const [Icon, word, color] = !schedule.enabled
    ? [CirclePause, "Paused", "text-muted"]
    : schedule.overdue
      ? [TriangleAlert, "Overdue", "text-bad"]
      : [CirclePlay, "Active", "text-ok"];
  return (
    <span className={`inline-flex items-center gap-1.5 text-sm font-medium ${color}`}>
      <Icon aria-hidden className="size-4 shrink-0" />
      {word}
    </span>
  );
}

export const NO_SCHEDULER =
  "Overdue: it was due more than a minute ago, so no scheduler seems to run. " +
  "Start it with: docker compose --profile scheduling up";

const OUTCOMES: Record<string, string> = {
  run_created: "Run created",
  skipped_missed: "Skipped: it was too late",
  skipped_overlap: "Skipped: a run hadn't ended",
  refused: "Refused",
  workflow_archived: "Workflow archived, so it was paused",
};

const REASONS: Record<string, string> = {
  retries_not_enabled: "retries are switched off",
  workers_outdated: "the workers are too old for this version",
  version_not_runnable: "this release can't run the version",
  key_taken: "its key was already used",
};

export function describeOutcome(outcome: string, reason: string | null): string {
  const words = OUTCOMES[outcome] ?? outcome;
  return reason ? `${words}: ${REASONS[reason] ?? reason}` : words;
}
