import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import FailuresPage from "@/app/failures/page";
import { FailureDetail } from "@/components/failure-detail";
import { RunDetail } from "@/components/run-detail";
import { EVENT, page, PLAN, RUN, STEP, stubPaths } from "./helpers";

const address = vi.hoisted(() => ({ query: "" }));
vi.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(address.query),
  useRouter: () => ({ push: vi.fn() }),
}));

beforeEach(() => void (address.query = ""));
afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

const OPEN = { status: "open", note: "", updated_at: null };
const LOOKED_AT = { status: "investigating", note: "Asked.", updated_at: "2026-12-22T11:00:00Z" };
const SEND = {
  node_id: "send",
  name: "Send",
  type: "test.call",
  attempts: 4,
  retries: 1,
  lost_attempts: 2,
  reason: "retries_exhausted",
  error: { code: "service_failed", message: "The service said no.", reference: "ref-1" },
};
const FAILURE = {
  run_id: RUN.id,
  workflow_id: "w1",
  workflow_version: 3,
  workflow_name: "Review orders",
  failed_at: "2026-12-22T10:00:03Z",
  error_code: null,
  failed_step_count: 1,
  failed_steps: [SEND],
  review: OPEN,
  recovers_run_id: null,
  recovered_by_run_id: null,
};
const PATH = `/failures/${RUN.id}`;
const RECOVERY = `/runs/${RUN.id}/recovery`;
const cells = (row: HTMLElement) =>
  within(row)
    .getAllByRole("cell")
    .map((cell) => cell.lastElementChild?.textContent);
const requests = (stub: ReturnType<typeof stubPaths>["fetchStub"]) =>
  stub.mock.calls.map(([url]) => String(url).replace(/^.*\/api\/v1/, ""));

describe("failure list", () => {
  it("shows what failed, why, and what was done about it", async () => {
    const other = { ...SEND, name: "Log", reason: null };
    stubPaths({
      "/failures": page([
        FAILURE,
        { ...FAILURE, run_id: "r2", failed_step_count: 25, review: LOOKED_AT },
        { ...FAILURE, run_id: "r3", failed_steps: [other], failed_step_count: 2 },
        {
          ...FAILURE,
          run_id: "r4",
          error_code: "deadline_exceeded",
          failed_steps: [],
          failed_step_count: 0,
        },
      ]),
    });
    render(<FailuresPage />);
    const rows = (await screen.findAllByRole("row")).slice(1);
    const [first, second, third, late] = rows.map(cells);
    expect(first).toEqual([
      "11111111",
      "Review orders, version 3",
      expect.stringContaining("22 Dec 2026"),
      "Send: The service said no.Retries used up. ",
      "Open",
    ]);
    expect(second!.slice(3)).toEqual([
      "Send: The service said no.Retries used up. 24 other steps failed as well.",
      "Investigating",
    ]);
    // Nobody saved the reason of an old failure, so there is none.
    expect(third![3]).toBe("Log: The service said no.1 other step failed as well.");
    expect(late![3]).toBe("Deadline passed");
    expect(within(rows[0]!).getByRole("link")).toHaveAttribute("href", PATH);
  });

  it("keeps the filters in the address and asks for what they say", async () => {
    const { fetchStub } = stubPaths({ "/failures": page([FAILURE], "second") });
    const { rerender } = render(<FailuresPage />);
    await userEvent.click(await screen.findByRole("button", { name: "Next" }));
    await screen.findByText("Page 2");
    const replace = vi.spyOn(window.history, "replaceState");
    const choose = async (label: string, words: string, query: string) => {
      await userEvent.selectOptions(screen.getByLabelText(label), words);
      expect(replace).toHaveBeenLastCalledWith(null, "", `/failures${query && `?${query}`}`);
      address.query = query;
      rerender(<FailuresPage />);
    };
    await choose("Review", "Open", "review=open");
    await choose("Error code", "timeout", "review=open&code=timeout");
    const reason = "Not tried again because";
    const all = "review=open&code=timeout&reason=deadline_exceeded";
    await choose(reason, "Deadline passed", all);
    // Another filter begins with its first page.
    expect(await screen.findByText("Page 1")).toBeVisible();
    expect(requests(fetchStub).at(-1)).toBe(
      "/failures?limit=20&review=open&reason=deadline_exceeded&code=timeout",
    );
    await choose("Review", "All", "reason=deadline_exceeded&code=timeout");
  });

  it("shows which failures were continued, and finds them", async () => {
    const next = "99999999-2222-3333-4444-555555555555";
    const continued = { ...FAILURE, run_id: "r2", recovered_by_run_id: next };
    address.query = "recovered=true";
    const { fetchStub } = stubPaths({ "/failures": page([continued, FAILURE]) });
    render(<FailuresPage />);
    const link = await screen.findByRole("link", { name: "Continued in 99999999" });
    expect(link).toHaveAttribute("href", `/executions/${next}`);
    expect(requests(fetchStub)).toEqual(["/failures?limit=20&recovered=true"]);
    expect(screen.getByLabelText("Continued")).toHaveDisplayValue("In a new execution");
    const replace = vi.spyOn(window.history, "replaceState");
    await userEvent.selectOptions(screen.getByLabelText("Continued"), "Not continued");
    expect(replace).toHaveBeenLastCalledWith(null, "", "/failures?recovered=false");
  });

  it("shows one workflow until someone wants all of them", async () => {
    address.query = "workflow_id=w1&other=x";
    const { fetchStub } = stubPaths({ "/failures": page([]) });
    render(<FailuresPage />);
    expect(await screen.findByText("No failure fits these filters")).toBeVisible();
    expect(requests(fetchStub)).toEqual(["/failures?limit=20&workflow_id=w1"]);
    const replace = vi.spyOn(window.history, "replaceState");
    await userEvent.click(screen.getByRole("button", { name: "Show all workflows" }));
    expect(replace).toHaveBeenCalledWith(null, "", "/failures");
  });

  it("explains a filter that the API doesn't know", async () => {
    address.query = "code=of_a_later_release";
    stubPaths({ "/failures": { status: 422, body: { error: {} } } });
    render(<FailuresPage />);
    expect(await screen.findByRole("alert")).toHaveTextContent("doesn't know this filter");
    expect(screen.getByLabelText("Error code")).toHaveDisplayValue("of_a_later_release");
    expect(screen.getByRole("link", { name: "Show all failures" })).toHaveAttribute(
      "href",
      "/failures",
    );
  });

  it("says when there are none, and when it can't know", async () => {
    const { replies } = stubPaths({ "/failures": "down" });
    render(<FailuresPage />);
    expect(await screen.findByRole("alert")).toHaveTextContent("The failures can't be shown");
    replies["/failures"] = page([]);
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("heading", { name: "No failures" })).toBeVisible();
  });
});

describe("failure", () => {
  it.each([
    { review: { ...OPEN, status: "forgotten" } },
    { failed_step_count: undefined },
    { failed_steps: [{ ...SEND, error: null }] },
  ])("doesn't guess what an answer means that it can't read: %j", async (part) => {
    stubPaths({ [PATH]: { body: { ...FAILURE, ...part } } });
    render(<FailureDetail id={RUN.id} />);
    expect(await screen.findByRole("alert")).toHaveTextContent("This failure can't be shown");
  });

  it("shows the steps and loads their attempts on request", async () => {
    const attempt = { ...STEP.last_attempt, outcome: "failed", error: SEND.error };
    const { fetchStub } = stubPaths({
      [PATH]: { body: FAILURE },
      [RECOVERY]: { body: { ...PLAN, reused_step_count: null } },
      [`/runs/${RUN.id}/steps/send/attempts`]: page([
        { ...attempt, attempt: 4, reason: "retries_exhausted" },
        { ...attempt, attempt: 3, outcome: "lost", error: null },
        { ...attempt, attempt: 2, outcome: "retry_scheduled" },
      ]),
    });
    render(<FailureDetail id={RUN.id} />);
    expect(await screen.findByRole("heading", { level: 1, name: "Review orders" })).toBeVisible();
    const step = screen.getByRole("listitem");
    expect(step).toHaveTextContent("The service said no. All of its retries are used up.");
    expect(step).toHaveTextContent("ref-1");
    expect(step).toHaveTextContent("4 attempts, with 1 retry and 2 lost");
    await waitFor(() => expect(requests(fetchStub)).toEqual([PATH, RECOVERY]));
    const button = screen.getByRole("button", { name: "Show the attempts of Send" });
    expect(button).toHaveAttribute("aria-expanded", "false");
    await userEvent.click(button);
    expect(button).toHaveAttribute("aria-expanded", "true");
    const list = await screen.findByRole("list", { name: "Attempts, newest first" });
    expect(
      within(list)
        .getAllByRole("listitem")
        .map((one) => one.textContent?.slice(0, 23)),
    ).toEqual(
      ["4: failed, started 22 De", "3: lost, started 22 Dec ", "2: failed, with a retry,"].map(
        (text) => text.slice(0, 23),
      ),
    );
    const [, lost, retried] = within(list).getAllByRole("listitem");
    expect(retried).toHaveTextContent("The service said no. service_failed ref-1");
    expect(lost).not.toHaveTextContent("The service said no.");
    expect(screen.getByRole("link", { name: /Execution with its data/ })).toHaveAttribute(
      "href",
      `/executions/${RUN.id}`,
    );
    expect(screen.getByRole("link", { name: /this workflow/ })).toHaveAttribute(
      "href",
      "/failures?workflow_id=w1",
    );
  });

  it("explains a deadline, and that only the first steps are shown", async () => {
    const late = { ...FAILURE, error_code: "deadline_exceeded" };
    const { replies } = stubPaths({
      [PATH]: { body: { ...late, failed_steps: [], failed_step_count: 0 } },
    });
    const { unmount } = render(<FailureDetail id={RUN.id} />);
    expect(await screen.findByText(/It wasn't finished at its deadline/)).toBeVisible();
    expect(screen.getByText("No step failed.")).toBeVisible();
    unmount();
    replies[PATH] = { body: { ...late, failed_step_count: 25 } };
    render(<FailureDetail id={RUN.id} />);
    expect(await screen.findByText("The first 1 of 25.")).toBeVisible();
  });

  it.each([404, 422])("says when there is none, after HTTP %i", async (status) => {
    stubPaths({ [PATH]: { status, body: { error: {} } } });
    render(<FailureDetail id={RUN.id} />);
    expect(await screen.findByRole("heading", { name: /no failed execution/ })).toBeVisible();
  });

  it("is linked from its execution", async () => {
    stubPaths({
      [`/runs/${RUN.id}`]: { body: { ...RUN, state: "failed" } },
      [`/runs/${RUN.id}/steps`]: page([STEP]),
      [`/runs/${RUN.id}/events`]: page([EVENT]),
    });
    render(<RunDetail id={RUN.id} />);
    const link = await screen.findByRole("link", { name: "Failure, review and continuing it" });
    expect(link).toHaveAttribute("href", PATH);
  });
});

describe("review", () => {
  const save = () => screen.getByRole("button", { name: "Save the review" });
  const show = async (review: object = OPEN) => {
    const stub = stubPaths({
      [PATH]: { body: { ...FAILURE, review } },
      [RECOVERY]: { body: PLAN },
    });
    render(<FailureDetail id={RUN.id} />);
    await screen.findByRole("heading", { name: "Review" });
    return stub;
  };

  it("is saved with a note, and shown at once", async () => {
    const { replies, fetchStub } = await show();
    expect(screen.getByText("Not reviewed yet")).toBeVisible();
    expect(save()).toBeDisabled();
    expect(screen.queryByLabelText("Note")).toBeNull();
    await userEvent.selectOptions(screen.getByLabelText("Status"), "Investigating");
    expect(screen.getByLabelText("Note")).toHaveAttribute("maxlength", "2000");
    await userEvent.type(screen.getByLabelText("Note"), "Asked.");
    replies[`${PATH}/review`] = { body: LOOKED_AT };
    // The next answer of the API takes a while.
    replies[PATH] = "pending";
    await userEvent.click(save());
    expect(await screen.findByText("The review is saved.")).toBeVisible();
    expect(screen.getByText(/Last changed 22 Dec 2026/)).toBeVisible();
    expect(screen.getByLabelText("Note")).toHaveValue("Asked.");
    expect(save()).toBeDisabled();
    const calls = fetchStub.mock.calls as unknown as [string, RequestInit][];
    const [, options] = calls.find(([url]) => url.endsWith("/review"))!;
    expect(options).toMatchObject({
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: '{"status":"investigating","note":"Asked."}',
    });
  });

  it("is removed with its note", async () => {
    const { replies, fetchStub } = await show(LOOKED_AT);
    await userEvent.selectOptions(screen.getByLabelText("Status"), "Open");
    expect(screen.getByText(/removes the review with its note/)).toBeVisible();
    replies[`${PATH}/review`] = { body: OPEN };
    replies[PATH] = { body: FAILURE };
    await userEvent.click(save());
    expect(await screen.findByText("Not reviewed yet")).toBeVisible();
    const calls = fetchStub.mock.calls as unknown as [string, RequestInit][];
    const [, options] = calls.find(([url]) => url.endsWith("/review"))!;
    expect(options.body).toBe('{"status":"open","note":""}');
  });

  it("keeps the text if it isn't certain whether it was saved", async () => {
    const { replies } = await show();
    await userEvent.selectOptions(screen.getByLabelText("Status"), "Resolved");
    await userEvent.type(screen.getByLabelText("Note"), "Done.");
    for (const reply of ["down", { status: 503, body: { error: {} } }] as const) {
      replies[`${PATH}/review`] = reply;
      await userEvent.click(save());
      expect(await screen.findByRole("alert")).toHaveTextContent("it isn't certain");
      expect(screen.getByLabelText("Note")).toHaveValue("Done.");
    }
    replies[`${PATH}/review`] = { status: 422, body: { error: {} } };
    await userEvent.click(save());
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("refused this review"));
    replies[`${PATH}/review`] = { body: { ...LOOKED_AT, status: "resolved", note: "Done." } };
    await userEvent.click(save());
    expect(await screen.findByText("The review is saved.")).toBeVisible();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("isn't sent twice while the first answer is missing", async () => {
    const { replies } = await show();
    await userEvent.selectOptions(screen.getByLabelText("Status"), "Resolved");
    replies[`${PATH}/review`] = "pending";
    await userEvent.click(save());
    expect(await screen.findByRole("button", { name: "Saving" })).toBeDisabled();
  });

  it("shows what others write after it was saved here", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    const { replies } = await show();
    await user.selectOptions(screen.getByLabelText("Status"), "Investigating");
    replies[`${PATH}/review`] = { body: LOOKED_AT };
    replies[PATH] = { body: { ...FAILURE, review: LOOKED_AT } };
    await user.click(save());
    expect(await screen.findByText("The review is saved.")).toBeVisible();
    const theirs = { status: "ignored", note: "Known.", updated_at: "2026-12-22T12:00:00Z" };
    replies[PATH] = { body: { ...FAILURE, review: theirs } };
    await act(() => vi.advanceTimersByTimeAsync(15_000));
    expect(screen.getByLabelText("Note")).toHaveValue("Known.");
  });

  it("follows what others write, and warns before it replaces that", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    const { replies } = await show();
    replies[PATH] = { body: { ...FAILURE, review: LOOKED_AT } };
    await act(() => vi.advanceTimersByTimeAsync(15_000));
    expect(screen.getByLabelText("Note")).toHaveValue("Asked.");
    await user.type(screen.getByLabelText("Note"), " Mine");
    expect(screen.queryByRole("alert")).toBeNull();
    const theirs = { status: "ignored", note: "Known.", updated_at: "2026-12-22T12:00:00Z" };
    replies[PATH] = { body: { ...FAILURE, review: theirs } };
    await act(() => vi.advanceTimersByTimeAsync(15_000));
    expect(screen.getByRole("alert")).toHaveTextContent("Somebody else has changed this review");
    expect(screen.getByRole("alert")).toHaveTextContent("Ignored. “Known.” Saving yours");
    expect(screen.getByLabelText("Note")).toHaveValue("Asked. Mine");
  });
});
