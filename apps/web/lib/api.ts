/** The only place the frontend talks to the FlowForge API. */

export const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

// Longer than the API's own two-second limit on each dependency check.
const TIMEOUT_MS = 8_000;

export type CheckStatus = "ok" | "unavailable";
export type Health = { status: "ok"; version: string };
export type Readiness = {
  status: "ready" | "not_ready";
  checks: { postgres: CheckStatus; redis: CheckStatus };
};

export class ApiError extends Error {
  constructor(
    /** "unreachable": no answer at all. "unexpected": an answer this client can't use. */
    readonly kind: "unreachable" | "unexpected",
    message: string,
    readonly status?: number,
    readonly requestId?: string,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

async function get<T>(
  path: string,
  isExpected: (body: unknown) => body is T,
  acceptedStatuses: number[] = [200],
): Promise<T> {
  let response: Response;
  let body: unknown;
  try {
    response = await fetch(`${API_URL}/api/v1${path}`, {
      cache: "no-store",
      signal: AbortSignal.timeout(TIMEOUT_MS),
    });
    body = await response.json().catch((error: unknown) => {
      if (error instanceof SyntaxError) return undefined; // Not JSON, so not our API's answer.
      throw error;
    });
  } catch {
    throw new ApiError("unreachable", `No answer from ${API_URL}.`);
  }
  if (!acceptedStatuses.includes(response.status) || !isExpected(body)) {
    throw new ApiError(
      "unexpected",
      `Unexpected answer from ${API_URL} (HTTP ${response.status}).`,
      response.status,
      response.headers.get("X-Request-ID") ?? undefined,
    );
  }
  return body;
}

const isObject = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null;
const isString = (value: unknown): value is string => typeof value === "string";
const isNumber = (value: unknown): value is number => typeof value === "number";
const isBoolean = (value: unknown): value is boolean => typeof value === "boolean";
const oneOf =
  <T extends string>(...values: T[]) =>
  (value: unknown): value is T =>
    values.some((known) => known === value);
const orNull =
  <T>(isT: (value: unknown) => value is T) =>
  (value: unknown): value is T | null =>
    value === null || isT(value);
const listOf =
  <T>(isT: (value: unknown) => value is T) =>
  (value: unknown): value is T[] =>
    Array.isArray(value) && value.every(isT);
/** Checks every field of an answer. Additional fields are fine: the API may grow. */
const shape =
  <T>(fields: { [K in keyof T]-?: (value: unknown) => value is T[K] }) =>
  (value: unknown): value is T =>
    isObject(value) &&
    (Object.keys(fields) as (keyof T & string)[]).every((name) => fields[name](value[name]));
const pageOf = <T>(isT: (value: unknown) => value is T) =>
  shape<Page<T>>({ items: listOf(isT), next_cursor: orNull(isString) });

const isCheck = oneOf<CheckStatus>("ok", "unavailable");
const isHealth = shape<Health>({ status: oneOf("ok"), version: isString });
const isReadiness = shape<Readiness>({
  status: oneOf("ready", "not_ready"),
  checks: shape({ postgres: isCheck, redis: isCheck }),
});

export const getHealth = () => get("/health", isHealth);
/** 503 is a normal answer here: it says which dependency is down. */
export const getReadiness = () => get("/ready", isReadiness, [200, 503]);

export type Page<T> = { items: T[]; next_cursor: string | null };
export type RunState = "pending" | "running" | "succeeded" | "failed" | "cancelled";
export type StepState = RunState | "ready" | "waiting" | "skipped";

export type WorkflowItem = {
  id: string;
  name: string;
  revision: number;
  latest_version: number | null;
  updated_at: string;
  archived_at: string | null;
};
export type Run = {
  id: string;
  workflow_name: string;
  workflow_version: number;
  state: RunState;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  deadline_at: string | null;
  /** Why it failed, if that wasn't because of a step. */
  error_code: string | null;
  step_counts: Partial<Record<StepState, number>>;
};
export type RunWithInput = Run & { input: Record<string, unknown> };
export type Attempt = {
  attempt: number;
  outcome: "succeeded" | "failed" | "retry_scheduled" | "lost" | "cancelled" | null;
  started_at: string;
  finished_at: string | null;
  error: { code: string; message: string; reference: string | null } | null;
  /** Why no other attempt followed a failure. */
  reason: string | null;
};
export type Step = {
  node_id: string;
  name: string;
  type: string;
  state: StepState;
  attempt: number;
  /** When the next attempt is due. Only while the step waits for it. */
  retry_at: string | null;
  last_attempt: Attempt | null;
};
export type Preview = { port: string; size_bytes: number; text: string; is_complete: boolean };
export type StepDetail = Step & {
  attempts: Attempt[];
  inputs: (Preview & { source: string; source_port: string })[];
  input_count: number;
  outputs: Preview[];
};
export type RunEvent = {
  sequence: number;
  type: string;
  node_id: string | null;
  attempt: number | null;
  occurred_at: string;
};

const RUN_STATES = ["pending", "running", "succeeded", "failed", "cancelled"] as const;
const isRunState = oneOf<RunState>(...RUN_STATES);
const isStepState = oneOf<StepState>(...RUN_STATES, "ready", "waiting", "skipped");
const isCounts = (value: unknown): value is Run["step_counts"] =>
  isObject(value) &&
  Object.entries(value).every(([state, count]) => isStepState(state) && isNumber(count));

const isWorkflow = shape<WorkflowItem>({
  id: isString,
  name: isString,
  revision: isNumber,
  latest_version: orNull(isNumber),
  updated_at: isString,
  archived_at: orNull(isString),
});
const RUN = {
  id: isString,
  workflow_name: isString,
  workflow_version: isNumber,
  state: isRunState,
  created_at: isString,
  started_at: orNull(isString),
  finished_at: orNull(isString),
  deadline_at: orNull(isString),
  error_code: orNull(isString),
  step_counts: isCounts,
};
const isAttempt = shape<Attempt>({
  attempt: isNumber,
  outcome: orNull(oneOf("succeeded", "failed", "retry_scheduled", "lost", "cancelled")),
  started_at: isString,
  finished_at: orNull(isString),
  error: orNull(shape({ code: isString, message: isString, reference: orNull(isString) })),
  reason: orNull(isString),
});
const STEP = {
  node_id: isString,
  name: isString,
  type: isString,
  state: isStepState,
  attempt: isNumber,
  retry_at: orNull(isString),
  last_attempt: orNull(isAttempt),
};
const PREVIEW = { port: isString, size_bytes: isNumber, text: isString, is_complete: isBoolean };
const isRunEvent = shape<RunEvent>({
  sequence: isNumber,
  type: isString,
  node_id: orNull(isString),
  attempt: orNull(isNumber),
  occurred_at: isString,
});

const page = (path: string, limit: number, cursor: string | null) =>
  `${path}?${new URLSearchParams({ limit: String(limit), ...(cursor ? { cursor } : {}) })}`;
const runPath = (id: string) => `/runs/${encodeURIComponent(id)}`;

export const getWorkflows = (cursor: string | null) =>
  get(`${page("/workflows", 20, cursor)}&include_archived=true`, pageOf(isWorkflow));
export const getRuns = (cursor: string | null) =>
  get(page("/runs", 20, cursor), pageOf(shape<Run>(RUN)));
export const getRun = (id: string) =>
  get(runPath(id), shape<RunWithInput>({ ...RUN, input: isObject }));
export const getSteps = (id: string, cursor: string | null) =>
  get(page(`${runPath(id)}/steps`, 50, cursor), pageOf(shape<Step>(STEP)));
export const getStep = (id: string, node: string) =>
  get(
    `${runPath(id)}/steps/${encodeURIComponent(node)}`,
    shape<StepDetail>({
      ...STEP,
      attempts: listOf(isAttempt),
      inputs: listOf(shape({ ...PREVIEW, source: isString, source_port: isString })),
      input_count: isNumber,
      outputs: listOf(shape<Preview>(PREVIEW)),
    }),
  );
export const getEvents = (id: string, cursor: string | null) =>
  get(page(`${runPath(id)}/events`, 50, cursor), pageOf(isRunEvent));
