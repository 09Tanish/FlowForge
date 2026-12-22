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
