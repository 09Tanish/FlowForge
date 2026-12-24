import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import ExecutionsPage from "@/app/executions/page";
import WorkflowsPage from "@/app/workflows/page";
import { RunDetail } from "@/components/run-detail";
import { formatBytes, formatDuration } from "@/lib/format";
import { EVENT, page, RUN, STEP, stubPaths } from "./helpers";

afterEach(() => void vi.useRealTimers());

const WORKFLOW = {
  id: "w1",
  name: "Review orders",
  revision: 4,
  latest_version: 3,
  created_at: RUN.created_at,
  updated_at: RUN.created_at,
  archived_at: null,
};
const PATH = `/runs/${RUN.id}`;
const cells = (row: HTMLElement) =>
  within(row)
    .getAllByRole("cell")
    .map((cell) => cell.lastElementChild?.textContent);

describe("workflow list", () => {
  it("shows what the API says about each workflow", async () => {
    stubPaths({
      "/workflows": page([
        WORKFLOW,
        { ...WORKFLOW, id: "w2", name: "New", latest_version: null, revision: 1 },
        { ...WORKFLOW, id: "w3", name: "Old", archived_at: RUN.created_at },
      ]),
    });
    render(<WorkflowsPage />);
    expect(screen.getByRole("status")).toHaveTextContent("Loading");
    const rows = (await screen.findAllByRole("row")).slice(1).map(cells);
    expect(rows.map((row) => row.slice(0, 4))).toEqual([
      ["Review orders", "Published", "3", "4"],
      ["New", "Draft only", "None", "1"],
      ["Old", "Archived", "3", "4"],
    ]);
  });

  it("says when there are none", async () => {
    stubPaths({ "/workflows": page([]) });
    render(<WorkflowsPage />);
    expect(await screen.findByRole("heading", { name: "No workflows yet" })).toBeVisible();
  });

  it("explains a failure and tries again on request", async () => {
    const { replies } = stubPaths({ "/workflows": "down" });
    render(<WorkflowsPage />);
    expect(await screen.findByRole("alert")).toHaveTextContent("The workflows can't be shown");
    replies["/workflows"] = page([WORKFLOW]);
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByText("Review orders")).toBeVisible();
    expect(screen.queryByRole("alert")).toBeNull();
  });
});

describe("execution list", () => {
  it("shows each run and links to it", async () => {
    stubPaths({
      "/runs": page([
        RUN,
        { ...RUN, id: "r2", state: "pending", started_at: null, finished_at: null },
      ]),
    });
    render(<ExecutionsPage />);
    const [, first, second] = await screen.findAllByRole("row");
    expect(cells(first!)).toEqual([
      "11111111",
      "Review orders, version 3",
      "Succeeded",
      expect.stringContaining("22 Dec 2026"),
      expect.stringContaining("22 Dec 2026"),
      "2.0 s",
      "4 succeeded, 1 skipped",
    ]);
    expect(within(first!).getByRole("link")).toHaveAttribute("href", `/executions/${RUN.id}`);
    expect(cells(second!).slice(2, 6)).toEqual(["Pending", "Not started", "Not finished", "–"]);
  });

  it("goes through the pages and back", async () => {
    const { fetchStub } = stubPaths({
      "/runs?limit=20&cursor=second": page([{ ...RUN, workflow_name: "Older" }]),
      "/runs": page([RUN], "second"),
    });
    render(<ExecutionsPage />);
    await userEvent.click(await screen.findByRole("button", { name: "Next" }));
    expect(await screen.findByText("Older")).toBeVisible();
    expect(screen.getByRole("button", { name: "Next" })).toBeDisabled();
    expect(String(fetchStub.mock.lastCall?.[0])).toContain("cursor=second");
    await userEvent.click(screen.getByRole("button", { name: "Previous" }));
    expect(await screen.findByText("Review orders")).toBeVisible();
    expect(screen.getByText("Page 1")).toBeVisible();
  });

  it("follows a run that is active", async () => {
    vi.useFakeTimers();
    const { replies } = stubPaths({ "/runs": page([{ ...RUN, state: "running" }]) });
    render(<ExecutionsPage />);
    await act(() => vi.advanceTimersByTimeAsync(0));
    expect(screen.getByText("Running")).toBeVisible();
    replies["/runs"] = page([RUN]);
    await act(() => vi.advanceTimersByTimeAsync(3_000));
    expect(screen.getByText("Succeeded")).toBeVisible();
  });
});

describe("execution", () => {
  const failed = {
    ...STEP,
    node_id: "map",
    name: "Map",
    state: "failed",
    attempt: 2,
    last_attempt: {
      ...STEP.last_attempt,
      attempt: 2,
      outcome: "failed",
      error: { code: "missing_input", message: "The input has no field 'x'.", reference: "ref-1" },
    },
  };
  const skipped = { ...STEP, node_id: "other", state: "skipped", attempt: 0, last_attempt: null };

  it("shows the steps, why one failed, and what was skipped", async () => {
    stubPaths({
      [PATH]: { body: { ...RUN, state: "failed" } },
      [`${PATH}/steps`]: page([STEP, failed, skipped]),
      [`${PATH}/events`]: page([
        EVENT,
        { ...EVENT, sequence: 2, type: "step_lost", node_id: "map", attempt: 1 },
        { ...EVENT, sequence: 3, type: "step_failed", node_id: "map", attempt: 2 },
      ]),
    });
    render(<RunDetail id={RUN.id} />);
    expect(await screen.findByRole("heading", { level: 1, name: "Review orders" })).toBeVisible();
    expect(screen.getByLabelText("Input of the execution")).toHaveTextContent('{ "total": 80 }');
    expect(await screen.findByText("The input has no field 'x'.")).toBeVisible();
    expect(screen.getByText("missing_input")).toBeVisible();
    expect(screen.getByText("ref-1")).toBeVisible();
    expect(screen.getByText("The execution took a different path.")).toBeVisible();
    expect(await screen.findByText("Execution created")).toBeVisible();
    expect(screen.getByText("map: was lost, because its worker stopped")).toBeVisible();
    expect(screen.getByText("map: failed, attempt 2")).toBeVisible();
  });

  it("shows the data of a step on request, and says if it is cut", async () => {
    const { fetchStub } = stubPaths({
      [PATH]: { body: RUN },
      [`${PATH}/steps`]: page([STEP]),
      [`${PATH}/events`]: page([EVENT]),
      [`${PATH}/steps/check`]: {
        body: {
          ...STEP,
          attempts: [STEP.last_attempt],
          inputs: [
            {
              port: "main",
              source: "start",
              source_port: "main",
              size_bytes: 12,
              text: '{"total":80}',
              is_complete: true,
            },
          ],
          input_count: 30,
          outputs: [{ port: "false", size_bytes: 40_000, text: '{"cut', is_complete: false }],
        },
      },
    });
    render(<RunDetail id={RUN.id} />);
    const button = await screen.findByRole("button", { name: /Check the total/ });
    expect(fetchStub.mock.calls.some(([url]) => url.endsWith("/steps/check"))).toBe(false);
    await userEvent.click(button);
    expect(button).toHaveAttribute("aria-expanded", "true");
    expect(await screen.findByLabelText("From start")).toHaveTextContent('{ "total": 80 }');
    expect(screen.getByLabelText("Output false")).toHaveTextContent('{"cut');
    expect(screen.getByText(/39.1 KiB · Only the beginning is shown/)).toBeVisible();
    expect(screen.getByText("The first 1 of 30 inputs.")).toBeVisible();
  });

  it("loads the final steps when the run ends, and then stops asking", async () => {
    vi.useFakeTimers();
    const { replies, fetchStub } = stubPaths({
      [PATH]: { body: { ...RUN, state: "running", finished_at: null } },
      [`${PATH}/steps`]: page([{ ...STEP, state: "running" }]),
      [`${PATH}/events`]: page([EVENT]),
    });
    render(<RunDetail id={RUN.id} />);
    await act(() => vi.advanceTimersByTimeAsync(0));
    expect(screen.getAllByText("Running")).toHaveLength(2);
    replies[PATH] = { body: RUN };
    replies[`${PATH}/steps`] = page([STEP]);
    await act(() => vi.advanceTimersByTimeAsync(2_000));
    expect(screen.getAllByText("Succeeded")).toHaveLength(2);
    const calls = fetchStub.mock.calls.length;
    await act(() => vi.advanceTimersByTimeAsync(60_000));
    expect(fetchStub).toHaveBeenCalledTimes(calls);
  });

  it("says when there is no such execution", async () => {
    stubPaths({});
    render(<RunDetail id="ghost" />);
    expect(
      await screen.findByRole("heading", { name: "There is no execution with this ID" }),
    ).toBeVisible();
  });
});

it.each([
  [0, "0 ms"],
  [999, "999 ms"],
  [1_500, "1.5 s"],
  [61_000, "1 min 1 s"],
  [3_720_000, "1 h 2 min"],
  [-5, "0 ms"],
])("formats a duration of %i ms", (ms, expected) => {
  const start = Date.parse(RUN.created_at);
  expect(formatDuration(RUN.created_at, new Date(start + ms).toISOString())).toBe(expected);
});

it("formats sizes", () => {
  expect([12, 2048, 3 * 1024 * 1024].map(formatBytes)).toEqual(["12 bytes", "2.0 KiB", "3.0 MiB"]);
});
