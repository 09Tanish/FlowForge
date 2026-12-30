import { randomUUID } from "node:crypto";
import type { APIRequestContext, Page } from "@playwright/test";
import { expect, test } from "./session";
import { API } from "./workflows";

/** These need the scheduler: docker compose --profile scheduling up --build --wait */

async function publish(request: APIRequestContext) {
  const name = `Planned ${randomUUID().slice(0, 8)}`;
  const start = { id: "start", type: "core.manual_start", type_version: 1, name: "Start" };
  const created = await request.post(`${API}/workflows`, { data: { name, nodes: [start] } });
  const { id } = await created.json();
  const published = await request.post(`${API}/workflows/${id}/publish`, {
    headers: { "If-Match": '"1"' },
  });
  expect(published.status()).toBe(201);
  return { name, id: String(id) };
}

const dialog = (page: Page) => page.getByRole("dialog");
const summary = (page: Page) => page.getByRole("region", { name: "Summary" });

async function openForm(page: Page, workflowId: string) {
  await page.goto(`/schedules?workflow_id=${workflowId}`);
  await page.getByRole("button", { name: "New schedule" }).click();
  await expect(dialog(page)).toBeVisible();
}

const overflow = (page: Page) =>
  page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);

test("creates a schedule that fires, and shows its run", async ({ page, request }) => {
  test.setTimeout(150_000); // Cron can't be more often than once a minute.
  const { id, name } = await publish(request);
  await page.goto(`/workflows/${id}`);
  await page.getByRole("toolbar").getByRole("link", { name: "Schedules" }).click();
  await expect(page).toHaveURL(`/schedules?workflow_id=${id}`);
  await page.getByRole("button", { name: "New schedule" }).click();
  await dialog(page).getByLabel("Cron expression").fill("* * * * *");
  await dialog(page).getByLabel("Time zone").selectOption("Europe/Berlin");
  await dialog(page).getByLabel("Input of every run").fill('{"total": 80}');
  await dialog(page).getByRole("button", { name: "Show the next times" }).click();
  await expect(dialog(page).getByRole("list", { name: "Next times" })).toContainText(
    "(Europe/Berlin)",
  );
  await dialog(page).getByRole("button", { name: "Create the schedule" }).click();
  await expect(summary(page)).toContainText("Active");
  await expect(summary(page)).toContainText(name);
  await expect(summary(page)).toContainText("Every minute");

  const history = page.getByRole("table", { name: "Occurrences" });
  await expect(history).toContainText("Run created", { timeout: 90_000 });
  await history.getByRole("link").first().click();
  await expect(summary(page)).toContainText("Succeeded", { timeout: 30_000 });
  // The timeline of the real API.
  await expect(page.getByText(/Most of the time went into/)).toBeVisible();
  await expect(page.getByRole("table", { name: "Attempts" })).toContainText("Start");

  await page.goto(`/schedules?workflow_id=${id}`);
  const row = page.getByRole("row", { name: new RegExp(name) });
  await expect(row).toContainText("Run created");
  await row.getByRole("link", { name }).click();
  await page.getByRole("button", { name: "Delete" }).click();
  await dialog(page).getByRole("button", { name: "Delete the schedule" }).click();
  await expect(page).toHaveURL("/schedules");
});

test("pauses, resumes, changes and deletes a schedule", async ({ page, request }) => {
  const { id } = await publish(request);
  await openForm(page, id);
  await dialog(page).getByLabel("Repeat").selectOption("interval");
  await dialog(page).getByLabel("Every", { exact: true }).fill("1");
  await dialog(page).getByLabel("Unit").selectOption("day");
  await dialog(page).getByRole("button", { name: "Create the schedule" }).click();
  await expect(summary(page)).toContainText("Every day");

  await page.getByRole("button", { name: "Pause" }).click();
  await expect(summary(page)).toContainText("Somebody paused it.");
  await page.goto(`/schedules?workflow_id=${id}&enabled=false`);
  await expect(page.getByRole("table", { name: "Schedules" })).toContainText("None while paused");
  await page.getByRole("table", { name: "Schedules" }).getByRole("link").click();
  await page.getByRole("button", { name: "Resume" }).click();
  await expect(summary(page)).toContainText("Active");

  await page.getByRole("button", { name: "Change" }).click();
  await dialog(page).getByLabel("Every", { exact: true }).fill("2");
  await dialog(page).getByLabel("If a time is missed").selectOption("latest");
  await dialog(page).getByRole("button", { name: "Save the schedule" }).click();
  await expect(summary(page)).toContainText("Every 2 days");
  await expect(summary(page)).toContainText("Run once, for the latest");

  await page.getByRole("button", { name: "Delete" }).click();
  await dialog(page).getByRole("button", { name: "Delete the schedule" }).click();
  await expect(page).toHaveURL("/schedules");
});

test("says what is wrong with a schedule, also on a small screen", async ({ page, request }) => {
  await page.setViewportSize({ width: 360, height: 700 });
  const { id } = await publish(request);
  await openForm(page, id);
  await dialog(page).getByLabel("Cron expression").fill("every day");
  await dialog(page).getByRole("button", { name: "Create the schedule" }).click();
  await expect(dialog(page).getByRole("alert")).toContainText("cron:");
  await dialog(page).getByLabel("Cron expression").fill("0 9 * * *");
  await dialog(page).getByLabel("Input of every run").fill("[1]");
  await dialog(page).getByRole("button", { name: "Create the schedule" }).click();
  await expect(dialog(page).getByRole("alert").first()).toContainText("has to be an object");
  expect(await overflow(page)).toBeLessThanOrEqual(0);
  await dialog(page).getByLabel("Input of every run").fill("{}");
  await dialog(page).getByRole("button", { name: "Create the schedule" }).click();
  await expect(summary(page)).toContainText("Every day at 09:00");
  expect(await overflow(page)).toBeLessThanOrEqual(0);
  await page.goto(`/schedules?workflow_id=${id}`);
  await expect(page.getByRole("table", { name: "Schedules" })).toContainText("Every day at 09:00");
  expect(await overflow(page)).toBeLessThanOrEqual(0);
});
