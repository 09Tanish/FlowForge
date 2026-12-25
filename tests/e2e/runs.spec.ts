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

/** A run that has already failed: the pages of failures look for new ones only every 15 seconds. */
async function submitFailing(request: APIRequestContext, number = "A-1") {
  const run = await submit(request, ORDER, { number, total: "a lot" });
  const failure = async () => (await request.get(`${API}/failures/${run.id}`)).status();
  await expect.poll(failure).toBe(200);
  return run;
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

test("reviews a failed run, only with the keyboard", async ({ page, request }) => {
  const run = await submit(request, ORDER, { number: "A-1", total: "a lot" });
  await page.goto(`/executions/${run.id}`);
  await page.getByRole("link", { name: "Failure and review" }).press("Enter");
  await expect(page).toHaveURL(`/failures/${run.id}`);
  await expect(page.getByRole("heading", { level: 1, name: run.name })).toBeVisible();
  const step = page.getByRole("listitem").filter({ hasText: "core.condition" });
  await expect(step).toContainText("The field 'total' isn't a number");
  await expect(step).toContainText("This kind of failure isn't tried again.");
  await page.getByRole("button", { name: "Show the attempts of check" }).press("Enter");
  await expect(page.getByRole("list", { name: "Attempts, newest first" })).toContainText(
    "1: failed, started",
  );

  await expect(page.getByText("Not reviewed yet")).toBeVisible();
  await page.getByLabel("Status").focus();
  await page.keyboard.type("Inv");
  await page.keyboard.press("Tab");
  await page.keyboard.type("Asked the sender.");
  await page.keyboard.press("Tab");
  await page.keyboard.press("Enter");
  await expect(page.getByText("The review is saved.")).toBeVisible();
  await page.reload();
  await expect(page.getByLabel("Note")).toHaveValue("Asked the sender.");
  await expect(page.getByText(/^Last changed/)).toBeVisible();

  // The run itself is as before.
  await page.getByRole("link", { name: /Execution with its data/ }).click();
  await expect(summary(page)).toContainText("Failed");
});

test("finds a failure with filters that stay in the address", async ({ page, request }) => {
  const run = await submitFailing(request);
  const good = await submit(request, ORDER, { number: "A-1", total: 80 });
  await page.goto("/failures");
  const row = page.getByRole("row", { name: new RegExp(run.name) });
  await expect(row).toContainText("check: The field 'total' isn't a number");
  await expect(row).toContainText("Open");
  await expect(page.getByText(good.name)).toHaveCount(0);

  await page.getByLabel("Review").selectOption("Open");
  await page.getByLabel("Not tried again because").selectOption("permanent");
  await page.getByLabel("Error code").selectOption("invalid_input_type");
  await expect(page).toHaveURL("/failures?review=open&reason=permanent&code=invalid_input_type");
  await expect(row).toBeVisible();
  await page.getByLabel("Error code").selectOption("timeout");
  await expect(page.getByText("No failure fits these filters")).toBeVisible();
  await page.getByLabel("Error code").selectOption("All");
  await page.reload();
  await expect(page.getByLabel("Review")).toHaveValue("open");
  await expect(page.getByLabel("Error code")).toHaveValue("");
  await row.getByRole("link").click();

  await page.getByRole("link", { name: "All failures of this workflow" }).click();
  await expect(page).toHaveURL(/\?workflow_id=/);
  await expect(page.getByRole("row")).toHaveCount(2);
  await expect(row).toBeVisible();
  await page.getByRole("button", { name: "Show all workflows" }).click();
  await expect(page).toHaveURL("/failures");
});

test("keeps a review that couldn't be saved", async ({ page, request }) => {
  const run = await submitFailing(request);
  await page.goto(`/failures/${run.id}`);
  await page.getByLabel("Status").selectOption("Ignored");
  await page.getByLabel("Note").fill("Only a test.");
  await page.route("**/review", (route) => route.abort());
  await page.getByRole("button", { name: "Save the review" }).click();
  await expect(page.getByText("it isn't certain whether the review was saved")).toBeVisible();
  await page.unroute("**/review");
  await page.getByRole("button", { name: "Save the review" }).click();
  await expect(page.getByText("The review is saved.")).toBeVisible();
  const saved = await request.get(`${API}/failures/${run.id}`);
  expect((await saved.json()).review).toMatchObject({ status: "ignored", note: "Only a test." });
});

test("says when a failure doesn't exist", async ({ page, request }) => {
  const good = await submit(request, ORDER, { number: "A-1", total: 80 });
  for (const id of [randomUUID(), good.id]) {
    await page.goto(`/failures/${id}`);
    await expect(page.getByRole("heading", { name: /no failed execution/ })).toBeVisible();
  }
});

for (const width of [360, 768, 1280]) {
  test(`lists and details fit a screen ${width} pixels wide`, async ({ page, request }) => {
    const run = await submitFailing(request, "x".repeat(300));
    await page.setViewportSize({ width, height: 800 });
    const failure = `/failures/${run.id}`;
    const note = "x".repeat(2000);
    await request.put(`${API}${failure}/review`, { data: { status: "resolved", note } });
    const pages = ["/workflows", "/executions", `/executions/${run.id}`];
    for (const path of [...pages, "/failures", failure]) {
      await page.goto(path);
      await expect(page.getByText(run.name).first()).toBeVisible();
      if (path === failure) {
        await page.getByRole("button", { name: /Show the attempts/ }).click();
        await expect(page.getByRole("list", { name: /Attempts/ })).toBeVisible();
      }
      if (path === `/executions/${run.id}`) {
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
