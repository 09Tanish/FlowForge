import { describe, expect, it, vi } from "vitest";
import { getHealth, getReadiness } from "@/lib/api";
import { HEALTHY, readiness, stubApi } from "./helpers";

describe("API client", () => {
  it("returns typed answers from the versioned endpoints", async () => {
    stubApi({ health: HEALTHY, ready: readiness() });
    await expect(getHealth()).resolves.toEqual({ status: "ok", version: "0.1.0" });
    expect(vi.mocked(fetch).mock.calls[0]?.[0]).toBe("http://localhost:8000/api/v1/health");
  });

  it("treats a 503 from readiness as an answer", async () => {
    stubApi({ health: HEALTHY, ready: readiness("ok", "unavailable") });
    await expect(getReadiness()).resolves.toMatchObject({ checks: { redis: "unavailable" } });
  });

  it("reports an unreachable API", async () => {
    stubApi({ health: "down", ready: "down" });
    await expect(getHealth()).rejects.toMatchObject({ name: "ApiError", kind: "unreachable" });
  });

  it.each([
    ["an error status", { status: 500, body: { error: {} } }],
    ["the wrong shape", { status: 200, body: { hello: "world" } }],
  ])("rejects %s and keeps the request id", async (_, reply) => {
    stubApi({ health: reply, ready: reply });
    const expected = { kind: "unexpected", status: reply.status, requestId: "req-1" };
    await expect(getHealth()).rejects.toMatchObject(expected);
    await expect(getReadiness()).rejects.toMatchObject(expected);
  });

  it("rejects an answer that is not JSON", async () => {
    vi.stubGlobal("fetch", async () => new Response("<html>"));
    await expect(getHealth()).rejects.toMatchObject({ kind: "unexpected" });
  });
});
