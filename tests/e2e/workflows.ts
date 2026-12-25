import { randomUUID } from "node:crypto";
import { expect, type APIRequestContext } from "@playwright/test";

export const API = `${process.env.E2E_API_URL ?? "http://localhost:8000"}/api/v1`;

const node = (id: string, kind: string, settings?: object) => ({
  id,
  type: `core.${kind}`,
  type_version: 1,
  name: id,
  ...(settings ? { settings } : {}),
});
export const ORDER = {
  nodes: [
    node("start", "manual_start"),
    node("check", "condition", {
      field: "total",
      operator: "greater_than",
      value: 1000,
    }),
    node("high", "pass_through"),
    node("normal", "map_fields", { fields: { accepted: "number" } }),
  ],
  edges: [
    { id: "e1", source: "start", target: "check" },
    { id: "e2", source: "check", source_port: "true", target: "high" },
    { id: "e3", source: "check", source_port: "false", target: "normal" },
  ],
};

/** Everything here is executed by the real engine. Only the start uses the API. */
export async function submit(request: APIRequestContext, definition: object, input: object) {
  const name = `Order ${randomUUID().slice(0, 8)}`;
  const created = await request.post(`${API}/workflows`, {
    data: { name, ...definition },
  });
  expect(created.status()).toBe(201);
  const { id } = await created.json();
  const publish = { headers: { "If-Match": '"1"' } };
  expect((await request.post(`${API}/workflows/${id}/publish`, publish)).status()).toBe(201);
  const run = await request.post(`${API}/workflows/${id}/runs`, {
    data: { input },
    headers: { "Idempotency-Key": randomUUID() },
  });
  expect(run.status()).toBe(201);
  return { name, id: String((await run.json()).id) };
}

/** A run that has already failed: the pages of failures look for new ones only every 15 seconds. */
export async function submitFailing(request: APIRequestContext, number = "A-1") {
  const run = await submit(request, ORDER, { number, total: "a lot" });
  const failure = async () => (await request.get(`${API}/failures/${run.id}`)).status();
  await expect.poll(failure).toBe(200);
  return run;
}

/** A start and `length` steps, one after the other: s000, s001, ... */
export function chain(length: number) {
  const names = Array.from({ length }, (_, i) => `s${String(i).padStart(3, "0")}`);
  return {
    nodes: [node("start", "manual_start"), ...names.map((name) => node(name, "pass_through"))],
    edges: names.map((target, i) => ({
      id: `e${i}`,
      source: i ? names[i - 1] : "start",
      target,
    })),
  };
}
