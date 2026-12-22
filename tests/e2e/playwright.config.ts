import { defineConfig, devices } from "@playwright/test";

const CI = Boolean(process.env.CI);

/** Runs against a stack that is already up: docker compose up --build --wait */
export default defineConfig({
  forbidOnly: CI,
  reporter: CI ? [["list"], ["html", { open: "never" }]] : "list",
  use: {
    baseURL: process.env.E2E_BASE_URL ?? "http://localhost:3000",
    trace: "retain-on-failure",
  },
  projects: [{ name: "chromium", use: devices["Desktop Chrome"] }],
});
