import { randomUUID } from "node:crypto";
import type { Page } from "@playwright/test";
import { expect, test } from "./session";
import { API, submit } from "./workflows";

const node = (page: Page, name: string) =>
  page.locator(".react-flow__node").filter({ has: page.getByTitle(name, { exact: true }) });
const details = (page: Page) => page.getByRole("complementary", { name: "Details" });
const fit = (page: Page) => page.getByRole("button", { name: "Fit View" }).click();

async function create(page: Page) {
  const name = `Built ${randomUUID().slice(0, 8)}`;
  await page.goto("/workflows");
  await page.getByLabel("Name of a new workflow").fill(name);
  await page.getByRole("button", { name: "New workflow" }).click();
  await expect(page.getByRole("heading", { level: 1, name })).toBeVisible();
  return { name, id: page.url().split("/").at(-1)! };
}

async function add(page: Page, type: string, name: string) {
  await page.getByRole("button", { name: `Add ${type}` }).click();
  await details(page).getByLabel("Node name").fill(name);
  await fit(page);
}

async function connect(page: Page, from: string, to: string, output?: string) {
  await node(page, from).getByTitle(from).click();
  if (output) await details(page).getByLabel("From output").selectOption(output);
  await details(page).getByLabel("To node").selectOption(`${to} (main)`);
  await details(page).getByRole("button", { name: "Connect", exact: true }).click();
}

async function run(page: Page) {
  await page.getByRole("button", { name: "Run", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "Run the workflow" });
  await dialog.getByRole("button", { name: "Start the run" }).click();
  await expect(page).toHaveURL(/\/executions\//);
  const summary = page.getByRole("region", { name: "Summary" });
  await expect(summary).toContainText("Succeeded", { timeout: 30_000 });
}

test("builds the order review visually, and runs both branches", async ({ page }) => {
  const problems: string[] = [];
  page.on("pageerror", (error) => problems.push(error.message));
  const { id } = await create(page);

  await add(page, "Manual start", "Start");
  // Dragged from the library onto the graph.
  await page
    .getByRole("button", { name: "Add Constant value" })
    .dragTo(page.locator(".react-flow__pane"), { targetPosition: { x: 420, y: 120 } });
  await details(page).getByLabel("Node name").fill("Example order");
  const value = details(page).getByLabel("Value");
  await value.fill('{"number": "A-1001", "total": 1250}');
  await add(page, "Condition", "Above 1000?");
  await details(page).getByLabel("Field").fill("total");
  await details(page).getByLabel("Operator").selectOption("greater_than");
  await details(page).getByLabel("Value").fill("1000");
  await add(page, "Choose and rename fields", "Prepare the review");
  await details(page).getByRole("button", { name: "Add entry" }).click();
  await details(page).getByLabel("Name 1").fill("order");
  await details(page).getByLabel("Field 1").fill("number");
  await add(page, "Merge", "Bring both paths together");
  await add(page, "Pass through", "Record");

  // One connection by dragging from port to port, the others through the form.
  await node(page, "Start")
    .getByLabel("Start: main output port")
    .dragTo(node(page, "Example order").getByLabel("Example order: main input port"));
  await expect(page.locator(".react-flow__edge")).toHaveCount(1);
  await connect(page, "Example order", "Above 1000?");
  await connect(page, "Above 1000?", "Prepare the review", "true");
  await connect(page, "Above 1000?", "Bring both paths together", "false");
  await connect(page, "Prepare the review", "Bring both paths together");
  await connect(page, "Bring both paths together", "Record");
  await expect(page.locator(".react-flow__edge")).toHaveCount(6);

  await page.getByRole("button", { name: "Save", exact: true }).click();
  await expect(page.getByText("All changes saved")).toBeVisible();
  await page.reload();
  await expect(page.locator(".react-flow__node")).toHaveCount(6);
  await expect(page.locator(".react-flow__edge")).toHaveCount(6);
  await node(page, "Above 1000?").getByTitle("Above 1000?").click();
  await expect(details(page).getByLabel("Value")).toHaveValue("1000");

  await page.getByRole("button", { name: "Check" }).click();
  await expect(page.getByRole("region", { name: "Issues" })).toContainText("Ready to publish");
  await page.getByRole("button", { name: "Publish" }).click();
  await expect(page.getByText("Published: version 1")).toBeVisible();

  await run(page);
  const summary = page.getByRole("region", { name: "Summary" });
  await expect(summary).toContainText("6 succeeded");
  const graph = page.getByRole("region", { name: "Graph" });
  await expect(graph.locator(".react-flow__node")).toHaveCount(6);
  await expect(node(page, "Prepare the review")).toContainText("Succeeded");
  const timing = page.getByRole("region", { name: "Timeline" });
  await expect(timing).toBeVisible();

  await page.goto(`/workflows/${id}`);
  // A saved graph opens at a readable size, which can leave nodes out of view.
  await page.getByRole("button", { name: "Fit View" }).click();
  await node(page, "Example order").getByTitle("Example order").click();
  await value.fill('{"number": "A-1002", "total": 80}');
  await page.getByRole("button", { name: "Publish" }).click();
  await expect(page.getByText("Published: version 2")).toBeVisible();
  await run(page);
  await expect(summary).toContainText("5 succeeded, 1 skipped");
  await expect(node(page, "Prepare the review")).toContainText("Skipped");
  await node(page, "Record").getByTitle("Record").click();
  const selected = page.getByRole("list", { name: "Selected step" });
  await selected.getByRole("button", { name: /Record/ }).click();
  await expect(selected.getByLabel("Output main")).toContainText('"total": 80');

  // The first version can still be seen, and copied into the draft.
  await page.goto(`/workflows/${id}`);
  await page.getByRole("button", { name: "Versions" }).click();
  await page.getByRole("button", { name: "Open version 1" }).click();
  await expect(page.getByText("Version 1, read only")).toBeVisible();
  await node(page, "Example order").getByTitle("Example order").click();
  await expect(value).toHaveValue(/1250/);
  await expect(value).toBeDisabled();
  await page.getByRole("button", { name: "Copy this version into the draft" }).click();
  await page.getByRole("button", { name: "Copy into the draft" }).click();
  await expect(page.getByText("● Unsaved changes")).toBeVisible();
  page.once("dialog", (dialog) => void dialog.dismiss());
  await page.getByRole("link", { name: "All workflows" }).click();
  await expect(page).toHaveURL(`/workflows/${id}`);

  // The list of executions can be narrowed to this workflow and a state.
  page.once("dialog", (dialog) => void dialog.accept());
  await page.getByRole("link", { name: "Executions" }).click();
  await page.getByRole("combobox", { name: "Workflow" }).selectOption(id);
  await expect(page.getByRole("row")).toHaveCount(3);
  await page.getByRole("combobox", { name: "State" }).selectOption("failed");
  await expect(page.getByText("No execution fits")).toBeVisible();
  expect(problems).toEqual([]);
});

test("moves and undoes a node with the keyboard", async ({ page }) => {
  await create(page);
  await page.getByRole("button", { name: "Add Manual start" }).press("Enter");
  const start = node(page, "Manual start");
  const before = await start.getAttribute("style");
  await start.press("ArrowRight");
  await expect(start).not.toHaveAttribute("style", before!);
  await page.getByRole("button", { name: "Undo" }).press("Enter");
  await expect(start).toHaveAttribute("style", before!);

  await page.getByRole("button", { name: "Add Pass through" }).press("Enter");
  await start.focus();
  await page.keyboard.press("Enter");
  await details(page).getByLabel("To node").focus();
  await page.keyboard.type("Pass");
  await details(page).getByRole("button", { name: "Connect", exact: true }).press("Enter");
  await expect(page.locator(".react-flow__edge")).toHaveCount(1);
  await expect(page.getByRole("status").filter({ hasText: "Connected." })).toBeVisible();

  const second = node(page, "Pass through");
  await second.focus();
  await page.keyboard.press("Enter");
  await page.keyboard.press("Delete");
  await expect(page.locator(".react-flow__node")).toHaveCount(1);
  await page.keyboard.press("Control+z");
  await expect(page.locator(".react-flow__node")).toHaveCount(2);
  await page.keyboard.press("Control+Shift+z");
  await expect(page.locator(".react-flow__node")).toHaveCount(1);
  await page.getByRole("button", { name: "Save", exact: true }).press("Enter");
  await expect(page.getByText("All changes saved")).toBeVisible();
  await page.getByRole("button", { name: "Publish" }).press("Enter");
  await expect(page.getByText("Published: version 1")).toBeVisible();
});

test("never overwrites what somebody else saved", async ({ page, context, request }) => {
  const { id, name } = await create(page);
  const other = await context.newPage();
  await other.goto(`/workflows/${id}`);
  await other.getByLabel("Name", { exact: true }).fill(`${name} theirs`);
  await other.getByRole("button", { name: "Save", exact: true }).click();
  await expect(other.getByText("All changes saved")).toBeVisible();

  await page.getByLabel("Name", { exact: true }).fill(`${name} mine`);
  await page.getByRole("button", { name: "Save", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "Somebody else has saved this workflow" });
  await expect(dialog).toContainText(`${name} theirs`);
  await dialog.getByRole("button", { name: "Keep editing" }).click();
  await expect(page.getByText("● Unsaved changes")).toBeVisible();
  const saved = async () =>
    (await (await request.get(`${API}/workflows/${id}`)).json()).name as string;
  expect(await saved()).toBe(`${name} theirs`);

  await page.getByRole("button", { name: "Save", exact: true }).click();
  await dialog.getByRole("button", { name: "Save mine over it" }).click();
  expect(await saved()).toBe(`${name} theirs`);
  await dialog.getByRole("button", { name: "Yes, replace the other version" }).click();
  await expect(page.getByText("All changes saved")).toBeVisible();
  expect(await saved()).toBe(`${name} mine`);
});

test("archives only after a confirmation", async ({ page }) => {
  const { name } = await create(page);
  await page.goto("/workflows");
  const row = page.getByRole("row", { name: new RegExp(name) });
  await row.getByRole("button", { name: `Archive ${name}` }).click();
  await page.getByRole("button", { name: "Keep it" }).click();
  await expect(row).toContainText("Draft only");
  await row.getByRole("button", { name: `Archive ${name}` }).click();
  await page.getByRole("button", { name: "Archive the workflow" }).click();
  await expect(row).toContainText("Archived");
});

test("can be used on a screen 360 pixels wide", async ({ page, request }) => {
  const overflow = () =>
    page.evaluate(
      () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
    );
  await page.setViewportSize({ width: 360, height: 740 });
  await create(page);
  await page.getByRole("button", { name: "Add node" }).click();
  await page.getByRole("button", { name: "Add Constant value" }).click();
  await page.getByRole("button", { name: "Details" }).click();
  await expect(details(page).getByLabel("Node name")).toBeVisible();
  await details(page).getByLabel("Value").fill("1");
  expect(await overflow()).toBe(0);
  await page.getByRole("button", { name: "Close details" }).click();
  expect(await overflow()).toBe(0);

  const run = await submit(request, { nodes: [START], edges: [] }, { text: "x".repeat(200) });
  await page.goto(`/executions/${run.id}`);
  await expect(page.getByRole("region", { name: "Summary" })).toContainText("Succeeded");
  await expect(page.getByRole("region", { name: "Graph" }).locator(".react-flow")).toBeVisible();
  expect(await overflow()).toBe(0);
});

const START = { id: "start", type: "core.manual_start", type_version: 1, name: "Start" };
