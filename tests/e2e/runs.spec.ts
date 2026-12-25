import { randomUUID } from "node:crypto";
import { expect, test, type APIRequestContext, type Page } from "@playwright/test";

const API = `${process.env.E2E_API_URL ?? "http://localhost:8000"}/api/v1`;

const node = (id: string, kind: string, settings?: object) => ({
  id,
  type: `core.${kind}`,
  type_version: 1,
  name: id,
  ...(settings ? { settings } : {}),
});
const ORDER = {
  nodes: [
    node("start", "manual_start"),
    node("check", "condition", { field: "total", operator: "greater_than", value: 1000 }),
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
async function submit(request: APIRequestContext, definition: object, input: object) {
  const name = `Order ${randomUUID().slice(0, 8)}`;
  const created = await request.post(`${API}/workflows`, { data: { name, ...definition } });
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

const summary = (page: Page) => page.getByRole("region", { name: "Summary" });

test("shows a real run from the list to the data of a step", async ({ page, request }) => {
  const run = await submit(request, ORDER, { number: "A-1", total: 80 });

  await page.goto("/workflows");
  const workflow = page.getByRole("row", { name: new RegExp(run.name) });
  await expect(workflow).toContainText("Published");

  await page.getByRole("link", { name: "Executions" }).click();
  const row = page.getByRole("row", { name: new RegExp(run.name) });
  await expect(row).toContainText("Succeeded");
  await expect(row).toContainText("3 succeeded, 1 skipped");
  await row.getByRole("link").click();

  await expect(page).toHaveURL(`/executions/${run.id}`);
  await expect(page.getByRole("heading", { level: 1, name: run.name })).toBeVisible();
  await expect(page.getByText("The execution took a different path.")).toHaveCount(1);
  await page.getByRole("button", { name: /normal/ }).press("Enter");
  await expect(page.getByLabel("Output main")).toContainText('"accepted": "A-1"');
  await expect(page.getByLabel("From check, output false")).toContainText('"total": 80');
  await expect(page.getByText("normal: succeeded")).toBeVisible();
});

test("explains why a run failed", async ({ page, request }) => {
  const run = await submit(request, ORDER, { number: "A-1", total: "a lot" });
  await page.goto(`/executions/${run.id}`);
  await expect(summary(page)).toContainText("Failed");
  await expect(page.getByText("The field 'total' isn't a number")).toBeVisible();
  await expect(page.getByText("invalid_input_type")).toBeVisible();
});

test("follows a run until it ends, without a reload", async ({ page, request }) => {
  const names = Array.from({ length: 200 }, (_, i) => `s${String(i).padStart(3, "0")}`);
  const long = {
    nodes: [node("start", "manual_start"), ...names.map((name) => node(name, "pass_through"))],
    edges: names.map((target, i) => ({
      id: `e${i}`,
      source: i ? names[i - 1] : "start",
      target,
    })),
  };
  const run = await submit(request, long, {});
  await page.goto(`/executions/${run.id}`);
  await expect(summary(page)).toContainText(/Pending|Running/);
  await expect(summary(page)).toContainText("201 succeeded", { timeout: 60_000 });
  const steps = page.getByRole("region", { name: "Steps" });
  await expect(steps.getByText("Page 1")).toBeVisible();
  await steps.getByRole("button", { name: "Next" }).click();
  await expect(steps.getByText("Page 2")).toBeVisible();
  await expect(steps.getByRole("button", { name: /s050/ })).toBeVisible();
});

test("says when an execution doesn't exist", async ({ page }) => {
  await page.goto(`/executions/${randomUUID()}`);
  await expect(page.getByRole("heading", { name: /no execution with this ID/ })).toBeVisible();
});

test("keeps the list when the API goes away", async ({ page, request }) => {
  const run = await submit(request, ORDER, { number: "A-1", total: 80 });
  await page.goto("/executions");
  await expect(page.getByText(run.name)).toBeVisible();
  await page.route("**/api/v1/runs**", (route) => route.abort());
  await expect(page.getByText("The executions may be out of date")).toBeVisible({
    timeout: 20_000,
  });
  await expect(page.getByText(run.name)).toBeVisible();
  await page.unroute("**/api/v1/runs**");
  await page.getByRole("button", { name: "Try again" }).click();
  await expect(page.getByText("The executions may be out of date")).toBeHidden();
});

// The built-in nodes can't fail temporarily, and format 2 is switched off here. So the answers of a
// real run are changed on their way to the browser. The rest is tested in tests/integration.
test("shows on a small screen what waits for a retry", async ({ page, request }) => {
  const run = await submit(request, ORDER, { number: "A-1", total: "a lot" });
  await page.goto(`/executions/${run.id}`);
  await expect(summary(page)).toContainText("Failed");
  await page.route(`**/api/v1/runs/${run.id}`, async (route) => {
    const response = await route.fetch();
    const step_counts = { succeeded: 1, waiting: 1, pending: 2 };
    const deadline_at = "2030-01-02T11:00:00Z";
    await route.fulfill({
      response,
      json: { ...(await response.json()), state: "running", deadline_at, step_counts },
    });
  });
  await page.route(`**/api/v1/runs/${run.id}/steps?**`, async (route) => {
    const response = await route.fetch();
    const { items, next_cursor } = await response.json();
    const [check, ...others] = items;
    const waiting = { ...check, state: "waiting", retries: 1, retry_at: "2030-01-02T10:00:00Z" };
    waiting.last_attempt = { ...check.last_attempt, outcome: "retry_scheduled", reason: null };
    await route.fulfill({ response, json: { items: [waiting, ...others], next_cursor } });
  });
  await page.setViewportSize({ width: 360, height: 740 });
  await page.reload();
  await expect(summary(page)).toContainText("1 succeeded, 1 waiting, 2 pending");
  await expect(summary(page)).toContainText("Deadline2 Jan 2030");
  const step = page.getByRole("listitem").filter({ hasText: "core.condition" });
  await expect(step.getByText("Waiting", { exact: true })).toBeVisible();
  await expect(step).toContainText("The next one is due at 2 Jan 2030");
  await page.getByRole("button", { name: /check/ }).press("Enter");
  await expect(page.getByLabel("From start")).toBeVisible();
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(overflow).toBe(0);
});

for (const width of [360, 768, 1280]) {
  test(`lists and details fit a screen ${width} pixels wide`, async ({ page, request }) => {
    const run = await submit(request, ORDER, { number: "x".repeat(300), total: "y" });
    await page.setViewportSize({ width, height: 800 });
    for (const path of ["/workflows", "/executions", `/executions/${run.id}`]) {
      await page.goto(path);
      await expect(page.getByText(run.name).first()).toBeVisible();
      if (path.endsWith(run.id)) {
        await page.getByRole("button", { name: /check/ }).click();
        await expect(page.getByLabel("From start")).toBeVisible();
      }
      const overflow = await page.evaluate(
        () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
      );
      expect(overflow, path).toBe(0);
    }
  });
}
