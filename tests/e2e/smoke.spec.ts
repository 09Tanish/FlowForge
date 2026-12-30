import { expect, test } from "./session";

test("starts and shows live health from the API", async ({ page }) => {
  const problems: string[] = [];
  page.on("pageerror", (error) => problems.push(error.message));
  page.on("console", (message) => {
    if (message.type() === "error") problems.push(message.text());
  });
  const answer = page.waitForResponse((response) => response.url().endsWith("/api/v1/ready"));

  await page.goto("/");

  expect((await answer).status()).toBe(200);
  await expect(page).toHaveTitle("FlowForge");
  await expect(page.getByText("API connected")).toBeVisible();
  await expect(page.getByText("System healthy")).toBeVisible();
  await expect(page.getByText("Working", { exact: true })).toHaveCount(4);
  expect(problems).toEqual([]);
});

test("lists a real worker on the dashboard", async ({ page }) => {
  await page.goto("/");
  const workers = page.getByRole("table", { name: "Workers" });
  await expect(workers.getByRole("row").filter({ hasText: "healthy" }).first()).toBeVisible();
  await expect(page.getByText("Active", { exact: true })).toBeVisible();
});

test("navigates between all sections", async ({ page }) => {
  await page.goto("/");
  const navigation = page.getByRole("navigation", { name: "Main" });
  for (const [name, path] of [
    ["Workflows", "/workflows"],
    ["Executions", "/executions"],
    ["Schedules", "/schedules"],
    ["Failures", "/failures"],
    ["Settings", "/settings"],
    ["Dashboard", "/"],
  ] as const) {
    await navigation.getByRole("link", { name }).click();
    await expect(page).toHaveURL(path);
    await expect(page.getByRole("heading", { level: 1, name })).toBeVisible();
  }
});

test("explains a lost API connection and recovers", async ({ page }) => {
  await page.route("**/api/v1/**", (route) => route.abort());
  await page.goto("/");
  await expect(page.getByText(/^The API at .* isn't answering$/)).toBeVisible();
  await page.unroute("**/api/v1/**");
  await page.getByRole("button", { name: "Check again" }).click();
  await expect(page.getByText("System healthy")).toBeVisible();
});

test("keeps the chosen theme after a reload", async ({ page }) => {
  await page.emulateMedia({ colorScheme: "light" });
  await page.goto("/");
  await page.getByRole("button", { name: /light and dark/ }).click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await page.reload();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
});

for (const width of [360, 768, 1024, 1280]) {
  test(`fits a screen ${width} pixels wide, healthy or not`, async ({ page }) => {
    await page.setViewportSize({ width, height: 800 });
    const expectNoOverflow = async () => {
      const overflow = await page.evaluate(
        () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
      );
      expect(overflow).toBe(0);
    };
    await page.goto("/");
    await expect(page.getByText("System healthy")).toBeVisible();
    await expectNoOverflow();
    // The longest status texts appear when the API is down.
    await page.route("**/api/v1/**", (route) => route.abort());
    await page.reload();
    await expect(page.getByText(/^The API at .* isn't answering$/)).toBeVisible();
    await expectNoOverflow();
  });
}

test("has a working menu on a phone", async ({ page }) => {
  await page.setViewportSize({ width: 360, height: 740 });
  await page.goto("/");
  await page.getByRole("button", { name: "Menu" }).click();
  await page
    .getByRole("navigation", { name: "Main" })
    .getByRole("link", { name: "Settings" })
    .click();
  await expect(page.getByRole("heading", { level: 1, name: "Settings" })).toBeVisible();
});
