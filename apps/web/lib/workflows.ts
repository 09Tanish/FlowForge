/** Workflows, node types and runs as the builder needs them. All requests go through api.ts. */

import {
  ApiError,
  isBoolean,
  isIssue,
  isNumber,
  isObject,
  isString,
  listOf,
  oneOf,
  orNull,
  page,
  pageOf,
  request,
  runPath,
  shape,
  type Issue,
  type Page,
  type WorkflowItem,
} from "@/lib/api";
import type { Definition, NodeType } from "@/lib/definition";

export type Workflow = WorkflowItem & { draft: Definition };
export type Version = { version: number; published_at: string };

const isDefinition = (value: unknown): value is Definition =>
  isObject(value) &&
  isNumber(value.schema_version) &&
  isString(value.id) &&
  isString(value.name) &&
  Array.isArray(value.nodes) &&
  value.nodes.every((node) => isObject(node) && isString(node.id) && isString(node.type)) &&
  Array.isArray(value.edges) &&
  value.edges.every((edge) => isObject(edge) && isString(edge.source) && isString(edge.target));

const isWorkflow = shape<Workflow>({
  id: isString,
  name: isString,
  revision: isNumber,
  latest_version: orNull(isNumber),
  updated_at: isString,
  archived_at: orNull(isString),
  draft: isDefinition,
});

const isPort = shape<NodeType["inputs"][number]>({
  name: isString,
  data_type: isString,
  required: isBoolean,
  multiple: isBoolean,
});
const isNodeType = shape<NodeType>({
  name: isString,
  version: isNumber,
  title: isString,
  description: isString,
  is_start: isBoolean,
  is_latest: isBoolean,
  inputs: listOf(isPort),
  outputs: listOf(shape({ name: isString, data_type: isString })),
  settings_schema: isObject,
});

export type Credential = { id: string; name: string; kind: string };

const workflowPath = (id: string) => `/workflows/${encodeURIComponent(id)}`;
const json = (method: string, body: unknown, headers: Record<string, string> = {}) => ({
  method,
  headers: { "Content-Type": "application/json", ...headers },
  body: JSON.stringify(body),
});
const ifMatch = (revision: number) => ({ "If-Match": `"${revision}"` });

export const getNodeTypes = () =>
  request("/node-types", shape<{ items: NodeType[] }>({ items: listOf(isNodeType) }));
export const getCredentials = () =>
  request(
    "/credentials",
    shape<{ items: Credential[] }>({
      items: listOf(shape<Credential>({ id: isString, name: isString, kind: isString })),
    }),
  );
export const getWorkflow = (id: string) => request(workflowPath(id), isWorkflow);
export const createWorkflow = (name: string) =>
  request("/workflows", isWorkflow, { ...json("POST", { name }), acceptedStatuses: [201] });
export const updateDraft = (id: string, revision: number, changes: object) =>
  request(workflowPath(id), isWorkflow, json("PATCH", changes, ifMatch(revision)));
export const validateDraft = (id: string) =>
  request(
    `${workflowPath(id)}/validate`,
    shape<{ is_valid: boolean; issues: Issue[] }>({
      is_valid: isBoolean,
      issues: listOf(isIssue),
    }),
    { method: "POST" },
  );
export const publishDraft = (id: string, revision: number) =>
  request(
    `${workflowPath(id)}/publish`,
    shape<{ version: number; revision: number; warnings: Issue[] }>({
      version: isNumber,
      revision: isNumber,
      warnings: listOf(isIssue),
    }),
    { method: "POST", headers: ifMatch(revision), acceptedStatuses: [201] },
  );
export const archiveWorkflow = (id: string, revision: number) =>
  request(`${workflowPath(id)}/archive`, isWorkflow, {
    method: "POST",
    headers: ifMatch(revision),
  });
export const getVersions = (id: string, cursor: string | null): Promise<Page<Version>> =>
  request(
    page(`${workflowPath(id)}/versions`, 20, cursor),
    pageOf(shape<Version>({ version: isNumber, published_at: isString })),
  );
export const getVersion = (id: string, version: number) =>
  request(
    `${workflowPath(id)}/versions/${version}`,
    shape<{ version: number; definition: Definition }>({
      version: isNumber,
      definition: isDefinition,
    }),
  );
/** Repeating it with the same key never creates a second run: 200 is the one that exists. */
export const createRun = (
  id: string,
  body: { version: number; input: Record<string, unknown> },
  key: string,
) =>
  request(`${workflowPath(id)}/runs`, shape<{ id: string }>({ id: isString }), {
    ...json("POST", body, { "Idempotency-Key": key }),
    acceptedStatuses: [200, 201],
  });
export const cancelRun = (id: string) =>
  request(`${runPath(id)}/cancel`, shape<{ id: string }>({ id: isString }), { method: "POST" });

/** Where the time of a run went: docs/api/runs.md#timeline. Null means not known. */
export const PHASES = ["place", "queue", "executing", "lost", "retry", "other"] as const;
export type Phase = (typeof PHASES)[number];
export type TimelineEntry = {
  node_id: string;
  name: string;
  attempt: number;
  phase: "finished" | "waiting_for_worker" | "executing" | "waiting_for_retry";
  outcome: string | null;
  error_code: string | null;
  queue_ms: number | null;
  executing_ms: number | null;
  retry_ms: number | null;
};
export type Timing = {
  as_of: string;
  elapsed_ms: number;
  phases: Record<Phase, number>;
  work: Record<"queue" | "executing" | "lost" | "retry", number>;
  main_phase: Phase | null;
  attempts: number;
  lost_attempts: number;
  retries: number;
  items: TimelineEntry[];
  next_cursor: string | null;
};

const isTiming = shape<Timing>({
  as_of: isString,
  elapsed_ms: isNumber,
  phases: shape<Timing["phases"]>({
    place: isNumber,
    queue: isNumber,
    executing: isNumber,
    lost: isNumber,
    retry: isNumber,
    other: isNumber,
  }),
  work: shape<Timing["work"]>({
    queue: isNumber,
    executing: isNumber,
    lost: isNumber,
    retry: isNumber,
  }),
  main_phase: orNull(oneOf(...PHASES)),
  attempts: isNumber,
  lost_attempts: isNumber,
  retries: isNumber,
  items: listOf(
    shape<TimelineEntry>({
      node_id: isString,
      name: isString,
      attempt: isNumber,
      phase: oneOf("finished", "waiting_for_worker", "executing", "waiting_for_retry"),
      outcome: orNull(isString),
      error_code: orNull(isString),
      queue_ms: orNull(isNumber),
      executing_ms: orNull(isNumber),
      retry_ms: orNull(isNumber),
    }),
  ),
  next_cursor: orNull(isString),
});

export const getTiming = (id: string, cursor: string | null) =>
  request(page(`${runPath(id)}/timeline`, 50, cursor), isTiming);

/** Whether the change may have happened although no usable answer arrived. */
export const isUncertain = (error: ApiError) => !error.status || error.status >= 500;
export const asApiError = (error: unknown) =>
  error instanceof ApiError ? error : new ApiError("unexpected", String(error));
