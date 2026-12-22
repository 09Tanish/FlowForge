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
const isCheck = (value: unknown): value is CheckStatus => value === "ok" || value === "unavailable";

const isHealth = (body: unknown): body is Health =>
  isObject(body) && body.status === "ok" && typeof body.version === "string";
const isReadiness = (body: unknown): body is Readiness =>
  isObject(body) &&
  (body.status === "ready" || body.status === "not_ready") &&
  isObject(body.checks) &&
  isCheck(body.checks.postgres) &&
  isCheck(body.checks.redis);

export const getHealth = () => get("/health", isHealth);
/** 503 is a normal answer here: it says which dependency is down. */
export const getReadiness = () => get("/ready", isReadiness, [200, 503]);
