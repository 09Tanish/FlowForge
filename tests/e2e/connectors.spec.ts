import { createHmac, randomUUID } from "node:crypto";
import type { APIRequestContext, Page } from "@playwright/test";
import { expect, signIn, test } from "./session";
import { createUser } from "./users";
import { API, ORDER } from "./workflows";

const SECRET = "e2e-token-that-must-never-be-shown";
const unique = (what: string) => `${what} ${randomUUID().slice(0, 8)}`;

async function storeCredential(request: APIRequestContext) {
  const name = unique("Fixture");
  const created = await request.post(`${API}/credentials`, {
    data: { name, kind: "bearer", secret: SECRET, allowed_hosts: ["api"] },
  });
  expect(created.status()).toBe(201);
  return { name, id: String((await created.json()).id) };
}

async function publishedWorkflow(request: APIRequestContext) {
  const name = unique("Hooked");
  const created = await request.post(`${API}/workflows`, { data: { name, ...ORDER } });
  expect(created.status()).toBe(201);
  const { id } = await created.json();
  const headers = { "If-Match": '"1"' };
  expect((await request.post(`${API}/workflows/${id}/publish`, { headers })).status()).toBe(201);
  return { name, id: String(id) };
}

/** Newest first, so what this test made is on one of the first pages. */
async function find(page: Page, name: string) {
  const row = page.getByRole("row").filter({ hasText: name });
  await expect(page.getByRole("table")).toBeVisible();
  await expect(row).toBeVisible();
  return row;
}

test("stores a credential, replaces its secret and disables it", async ({ page }) => {
  const name = unique("Billing");
  await page.goto("/credentials");
  await page.getByRole("button", { name: "New credential" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Name", { exact: true }).fill(name);
  await dialog.getByLabel("Kind").selectOption("basic");
  await dialog.getByLabel("User name").fill("shop");
  await dialog.getByLabel("Password").fill(SECRET);
  await dialog.getByLabel("Allowed hosts").fill("billing.example.com");
  await dialog.getByRole("button", { name: "Store the credential" }).click();
  await expect(page.getByText(`${name} is stored.`)).toBeVisible();
  const row = await find(page, name);
  await expect(row).toContainText("billing.example.com");
  expect(await page.content()).not.toContain(SECRET);

  await page.getByRole("button", { name: `Replace the secret of ${name}` }).click();
  await dialog.getByLabel("User name").fill("shop");
  await expect(dialog.getByLabel("Password")).toHaveValue("");
  await dialog.getByLabel("Password").fill(`${SECRET}-2`);
  await dialog.getByRole("button", { name: "Replace the secret" }).click();
  await expect(page.getByText(`The secret of ${name} is replaced.`)).toBeVisible();

  await page.getByRole("button", { name: `Disable ${name}` }).click();
  await expect(dialog).toContainText("can no longer be published");
  await dialog.getByRole("button", { name: "Disable for good" }).click();
  await expect(row).toContainText("Disabled");
  await expect(row.getByRole("button")).toHaveCount(0);
});

test("starts a run with a signed request to a new webhook", async ({ page, request }) => {
  const workflow = await publishedWorkflow(request);
  await page.goto(`/workflows/${workflow.id}`);
  await page
    .getByRole("link", { name: "Webhooks" })
    .and(page.locator("[href*=workflow_id]"))
    .click();
  await page.getByRole("button", { name: "New webhook" }).click();
  await page.getByLabel("Name", { exact: true }).fill("Shop");
  await page.getByRole("button", { name: "Create the webhook" }).click();
  const shown = page.getByRole("dialog", { name: "The signing secret" });
  const secret = await shown.getByLabel("Secret").inputValue();
  const address = await shown.getByLabel("Address").inputValue();
  expect(address).toContain("/api/v1/hooks/");
  await page.keyboard.press("Escape");
  await expect(shown).toBeVisible();
  await shown.getByRole("button", { name: "I have stored it" }).click();
  expect(await page.content()).not.toContain(secret);

  const deliver = async (key: string) => {
    const body = JSON.stringify({ number: "A-7", total: 80 });
    const time = String(Math.floor(Date.now() / 1000));
    const id = randomUUID();
    const signature = createHmac("sha256", key).update(`${time}.${id}.${body}`).digest("hex");
    // Without the token of a person, as another system would.
    const answer = await fetch(address, {
      method: "POST",
      body,
      headers: {
        "X-FlowForge-Timestamp": time,
        "X-FlowForge-Delivery": id,
        "X-FlowForge-Signature": `v1=${signature}`,
      },
    });
    return { status: answer.status, id, body: (await answer.json()) as { run_id?: string } };
  };
  const accepted = await deliver(secret);
  expect(accepted.status).toBe(202);

  await page.getByRole("link", { name: "Shop", exact: true }).first().click();
  await expect(page.getByRole("heading", { level: 1, name: "Shop" })).toBeVisible();
  const row = await find(page, accepted.id);
  await expect(row).toContainText("Succeeded", { timeout: 30_000 });
  await row.getByRole("link").click();
  await expect(page).toHaveURL(`/executions/${accepted.body.run_id}`);
  const summary = page.getByRole("region", { name: "Summary" });
  await expect(summary).toContainText("Succeeded");
  await expect(summary).toContainText("Started byA webhook");
  await page.getByRole("link", { name: "Executions", exact: true }).click();
  await expect(page.getByRole("row", { name: new RegExp(workflow.name) })).toContainText(
    "Started by: A webhook",
  );
  await page.getByRole("link", { name: "Webhooks", exact: true }).first().click();
  await page.getByRole("link", { name: "Shop", exact: true }).first().click();

  await page.getByRole("button", { name: "New secret" }).click();
  await page.getByRole("button", { name: "Replace the secret" }).click();
  const next = await shown.getByLabel("Secret").inputValue();
  await shown.getByRole("button", { name: "I have stored it" }).click();
  expect((await deliver(secret)).status).toBe(401);
  expect((await deliver(next)).status).toBe(202);
  await page.getByRole("button", { name: "Disable" }).click();
  await expect(page.getByText("every request is refused")).toBeVisible();
  expect((await deliver(next)).status).toBe(401);
});

const details = (page: Page) => page.getByRole("complementary", { name: "Details" });
const node = (page: Page, name: string) =>
  page.locator(".react-flow__node").filter({ has: page.getByTitle(name, { exact: true }) });

async function add(page: Page, type: string, name: string) {
  await page.getByRole("button", { name: `Add ${type}`, exact: true }).click();
  await details(page).getByLabel("Node name").fill(name);
  await page.getByRole("button", { name: "Fit View" }).click();
}

async function connect(page: Page, from: string, to: string) {
  await node(page, from).getByTitle(from).click();
  await details(page).getByLabel("To node").selectOption(`${to} (main)`);
  await details(page).getByRole("button", { name: "Connect", exact: true }).click();
}

async function entry(page: Page, group: RegExp, second: string, name: string, value: string) {
  const fields = details(page).getByRole("group", { name: group });
  await fields.getByRole("button", { name: "Add entry" }).click();
  await fields.getByLabel("Name 1").fill(name);
  await fields.getByLabel(`${second} 1`).fill(value);
}

test("builds a workflow with HTTP and data nodes, and runs it", async ({ page, request }) => {
  const credential = await storeCredential(request);
  const name = unique("Connected");
  await page.goto("/workflows");
  await page.getByLabel("Name of a new workflow").fill(name);
  await page.getByRole("button", { name: "New workflow" }).click();
  await expect(page.getByRole("heading", { level: 1, name })).toBeVisible();

  await add(page, "Manual start", "Start");
  await add(page, "HTTP request: read", "Read");
  await details(page).getByLabel("URL").fill("http://api:9999/orders");
  await entry(page, /Query parameters/, "Value", "page", "2");
  await entry(page, /Headers/, "Value", "Accept", "application/json");
  await details(page)
    .getByLabel(/Expected status/)
    .fill("200");
  await details(page)
    .getByLabel(/Credential/)
    .selectOption(credential.id);
  await add(page, "Get a value", "Body");
  await details(page).getByLabel("Path").fill("body");
  await add(page, "Set fields", "Prepare");
  await entry(page, /Fixed values/, "Value", "checked", "true");
  await entry(page, /Values from the input/, "Path", "first", "items.0.total");
  await add(page, "HTTP request: send", "Send");
  await details(page).getByLabel("URL").fill("http://api:9999/notes");
  await entry(page, /Body fields/, "Path", "amount", "first");
  await add(page, "Get a value", "Items");
  await details(page).getByLabel("Path").fill("body.items");
  await add(page, "Filter a list", "Large ones");
  await details(page).getByLabel("Path").fill("total");
  await details(page).getByLabel("Operator").selectOption("greater_than");
  await details(page).getByLabel("Value").fill("10");

  await connect(page, "Start", "Read");
  await connect(page, "Read", "Body");
  await connect(page, "Body", "Prepare");
  await connect(page, "Prepare", "Send");
  await connect(page, "Read", "Items");
  await connect(page, "Items", "Large ones");

  await page.getByRole("button", { name: "Publish" }).click();
  await expect(page.getByText("Published: version 1")).toBeVisible();
  await page.getByRole("button", { name: "Run", exact: true }).click();
  await page.getByRole("button", { name: "Start the run" }).click();
  await expect(page).toHaveURL(/\/executions\//);
  const summary = page.getByRole("region", { name: "Summary" });
  await expect(summary).toContainText("7 succeeded", { timeout: 30_000 });

  const output = async (step: string) => {
    const item = page
      .getByRole("region", { name: "Steps" })
      .getByRole("listitem")
      .filter({ has: page.getByRole("button", { name: new RegExp(step) }) });
    await item.getByRole("button", { name: new RegExp(step) }).click();
    return item.getByLabel("Output main");
  };
  await expect(await output("Send")).toContainText('"amount": 5');
  await expect(await output("Large ones")).toContainText('"total": 20');
  // The service sent the token back. It is replaced before anything is saved.
  await expect(await output("Body")).toContainText("***");
  expect(await page.content()).not.toContain(SECRET);

  // A credential that is disabled afterwards is named at the node that uses it.
  await request.delete(`${API}/credentials/${credential.id}`);
  await page.goto("/workflows");
  await page.getByRole("link", { name }).click();
  await page.getByRole("button", { name: "Check" }).click();
  await expect(page.getByRole("region", { name: "Issues" })).toContainText(
    "The credential doesn't exist or is disabled.",
  );
  await page.getByRole("button", { name: "Fit View" }).click();
  await node(page, "Read").getByTitle("Read").click();
  await expect(details(page)).toContainText("This credential doesn't exist or is disabled.");
});

test("lets viewers and editors do only what their role allows", async ({ page, request }) => {
  const credential = await storeCredential(request);
  const workflow = await publishedWorkflow(request);
  const made = await request.post(`${API}/workflows/${workflow.id}/webhooks`, {
    data: { name: "Existing" },
  });
  const { id } = await made.json();

  await signIn(page.request, await createUser(request, "viewer"));
  await page.goto("/credentials");
  await expect(await find(page, credential.name)).toBeVisible();
  await expect(page.getByText("needs the role admin")).toBeVisible();
  await expect(page.getByRole("button", { name: /New credential|Replace|Disable/ })).toHaveCount(0);
  await page.goto(`/webhooks/${id}`);
  await expect(page.getByText("Changing a webhook needs the role editor.")).toBeVisible();
  await expect(page.getByRole("button", { name: /Disable|New secret/ })).toHaveCount(0);
  await page.goto("/webhooks");
  await expect(page.getByRole("button", { name: "New webhook" })).toHaveCount(0);

  await signIn(page.request, await createUser(request, "editor"));
  await page.goto("/webhooks");
  await expect(page.getByRole("button", { name: "New webhook" })).toBeEnabled();
  await page.goto(`/webhooks/${id}`);
  await expect(page.getByRole("button", { name: "New secret" })).toBeVisible();
  await page.goto("/credentials");
  await expect(page.getByText("needs the role admin")).toBeVisible();
});
