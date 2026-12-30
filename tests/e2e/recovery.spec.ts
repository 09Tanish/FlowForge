import type { APIRequestContext, Page } from "@playwright/test";
import { expect, test } from "./session";
import { API, chain, submit, submitFailing } from "./workflows";

// Needs a stack with API_RETRIES_ENABLED=true: E2E_RECOVERY=1 npm test
// The built-in nodes have no effects outside FlowForge, so none of them needs a confirmation. That
// is tested in apps/web/tests and tests/demos/recover.py.

/** A run that was cancelled after some of its 200 steps. */
async function submitCancelled(request: APIRequestContext) {
  const run = await submit(request, chain(200), { number: "A-1" });
  const read = async () => (await request.get(`${API}/runs/${run.id}`)).json();
  await expect.poll(async () => (await read()).step_counts.succeeded ?? 0).toBeGreaterThan(1);
  await request.post(`${API}/runs/${run.id}/cancel`);
  await expect.poll(async () => (await read()).state).toBe("cancelled");
  return { ...run, done: Number((await read()).step_counts.succeeded) };
}
const summary = (page: Page) => page.getByRole("region", { name: "Summary" });
const links = (page: Page) =>
  page.getByRole("region", { name: "Executions that continue each other" }).getByRole("listitem");

test("continues a cancelled run, only with the keyboard", async ({ page, request }) => {
  const run = await submitCancelled(request);
  await page.goto(`/executions/${run.id}`);
  const open = page.getByRole("button", { name: "Continue in a new run" });
  await open.press("Enter");
  const dialog = page.getByRole("dialog", {
    name: "Continue this execution in a new run?",
  });
  await expect(dialog).toContainText(`${run.name}, version 1`);
  await expect(dialog).toContainText(`Reused${run.done} step`);
  await expect(dialog).toContainText(`Pending${201 - run.done} step`);
  await page.keyboard.press("Escape");
  await expect(dialog).toBeHidden();
  await expect(open).toBeFocused();
  await open.press("Enter");
  await dialog.getByRole("button", { name: "Start the new run" }).press("Enter");

  await expect(page).not.toHaveURL(new RegExp(run.id));
  await expect(summary(page)).toContainText(`Continues ${run.id}`);
  const counts = `${201 - run.done} succeeded, ${run.done} reused`;
  await expect(summary(page)).toContainText(counts, { timeout: 60_000 });
  const first = page.getByRole("listitem").filter({ hasText: "s000" }).first();
  await expect(first).toContainText(`Its result comes from ${run.id.slice(0, 8)}`);
  await first.getByRole("button", { name: /s000/ }).press("Enter");
  await expect(page.getByLabel("Output main")).toContainText('"number": "A-1"');

  await expect(links(page)).toHaveCount(2);
  await links(page).nth(1).getByRole("link").press("Enter");
  await expect(page).toHaveURL(`/executions/${run.id}`);
  await expect(summary(page)).toContainText("Continued in");
  await expect(page.getByText("It is continued already")).toBeVisible();
  await expect(page.getByRole("button", { name: "Continue in a new run" })).toHaveCount(0);
});

test("finds the new run after an answer that got lost", async ({ page, request }) => {
  const run = await submitFailing(request);
  await page.goto(`/failures/${run.id}`);
  await page.getByRole("button", { name: "Continue in a new run" }).click();
  // The API does it, but nobody hears about it.
  await page.route("**/recovery", async (route) => {
    if (route.request().method() === "POST") await route.fetch();
    await route.abort();
  });
  await page.getByRole("button", { name: "Start the new run" }).click();
  await expect(page.getByRole("alert").filter({ hasText: "it isn't certain" })).toBeVisible();
  await page.unroute("**/recovery");
  await page.getByRole("button", { name: "Start the new run" }).click();
  await expect(page).toHaveURL(/\/executions\//);
  const all = await (await request.get(`${API}/runs?chain_of=${run.id}`)).json();
  expect(all.items).toHaveLength(2);
  await expect(page).toHaveURL(`/executions/${all.items[0].id}`);
  await expect(summary(page)).toContainText("Failed");

  await page.goto("/failures?recovered=true");
  await expect(page.getByLabel("Continued")).toHaveValue("true");
  const row = page.getByRole("row").filter({ hasText: run.id.slice(0, 8) });
  await expect(row).toContainText(`Continued in ${all.items[0].id.slice(0, 8)}`);
});

for (const width of [360, 768, 1280]) {
  test(`fits a screen ${width} pixels wide`, async ({ page, request }) => {
    const run = await submitFailing(request, "x".repeat(300));
    await page.setViewportSize({ width, height: 800 });
    const fits = async () =>
      expect(
        await page.evaluate(
          () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
        ),
      ).toBe(0);
    await page.goto(`/failures/${run.id}`);
    await page.getByRole("button", { name: "Continue in a new run" }).click();
    const dialog = page.getByRole("dialog");
    const start = dialog.getByRole("button", { name: "Start the new run" });
    await start.scrollIntoViewIfNeeded();
    await expect(start).toBeInViewport();
    expect(await dialog.evaluate((it) => it.scrollWidth - it.clientWidth)).toBe(0);
    await fits();
    await start.click();
    await expect(links(page)).toHaveCount(2);
    await fits();
  });
}
