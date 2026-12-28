import { randomUUID } from "node:crypto";
import type { Page } from "@playwright/test";
import { admin, anonymous, expect, signIn, test } from "./session";
import { createUser, PASSWORD, post, unique } from "./users";
import { API } from "./workflows";

async function fillSignIn(page: Page, { name, password }: { name: string; password: string }) {
  await page.getByLabel("Name", { exact: true }).fill(name);
  await page.getByLabel("Password", { exact: true }).fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
}

/** Users are listed by name, 20 a page. */
async function userRow(page: Page, name: string) {
  const row = page.getByRole("row").filter({ hasText: name });
  await expect(page.getByRole("table", { name: "Users" })).toBeVisible();
  // Each page has to be there before it is searched, or it is skipped.
  for (let number = 1; !(await row.isVisible()); number += 1) {
    await page.getByRole("button", { name: "Next" }).click();
    await expect(page.getByText(`Page ${number + 1}`, { exact: true })).toBeVisible();
    await expect(page.getByRole("table", { name: "Users" })).toBeVisible();
  }
  return row;
}

const account = (page: Page) => page.getByRole("button", { name: /^Account:/ });

anonymous("signs in, stays signed in after a reload, and signs out", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { level: 1, name: "Sign in" })).toBeVisible();
  await expect(page.getByRole("navigation", { name: "Main" })).toHaveCount(0);
  await fillSignIn(page, { name: admin().name, password: "not the password at all" });
  await expect(page.getByRole("main").getByRole("alert")).toHaveText("Name or password is wrong.");

  await fillSignIn(page, admin());
  await expect(account(page)).toBeVisible();
  const stored = await page.evaluate(() => JSON.stringify([localStorage, sessionStorage]));
  expect(stored).not.toContain("eyJ");
  await page.reload();
  await expect(account(page)).toBeVisible();

  await account(page).click();
  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Sign in" })).toBeVisible();
  await page.reload();
  await expect(page.getByRole("heading", { level: 1, name: "Sign in" })).toBeVisible();
});

test("requires a new password before anything else", async ({ page, request }) => {
  const user = await createUser(request, "editor", true);
  await page.context().clearCookies();
  await page.goto("/workflows");
  await fillSignIn(page, user);

  await expect(page.getByRole("heading", { name: "Choose a new password" })).toBeVisible();
  await expect(page.getByRole("navigation", { name: "Main" })).toHaveCount(0);
  await page.getByLabel("Current password").fill(user.password);
  await page.getByLabel("New password", { exact: true }).fill("too short");
  await page.getByLabel("New password again").fill("too short");
  await page.getByRole("button", { name: "Change password" }).click();
  await expect(page.getByRole("main").getByRole("alert")).toContainText("12");

  await page.getByLabel("New password", { exact: true }).fill(PASSWORD);
  await page.getByLabel("New password again").fill(PASSWORD);
  await page.getByRole("button", { name: "Change password" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Workflows" })).toBeVisible();
});

test("offers a viewer nothing that changes anything", async ({ page, request }) => {
  const created = await request.post(`${API}/workflows`, {
    data: { name: `Read me ${randomUUID().slice(0, 8)}`, nodes: [], edges: [] },
  });
  const { id } = await created.json();
  const viewer = await createUser(request, "viewer");
  await signIn(page.request, viewer);

  await page.goto("/workflows");
  await expect(page.getByRole("table", { name: "Workflows" })).toBeVisible();
  await expect(page.getByRole("button", { name: /New workflow|^Archive / })).toHaveCount(0);
  await expect(page.getByRole("link", { name: "Users" })).toHaveCount(0);
  await expect(page.getByRole("link", { name: "Audit log" })).toHaveCount(0);

  await page.goto(`/workflows/${id}`);
  await expect(page.getByText("Changing it needs the role editor")).toBeVisible();
  await expect(page.getByRole("button", { name: "Check" })).toBeVisible();
  await expect(
    page.getByRole("button", { name: /^(Save|Publish|Run|Undo|Redo|Add node)$/ }),
  ).toHaveCount(0);

  await page.goto("/schedules");
  await expect(page.getByText("Creating a schedule needs the role editor.")).toBeVisible();
  await expect(page.getByRole("button", { name: "New schedule" })).toHaveCount(0);

  await page.goto("/users");
  await expect(page.getByText("This page is for administrators.")).toBeVisible();
});

test("creates and disables a user, and notes it in the audit log", async ({ page, browser }) => {
  const name = unique("operator");
  await page.goto("/users");
  await page.getByRole("button", { name: "New user" }).click();
  const dialog = page.getByRole("dialog", { name: "New user" });
  await dialog.getByLabel("Name", { exact: true }).fill(name);
  await dialog.getByLabel("Role").selectOption("operator");
  await dialog.getByLabel("Temporary password").fill(PASSWORD);
  await dialog.getByRole("button", { name: "Create the user" }).click();
  await expect(page.getByText(`${name} is created.`)).toBeVisible();

  await page.getByRole("button", { name: "New user" }).click();
  await dialog.getByLabel("Name", { exact: true }).fill(name);
  await dialog.getByLabel("Temporary password").fill(PASSWORD);
  await dialog.getByRole("button", { name: "Create the user" }).click();
  await expect(dialog.getByRole("alert")).toHaveText("A user has this name already.");
  await dialog.getByRole("button", { name: "Cancel" }).click();

  const row = await userRow(page, name);
  await page.getByRole("button", { name: `Disable of ${name}` }).click();
  await page.getByRole("button", { name: "Disable the user" }).click();
  await expect(row).toContainText("Disabled");

  const theirs = await browser.newContext();
  const refused = await theirs.request.post(`${API}/auth/sign-in`, {
    data: { name, password: PASSWORD },
  });
  expect(refused.status()).toBe(401);
  await theirs.close();

  await page.getByRole("link", { name: "Audit log" }).click();
  await page.getByLabel("Changed by").selectOption({ label: admin().name });
  const entry = page
    .getByRole("row")
    .filter({ hasText: "disabled: true" })
    .filter({ hasText: name });
  await expect(entry).toContainText("Changed a user");
  await entry.getByRole("button", { name: /^Only this/ }).click();
  await expect(page).toHaveURL(/target_id=/);
  await expect(page.getByText("Created a user")).toBeVisible();
});

test("changes a role, enables a user and sets a password", async ({ page, request }) => {
  const user = await createUser(request, "viewer");
  expect(
    (await request.patch(`${API}/users/${user.id}`, { data: { disabled: true } })).status(),
  ).toBe(200);
  await page.goto("/users");
  const row = await userRow(page, user.name);

  await page.getByRole("button", { name: `Enable of ${user.name}` }).click();
  await page.getByRole("button", { name: "Enable the user" }).click();
  await expect(row).toContainText("Active");

  await page.getByRole("button", { name: `Change role of ${user.name}` }).click();
  await page.getByRole("dialog").getByLabel("Role").selectOption("editor");
  await page.getByRole("button", { name: "Change the role" }).click();
  await expect(row).toContainText("editor");

  const temporary = "another temporary e2e passphrase";
  await page.getByRole("button", { name: `Set password of ${user.name}` }).click();
  await page.getByLabel("Temporary password").fill(temporary);
  await page.getByRole("button", { name: "Set the password" }).click();
  await expect(row).toContainText("has to choose a new password");
  const signedIn = await fetch(`${API}/auth/sign-in`, post({ ...user, password: temporary }));
  expect(await signedIn.json()).toMatchObject({ role: "editor", must_change_password: true });
});

test("lets people change their own password", async ({ page, request }) => {
  const user = await createUser(request, "editor");
  await signIn(page.request, user);
  await page.goto("/");
  await account(page).click();
  await page.getByRole("button", { name: "Change password" }).click();
  const dialog = page.getByRole("dialog", { name: "Change password" });
  await dialog.getByLabel("Current password").fill("not the current password");
  const next = `${PASSWORD} second`;
  await dialog.getByLabel("New password", { exact: true }).fill(next);
  await dialog.getByLabel("New password again").fill(next);
  await dialog.getByRole("button", { name: "Change password" }).click();
  await expect(dialog.getByRole("alert")).toHaveText("The current password is wrong.");
  await dialog.getByLabel("Current password").fill(user.password);
  await dialog.getByRole("button", { name: "Change password" }).click();
  await expect(page.getByText("Your password is changed.")).toBeVisible();
  const answer = await fetch(`${API}/auth/sign-in`, post({ name: user.name, password: next }));
  expect(answer.status).toBe(200);
});

test("returns to the page that was wanted, also after the session ended", async ({
  page,
  request,
}) => {
  const user = await createUser(request, "editor");
  await page.context().clearCookies();
  await page.goto("/schedules?enabled=true");
  await fillSignIn(page, user);
  await expect(page.getByRole("heading", { level: 1, name: "Schedules" })).toBeVisible();
  await expect(page).toHaveURL("/schedules?enabled=true");

  await page.goto("/workflows");
  await page.getByLabel("Name of a new workflow").fill("Typed before the session ended");
  const change = (disabled: boolean) =>
    request.patch(`${API}/users/${user.id}`, { data: { disabled } });
  expect((await change(true)).status()).toBe(200);
  await page.getByRole("button", { name: "New workflow" }).click();
  const dialog = page.getByRole("dialog", { name: "Sign in again" });
  await expect(dialog).toBeVisible();

  expect((await change(false)).status()).toBe(200);
  await fillSignIn(page, user);
  await expect(dialog).toHaveCount(0);
  await expect(page).toHaveURL("/workflows");
  await expect(page.getByLabel("Name of a new workflow")).toHaveValue(
    "Typed before the session ended",
  );
});

test("fits a phone, and breaks no Content-Security-Policy on any page", async ({ page }) => {
  await page.setViewportSize({ width: 360, height: 740 });
  const response = await page.goto("/");
  const policy = response!.headers()["content-security-policy"]!;
  expect(policy).toMatch(/script-src 'self' 'nonce-[^']+' 'strict-dynamic'(;|$)/);
  expect(policy).not.toContain("unsafe");
  for (const path of [
    "/",
    "/workflows",
    "/executions",
    "/schedules",
    "/webhooks",
    "/failures",
    "/credentials",
    "/settings",
    "/users",
    "/audit",
    "/executions/00000000-0000-0000-0000-000000000000",
    "/no-such-page",
  ]) {
    await page.goto(path);
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    await expect(page.getByText("Loading", { exact: true })).toHaveCount(0);
    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
    );
    expect(overflow, path).toBe(0);
  }
});
