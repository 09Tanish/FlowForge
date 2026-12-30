/** The workers and the queue at this moment: docs/api/operations.md */

import { isBoolean, isNumber, isString, listOf, oneOf, orNull, request, shape } from "@/lib/api";

export const WORKER_STATES = ["starting", "healthy", "draining", "offline"] as const;
type WorkerState = (typeof WORKER_STATES)[number];

export type Worker = {
  id: string;
  name: string;
  state: WorkerState;
  capacity: number;
  busy: number;
  last_heartbeat_at: string;
};
export type Operations = {
  orchestrator_active: boolean;
  runs: { pending: number; running: number };
  steps: {
    waiting: number;
    oldest_waiting_seconds: number | null;
    expired_leases: number;
    recovered_last_day: number;
  };
  workers: Record<WorkerState | "capacity" | "busy", number>;
  worker_list: Worker[];
};

const isOperations = shape<Operations>({
  orchestrator_active: isBoolean,
  runs: shape<Operations["runs"]>({ pending: isNumber, running: isNumber }),
  steps: shape<Operations["steps"]>({
    waiting: isNumber,
    oldest_waiting_seconds: orNull(isNumber),
    expired_leases: isNumber,
    recovered_last_day: isNumber,
  }),
  workers: shape<Operations["workers"]>({
    starting: isNumber,
    healthy: isNumber,
    draining: isNumber,
    offline: isNumber,
    capacity: isNumber,
    busy: isNumber,
  }),
  worker_list: listOf(
    shape<Worker>({
      id: isString,
      name: isString,
      state: oneOf(...WORKER_STATES),
      capacity: isNumber,
      busy: isNumber,
      last_heartbeat_at: isString,
    }),
  ),
});

export const getOperations = () => request("/operations", isOperations);

// ENGINE_RECONCILE_SECONDS by default: after it, a lost message is sent again.
const LONG_WAIT_SECONDS = 30;

/** What the column "When to worry" of the document says, as far as one look can tell. */
export function worries({ orchestrator_active, runs, steps, workers }: Operations): string[] {
  const free = workers.capacity - workers.busy;
  return [
    !orchestrator_active &&
      "No orchestrator is active. If this lasts more than 10 seconds, no run starts and nothing is sent.",
    workers.healthy === 0 && "No worker is healthy, so no step is executed.",
    steps.expired_leases > 0 &&
      "Some attempts have lost their worker. If this lasts more than a few seconds, no orchestrator recovers them.",
    free > 0 &&
      (steps.oldest_waiting_seconds ?? 0) > LONG_WAIT_SECONDS &&
      "Steps wait for a long time although workers have free places.",
    free <= 0 &&
      steps.waiting > 0 &&
      "Every place is busy and steps wait. If their number grows, there are too few workers.",
    runs.pending > 0 &&
      "Runs are waiting to start. If their number grows, there is no orchestrator or the limit of active runs is reached.",
    steps.recovered_last_day > 0 &&
      "Attempts were lost in the last day. If this grows, workers crash or lose their connection.",
  ].filter((worry): worry is string => typeof worry === "string");
}
