import { defineConfig, devices } from "@playwright/test";

const CI = Boolean(process.env.CI);

/** Runs against a stack that is already up: docker compose up --build --wait */
export default defineConfig({
  forbidOnly: CI,
  globalSetup: "./global-setup.ts",
  // Only one of them fits a stack: the switch for recovery runs is open, or closed as by default.
  testMatch: process.env.E2E_RECOVERY
    ? "recovery.spec.ts"
    : [
        "auth.spec.ts",
        "builder.spec.ts",
        "connectors.spec.ts",
        "schedules.spec.ts",
        "runs.spec.ts",
        "smoke.spec.ts",
      ],
  reporter: CI ? [["list"], ["html", { open: "never" }]] : "list",
  use: {
    baseURL: process.env.E2E_BASE_URL ?? "http://localhost:3000",
    trace: "retain-on-failure",
  },
  projects: [{ name: "chromium", use: devices["Desktop Chrome"] }],
});
