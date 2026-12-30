import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { OperationsPanel } from "@/components/operations";
import { worries, type Operations } from "@/lib/operations";
import { stubPaths } from "./helpers";

const calm: Operations = {
  orchestrator_active: true,
  runs: { pending: 0, running: 1 },
  steps: { waiting: 0, oldest_waiting_seconds: null, expired_leases: 0, recovered_last_day: 0 },
  workers: { starting: 0, healthy: 1, draining: 0, offline: 0, capacity: 4, busy: 1 },
  worker_list: [
    {
      id: "w",
      name: "b2840a810563",
      state: "healthy",
      capacity: 4,
      busy: 1,
      last_heartbeat_at: "2026-12-24T13:57:41Z",
    },
  ],
};

describe("the numbers of the workers and the queue", () => {
  it("warns only where the document says to worry", () => {
    expect(worries(calm)).toEqual([]);
    expect(
      worries({
        ...calm,
        orchestrator_active: false,
        steps: { ...calm.steps, waiting: 2, oldest_waiting_seconds: 45, expired_leases: 1 },
      }),
    ).toEqual([
      expect.stringContaining("No orchestrator"),
      expect.stringContaining("lost their worker"),
      expect.stringContaining("free places"),
    ]);
  });

  it("lists the workers and says warnings in words", async () => {
    stubPaths({ "/operations": { body: { ...calm, orchestrator_active: false } } });
    render(<OperationsPanel />);
    const workers = await screen.findByRole("table", { name: "Workers" });
    expect(within(workers).getByText("b2840a810563")).toBeVisible();
    expect(screen.getByRole("list", { name: "Warnings" })).toHaveTextContent(
      "Warning: No orchestrator is active",
    );
    expect(screen.getByText("1 of 4", { selector: "dd" })).toBeVisible();
  });

  it("says when the API doesn't answer", async () => {
    stubPaths({ "/operations": "down" });
    render(<OperationsPanel />);
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "The workers and the queue can't be shown",
    );
  });
});
