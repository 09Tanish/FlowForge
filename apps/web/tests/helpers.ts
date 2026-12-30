import { vi } from "vitest";

type Reply = { status?: number; body: unknown } | "down" | "pending";

export const HEALTHY: Reply = { body: { status: "ok", version: "0.1.0" } };
export const readiness = (postgres = "ok", redis = "ok"): Reply => {
  const ready = postgres === "ok" && redis === "ok";
  return {
    status: ready ? 200 : 503,
    body: { status: ready ? "ready" : "not_ready", checks: { postgres, redis } },
  };
};

/** Replaces only the network. Everything above fetch is the real code. */
export function stubApi(replies: { health: Reply; ready: Reply }) {
  const fetchStub = vi.fn(async (url: string) => {
    const reply = url.endsWith("/health") ? replies.health : replies.ready;
    if (reply === "pending") return new Promise<Response>(() => {});
    if (reply === "down") throw new TypeError("Failed to fetch");
    return Response.json(reply.body, {
      status: reply.status ?? 200,
      headers: { "X-Request-ID": "req-1" },
    });
  });
  vi.stubGlobal("fetch", fetchStub);
  return replies;
}

/** Answers by path, without the common prefix. A path that isn't listed gives 404. */
export function stubPaths(replies: Record<string, Reply>) {
  const fetchStub = vi.fn(async (url: string) => {
    const path = decodeURIComponent(url.replace(/^.*\/api\/v1/, ""));
    const known = Object.keys(replies).find((key) => path === key || path.startsWith(`${key}?`));
    const reply = known === undefined ? undefined : replies[known];
    if (reply === "pending") return new Promise<Response>(() => {});
    if (reply === "down") throw new TypeError("Failed to fetch");
    return Response.json(reply?.body ?? { error: {} }, {
      status: reply ? (reply.status ?? 200) : 404,
    });
  });
  vi.stubGlobal("fetch", fetchStub);
  return { replies, fetchStub };
}

const AT = (seconds: number) => new Date(Date.UTC(2026, 11, 22, 10, 0, seconds)).toISOString();

export const RUN = {
  id: "11111111-2222-3333-4444-555555555555",
  workflow_id: "w",
  workflow_name: "Review orders",
  workflow_version: 3,
  state: "succeeded",
  created_at: AT(0),
  started_at: AT(1),
  finished_at: AT(3),
  deadline_at: null,
  error_code: null,
  recovers_run_id: null,
  recovered_by_run_id: null,
  origin_run_id: null,
  step_counts: { succeeded: 4, skipped: 1 },
  input: { total: 80 },
};
export const STEP = {
  node_id: "check",
  name: "Check the total",
  type: "core.condition",
  state: "succeeded",
  attempt: 1,
  retries: 0,
  retry_at: null,
  reused_from_run_id: null,
  last_attempt: {
    attempt: 1,
    outcome: "succeeded",
    started_at: AT(1),
    finished_at: AT(2),
    error: null,
    reason: null,
  },
};
export const EVENT = {
  sequence: 1,
  type: "run_created",
  node_id: null,
  attempt: null,
  occurred_at: AT(0),
};
export const PLAN = {
  run_id: RUN.id,
  state: "failed",
  started_at: AT(1),
  finished_at: AT(3),
  recovered_by_run_id: null,
  possible: true,
  obstacle: null,
  reused_step_count: 2,
  skipped_step_count: 1,
  repeated_step_count: 1,
  needs_confirmation: [],
  doubtful_steps: [],
  reused_steps: [
    { node_id: "start", name: "Start", type: "core.manual_start" },
    { node_id: "check", name: "Check the total", type: "core.condition" },
  ],
  skipped_steps: [{ node_id: "high", name: "Ask a person", type: "core.pass_through" }],
  repeated_steps: [{ node_id: "send", name: "Send", type: "test.call" }],
};
export const page = (items: unknown[], next_cursor: string | null = null): Reply => ({
  body: { items, next_cursor },
});

export const TIMING = {
  run_id: RUN.id,
  state: "succeeded",
  as_of: AT(9),
  elapsed_ms: 4300,
  phases: { place: 120, queue: 180, executing: 4000, lost: 0, retry: 0, other: 0 },
  work: { queue: 270, executing: 7800, lost: 0, retry: 0 },
  main_phase: "executing",
  attempts: 2,
  lost_attempts: 0,
  retries: 0,
  items: [],
  next_cursor: null,
};
const DEFINITION = {
  schema_version: 1,
  id: "w",
  version: 3,
  name: "Review orders",
  nodes: [],
  edges: [],
};
/** What the page of an execution asks for besides the run itself. */
export const GRAPH: Record<string, Reply> = {
  "/workflows/w/versions/3": { body: { version: 3, definition: DEFINITION } },
  "/node-types": { body: { items: [] } },
  [`/runs/${RUN.id}/timeline`]: { body: TIMING },
};
