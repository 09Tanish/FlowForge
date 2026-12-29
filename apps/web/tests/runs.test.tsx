import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";
import ExecutionsPage from "@/app/executions/page";
import WorkflowsPage from "@/app/workflows/page";
import { RunDetail } from "@/components/run-detail";
import { formatBytes, formatDuration } from "@/lib/format";
import { EVENT, GRAPH, page, RUN, STEP, stubPaths } from "./helpers";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
}));

beforeAll(() => {
  HTMLDialogElement.prototype.showModal ??= function (this: HTMLDialogElement) {
    this.open = true;
  };
  HTMLDialogElement.prototype.close ??= function (this: HTMLDialogElement) {
    this.open = false;
  };
});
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
    expect(within(screen.getByRole("table")).getByText("Running")).toBeVisible();
    replies["/runs"] = page([RUN]);
    await act(() => vi.advanceTimersByTimeAsync(3_000));
    expect(within(screen.getByRole("table")).getByText("Succeeded")).toBeVisible();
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
      ...GRAPH,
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

  it("shows what waits for a retry, until when, and why something isn't tried again", async () => {
    const BUSY = { code: "rate_limited", message: "The service said no.", reference: null };
    const first = { ...STEP.last_attempt, outcome: "retry_scheduled", error: BUSY };
    const waiting = {
      ...STEP,
      node_id: "send",
      name: "Send",
      state: "waiting",
      retries: 1,
      retry_at: "2026-12-22T11:30:00Z",
      last_attempt: first,
    };
    const last = { ...first, attempt: 4, outcome: "failed", reason: "retries_exhausted" };
    const given_up = { ...waiting, node_id: "pay", name: "Pay", state: "failed", retry_at: null };
    const later = { ...given_up, node_id: "log", name: "Log" };
    stubPaths({
      ...GRAPH,
      [PATH]: {
        body: {
          ...RUN,
          state: "running",
          finished_at: null,
          deadline_at: "2026-12-23T10:00:01Z",
          step_counts: { succeeded: 1, waiting: 2, ready: 1 },
        },
      },
      [`${PATH}/steps`]: page([
        waiting,
        { ...given_up, last_attempt: last },
        { ...later, last_attempt: { ...last, reason: "of_a_later_release" } },
      ]),
      [`${PATH}/steps/send`]: {
        body: { ...waiting, attempts: [first], inputs: [], input_count: 0, outputs: [] },
      },
      [`${PATH}/events`]: page([
        { ...EVENT, sequence: 2, type: "step_retry_scheduled", node_id: "send", attempt: 1 },
        { ...EVENT, sequence: 3, type: "step_retry_due", node_id: "send", attempt: 2 },
      ]),
    });
    render(<RunDetail id={RUN.id} />);
    const summary = await screen.findByRole("region", { name: "Summary" });
    expect(summary).toHaveTextContent("1 succeeded, 1 ready, 2 waiting");
    expect(within(summary).getByText("Deadline").nextSibling).toHaveTextContent("23 Dec 2026");
    const steps = screen.getByRole("region", { name: "Steps" });
    const [send, pay, log] = await within(steps).findAllByRole("listitem");
    expect(within(send!).getByText("Waiting")).toBeVisible();
    expect(send).toHaveTextContent(/The next one is due at 22 Dec 2026, \d\d:30:00\./);
    expect(within(send!).getByRole("time")).toHaveAttribute("datetime", "2026-12-22T11:30:00Z");
    expect(pay).toHaveTextContent("The service said no. All of its retries are used up.");
    expect(pay).not.toHaveTextContent("The next one");
    expect(log).toHaveTextContent("Not tried again: of_a_later_release.");
    expect(await screen.findByText("send: failed, and waits for a retry")).toBeVisible();
    expect(
      screen.getByText("send: waited long enough and is ready again, attempt 2"),
    ).toBeVisible();
    await userEvent.click(within(send!).getByRole("button"));
    expect(await screen.findByText(/1: failed, with a retry/)).toBeVisible();
  });

  it("says that the deadline ended an execution", async () => {
    stubPaths({
      ...GRAPH,
      [PATH]: {
        body: {
          ...RUN,
          state: "failed",
          deadline_at: RUN.finished_at,
          error_code: "deadline_exceeded",
          step_counts: { succeeded: 1, cancelled: 2 },
        },
      },
      [`${PATH}/steps`]: page([STEP]),
      [`${PATH}/events`]: page([{ ...EVENT, sequence: 9, type: "run_expired" }]),
    });
    render(<RunDetail id={RUN.id} />);
    const summary = await screen.findByRole("region", { name: "Summary" });
    const status = within(summary).getByRole("status");
    expect(within(status).getByText("Failed")).toBeVisible();
    expect(status).toHaveTextContent(
      "It wasn't finished at its deadline, so it was ended. Code: deadline_exceeded",
    );
    expect(await screen.findByText("Execution ended at its deadline")).toBeVisible();
  });

  it("shows a code of a failed execution that this version doesn't know", async () => {
    stubPaths({
      ...GRAPH,
      [PATH]: { body: { ...RUN, state: "failed", error_code: "something_new" } },
      [`${PATH}/steps`]: page([STEP]),
      [`${PATH}/events`]: page([EVENT]),
    });
    render(<RunDetail id={RUN.id} />);
    expect(await screen.findByText(/The execution failed\./)).toHaveTextContent(
      "The execution failed. Code: something_new",
    );
  });

  it("shows the data of a step on request, and says if it is cut", async () => {
    const { fetchStub } = stubPaths({
      ...GRAPH,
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
      ...GRAPH,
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

describe("removing the data of an execution", () => {
  const show = (run: object) =>
    stubPaths({
      ...GRAPH,
      [PATH]: { body: { ...RUN, ...run } },
      [`${PATH}/steps`]: page([STEP]),
      [`${PATH}/events`]: page([EVENT]),
    });

  it("asks first, says what it means, and then shows that it is gone", async () => {
    const { replies, fetchStub } = show({});
    render(<RunDetail id={RUN.id} />);
    await userEvent.click(await screen.findByRole("button", { name: "Remove the data" }));
    const dialog = screen.getByRole("dialog");
    expect(dialog).toHaveTextContent("This can't be undone");
    expect(dialog).toHaveTextContent("the data of all of them");
    expect(fetchStub.mock.calls.some(([url]) => url.endsWith("/empty"))).toBe(false);

    replies[`${PATH}/empty`] = { status: 409, body: { error: { code: "run_in_use" } } };
    await userEvent.click(screen.getByRole("button", { name: "Yes, remove it" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("run_in_use");

    const emptied = { body: { ...RUN, input: {}, emptied_at: RUN.finished_at } };
    replies[`${PATH}/empty`] = emptied;
    replies[PATH] = emptied;
    await userEvent.click(screen.getByRole("button", { name: "Yes, remove it" }));
    expect(await screen.findByText(/An administrator removed the input/)).toBeVisible();
    expect(screen.queryByRole("button", { name: "Remove the data" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Run again" })).toBeNull();
  });

  it("isn't offered while the execution is in progress", async () => {
    show({ state: "running", finished_at: null });
    render(<RunDetail id={RUN.id} />);
    expect(await screen.findByRole("button", { name: "Cancel execution" })).toBeVisible();
    expect(screen.queryByRole("button", { name: "Remove the data" })).toBeNull();
  });
});
