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

export type Issue = {
  code: string;
  severity: "error" | "warning";
  message: string;
  path: string;
  nodes: string[];
  edges: string[];
  hint: string | null;
};

export class ApiError extends Error {
  constructor(
    /** "unreachable": no answer at all. "unexpected": an answer this client can't use. */
    readonly kind: "unreachable" | "unexpected",
    message: string,
    readonly status?: number,
    readonly requestId?: string,
    /** The API's own name for the problem, such as "run_not_found". */
    readonly code?: string,
    /** What is wrong with a workflow, if the API said so. */
    readonly issues?: Issue[],
    /** Which fields of a request were refused, such as "body.cron: ...". */
    readonly fields?: string[],
  ) {
    super(message);
    this.name = "ApiError";
  }
}

export async function request<T>(
  path: string,
  isExpected: (body: unknown) => body is T,
  { acceptedStatuses = [200], ...options }: RequestInit & { acceptedStatuses?: number[] } = {},
): Promise<T> {
  let response: Response;
  let body: unknown;
  try {
    response = await fetch(`${API_URL}/api/v1${path}`, {
      ...options,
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
      isRefusal(body) ? body.error.code : undefined,
      isRefused(body) ? body.error.issues : undefined,
      hasFields(body) ? body.error.fields : undefined,
    );
  }
  return body;
}

export const isObject = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null;
export const isString = (value: unknown): value is string => typeof value === "string";
export const isNumber = (value: unknown): value is number => typeof value === "number";
export const isBoolean = (value: unknown): value is boolean => typeof value === "boolean";
export const oneOf =
  <T extends string>(...values: T[]) =>
  (value: unknown): value is T =>
    values.some((known) => known === value);
export const orNull =
  <T>(isT: (value: unknown) => value is T) =>
  (value: unknown): value is T | null =>
    value === null || isT(value);
export const listOf =
  <T>(isT: (value: unknown) => value is T) =>
  (value: unknown): value is T[] =>
    Array.isArray(value) && value.every(isT);
/** Checks every field of an answer. Additional fields are fine: the API may grow. */
export const shape =
  <T>(fields: { [K in keyof T]-?: (value: unknown) => value is T[K] }) =>
  (value: unknown): value is T =>
    isObject(value) &&
    (Object.keys(fields) as (keyof T & string)[]).every((name) => fields[name](value[name]));
export const pageOf = <T>(isT: (value: unknown) => value is T) =>
  shape<Page<T>>({ items: listOf(isT), next_cursor: orNull(isString) });

const isRefusal = shape<{ error: { code: string } }>({ error: shape({ code: isString }) });
export const isIssue = shape<Issue>({
  code: isString,
  severity: oneOf("error", "warning"),
  message: isString,
  path: isString,
  nodes: listOf(isString),
  edges: listOf(isString),
  hint: orNull(isString),
});
const isRefused = shape<{ error: { issues: Issue[] } }>({
  error: shape({ issues: listOf(isIssue) }),
});
const hasFields = shape<{ error: { fields: string[] } }>({
  error: shape({ fields: listOf(isString) }),
});
const isCheck = oneOf<CheckStatus>("ok", "unavailable");
const isHealth = shape<Health>({ status: oneOf("ok"), version: isString });
const isReadiness = shape<Readiness>({
  status: oneOf("ready", "not_ready"),
  checks: shape({ postgres: isCheck, redis: isCheck }),
});

export const getHealth = () => request("/health", isHealth);
/** 503 is a normal answer here: it says which dependency is down. */
export const getReadiness = () => request("/ready", isReadiness, { acceptedStatuses: [200, 503] });

export type Page<T> = { items: T[]; next_cursor: string | null };
export type RunState = "pending" | "running" | "succeeded" | "failed" | "cancelled";
export type StepState = RunState | "ready" | "waiting" | "skipped" | "reused";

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
  workflow_id: string;
  workflow_name: string;
  workflow_version: number;
  state: RunState;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  deadline_at: string | null;
  /** Why it failed, if that wasn't because of a step. */
  error_code: string | null;
  /** The run that this one continues, and the one that continues this one. */
  recovers_run_id: string | null;
  recovered_by_run_id: string | null;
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
  /** The run that executed it, if this one only uses its result. */
  reused_from_run_id: string | null;
  last_attempt: Attempt | null;
};
export type Preview = { port: string; size_bytes: number; text: string; is_complete: boolean };
export type StepDetail = Step & {
  attempts: Attempt[];
  inputs: (Preview & { source: string; source_port: string })[];
  input_count: number;
  outputs: Preview[];
};
export const REVIEW_STATUSES = ["open", "investigating", "resolved", "ignored"] as const;
export type ReviewStatus = (typeof REVIEW_STATUSES)[number];
export type Review = { status: ReviewStatus; note: string; updated_at: string | null };
export type FailedStep = {
  node_id: string;
  name: string;
  type: string;
  attempts: number;
  retries: number;
  /** Attempts before the last one whose worker disappeared. */
  lost_attempts: number;
  /** Null for failures from before the reasons were saved. */
  reason: string | null;
  error: NonNullable<Attempt["error"]>;
};
export type Failure = {
  run_id: string;
  workflow_id: string;
  workflow_version: number;
  workflow_name: string;
  failed_at: string;
  /** Why it failed, if that wasn't because of a step. */
  error_code: string | null;
  /** May be larger than the number of steps shown. */
  failed_step_count: number;
  failed_steps: FailedStep[];
  review: Review;
  /** The run that this one continues, and the one that continues this one. */
  recovers_run_id: string | null;
  recovered_by_run_id: string | null;
};
export type PlannedStep = { node_id: string; name: string; type: string };
/** What continuing a run would do. The numbers are null if they can't be worked out. */
export type Recovery = {
  state: RunState;
  started_at: string | null;
  finished_at: string | null;
  recovered_by_run_id: string | null;
  possible: boolean;
  /** Why it isn't possible: an error code of the API. */
  obstacle: string | null;
  reused_step_count: number | null;
  skipped_step_count: number | null;
  repeated_step_count: number | null;
  /** Nobody knows whether these had their effect. */
  doubtful_steps: (PlannedStep & { cause: "failed" | "interrupted" })[];
  /** The first ones of each kind. */
  reused_steps: PlannedStep[];
  skipped_steps: PlannedStep[];
  repeated_steps: PlannedStep[];
};
export type RunEvent = {
  sequence: number;
  type: string;
  node_id: string | null;
  attempt: number | null;
  occurred_at: string;
};

const RUN_STATES = ["pending", "running", "succeeded", "failed", "cancelled"] as const;
export const isRunState = oneOf<RunState>(...RUN_STATES);
export const isStepState = oneOf<StepState>(...RUN_STATES, "ready", "waiting", "skipped", "reused");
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
  workflow_id: isString,
  workflow_name: isString,
  workflow_version: isNumber,
  state: isRunState,
  created_at: isString,
  started_at: orNull(isString),
  finished_at: orNull(isString),
  deadline_at: orNull(isString),
  error_code: orNull(isString),
  recovers_run_id: orNull(isString),
  recovered_by_run_id: orNull(isString),
  step_counts: isCounts,
};
export const isError = shape<NonNullable<Attempt["error"]>>({
  code: isString,
  message: isString,
  reference: orNull(isString),
});
const isAttempt = shape<Attempt>({
  attempt: isNumber,
  outcome: orNull(oneOf("succeeded", "failed", "retry_scheduled", "lost", "cancelled")),
  started_at: isString,
  finished_at: orNull(isString),
  error: orNull(isError),
  reason: orNull(isString),
});
const STEP = {
  node_id: isString,
  name: isString,
  type: isString,
  state: isStepState,
  attempt: isNumber,
  retry_at: orNull(isString),
  reused_from_run_id: orNull(isString),
  last_attempt: orNull(isAttempt),
};
const isReview = shape<Review>({
  status: oneOf(...REVIEW_STATUSES),
  note: isString,
  updated_at: orNull(isString),
});
const isFailure = shape<Failure>({
  run_id: isString,
  workflow_id: isString,
  workflow_version: isNumber,
  workflow_name: isString,
  failed_at: isString,
  error_code: orNull(isString),
  failed_step_count: isNumber,
  failed_steps: listOf(
    shape<FailedStep>({
      node_id: isString,
      name: isString,
      type: isString,
      attempts: isNumber,
      retries: isNumber,
      lost_attempts: isNumber,
      reason: orNull(isString),
      error: isError,
    }),
  ),
  review: isReview,
  recovers_run_id: orNull(isString),
  recovered_by_run_id: orNull(isString),
});
const PLANNED = { node_id: isString, name: isString, type: isString };
const isRecovery = shape<Recovery>({
  state: isRunState,
  started_at: orNull(isString),
  finished_at: orNull(isString),
  recovered_by_run_id: orNull(isString),
  possible: isBoolean,
  obstacle: orNull(isString),
  reused_step_count: orNull(isNumber),
  skipped_step_count: orNull(isNumber),
  repeated_step_count: orNull(isNumber),
  doubtful_steps: listOf(shape({ ...PLANNED, cause: oneOf("failed", "interrupted") })),
  reused_steps: listOf(shape<PlannedStep>(PLANNED)),
  skipped_steps: listOf(shape<PlannedStep>(PLANNED)),
  repeated_steps: listOf(shape<PlannedStep>(PLANNED)),
});
const PREVIEW = { port: isString, size_bytes: isNumber, text: isString, is_complete: isBoolean };
const isRunEvent = shape<RunEvent>({
  sequence: isNumber,
  type: isString,
  node_id: orNull(isString),
  attempt: orNull(isNumber),
  occurred_at: isString,
});

export const page = (path: string, limit: number, cursor: string | null) =>
  `${path}?${new URLSearchParams({ limit: String(limit), ...(cursor ? { cursor } : {}) })}`;
export const runPath = (id: string) => `/runs/${encodeURIComponent(id)}`;
const stepPath = (id: string, node: string) => `${runPath(id)}/steps/${encodeURIComponent(node)}`;
const failurePath = (id: string) => `/failures/${encodeURIComponent(id)}`;

export const getWorkflows = (cursor: string | null) =>
  request(`${page("/workflows", 20, cursor)}&include_archived=true`, pageOf(isWorkflow));
/** For choices and names. */
export const getAllWorkflows = async () => {
  const all: WorkflowItem[] = [];
  let cursor: string | null = null;
  // shortcut: the first 200 workflows. Search when somebody has more.
  for (let number = 0; number < 10; number += 1) {
    const found: Page<WorkflowItem> = await getWorkflows(cursor);
    all.push(...found.items);
    cursor = found.next_cursor;
    if (!cursor) break;
  }
  return all;
};
/** The filter is a query, such as "workflow_id=…&state=failed". */
export const getRuns = (cursor: string | null, filter = "") =>
  request(`${page("/runs", 20, cursor)}${filter && `&${filter}`}`, pageOf(shape<Run>(RUN)));
/** This run and all that continue each other with it, the latest first. */
export const getChain = (id: string, cursor: string | null) =>
  request(
    `${page("/runs", 20, cursor)}&chain_of=${encodeURIComponent(id)}`,
    pageOf(shape<Run>(RUN)),
  );
export const getRun = (id: string) =>
  request(runPath(id), shape<RunWithInput>({ ...RUN, input: isObject }));
export const getSteps = (id: string, cursor: string | null, limit = 50) =>
  request(page(`${runPath(id)}/steps`, limit, cursor), pageOf(shape<Step>(STEP)));
export const getStep = (id: string, node: string) =>
  request(
    stepPath(id, node),
    shape<StepDetail>({
      ...STEP,
      attempts: listOf(isAttempt),
      inputs: listOf(shape({ ...PREVIEW, source: isString, source_port: isString })),
      input_count: isNumber,
      outputs: listOf(shape<Preview>(PREVIEW)),
    }),
  );
export const getEvents = (id: string, cursor: string | null) =>
  request(page(`${runPath(id)}/events`, 50, cursor), pageOf(isRunEvent));
export const getAttempts = (id: string, node: string, cursor: string | null) =>
  request(page(`${stepPath(id, node)}/attempts`, 20, cursor), pageOf(isAttempt));
/** The filter is a query, such as "review=open&code=timeout". */
export const getFailures = (filter: string, cursor: string | null) =>
  request(`${page("/failures", 20, cursor)}${filter && `&${filter}`}`, pageOf(isFailure));
export const getFailure = (id: string) => request(failurePath(id), isFailure);
export const saveReview = (id: string, status: ReviewStatus, note: string) =>
  request(`${failurePath(id)}/review`, isReview, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ status, note }),
  });
export const getRecovery = (id: string) => request(`${runPath(id)}/recovery`, isRecovery);
/** Repeating it is safe: each run is continued once, and 200 is the run that does so already. */
export const recoverRun = (id: string, confirm: string[]) =>
  request(`${runPath(id)}/recovery`, shape<{ id: string }>({ id: isString }), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ confirm }),
    acceptedStatuses: [200, 201],
  });
