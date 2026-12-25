import { act, cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { Chain, Recovery } from "@/components/recovery";
import { RunDetail } from "@/components/run-detail";
import { EVENT, page, PLAN, RUN, STEP, stubPaths } from "./helpers";

const router = vi.hoisted(() => ({ push: vi.fn() }));
vi.mock("next/navigation", () => ({ useRouter: () => router }));

beforeAll(() => {
  // jsdom doesn't have these two. The real ones are used by tests/e2e.
  HTMLDialogElement.prototype.showModal ??= function (this: HTMLDialogElement) {
    this.open = true;
  };
  HTMLDialogElement.prototype.close ??= function (this: HTMLDialogElement) {
    this.open = false;
  };
});
beforeEach(() => void router.push.mockReset());
afterEach(() => void vi.useRealTimers());

const PATH = `/runs/${RUN.id}/recovery`;
const NEXT = "99999999-2222-3333-4444-555555555555";
const PAY = { node_id: "pay", name: "Pay the invoice", type: "test.charge", cause: "failed" };
const MAIL = { node_id: "mail", name: "Write a mail", type: "test.charge", cause: "interrupted" };

type Stub = ReturnType<typeof stubPaths>;
const posts = ({ fetchStub }: Stub) =>
  (fetchStub.mock.calls as unknown as [string, RequestInit?][])
    .filter(([, options]) => options?.method === "POST")
    .map(([, options]) => options!.body);
/** The same path answers a preview and, after this, a request to continue. */
const answerPosts = (stub: Stub, reply: () => Promise<Response>) => {
  const preview = stub.fetchStub.getMockImplementation()!;
  stub.fetchStub.mockImplementation((async (url: string, options?: RequestInit) =>
    options?.method === "POST" ? reply() : preview(url)) as typeof preview);
};
const created = async () => Response.json({ ...RUN, id: NEXT }, { status: 201 });
const show = async (plan: object = {}) => {
  const stub = stubPaths({ [PATH]: { body: { ...PLAN, ...plan } } });
  render(
    <Recovery id={RUN.id} title="Review orders, version 3">
      The service said no.
    </Recovery>,
  );
  await screen.findByRole("button", { name: "Continue in a new run" });
  return stub;
};
const open = async () => {
  await userEvent.click(screen.getByRole("button", { name: "Continue in a new run" }));
  return screen.findByRole("dialog", { name: "Continue this execution in a new run?" });
};
const startButton = () => screen.getByRole("button", { name: "Start the new run" });

describe("continuing an execution", () => {
  it("shows what would happen before anything does", async () => {
    const stub = await show();
    const dialog = await open();
    expect(dialog).toHaveTextContent("Review orders, version 3");
    expect(dialog).toHaveTextContent("The service said no.");
    expect(dialog).toHaveTextContent(/Failed22 Dec 2026, .*, after 2.0 s/);
    expect(dialog).toHaveTextContent("Reused2 steps");
    expect(dialog).toHaveTextContent("Start, Check the total");
    expect(dialog).toHaveTextContent("Skipped1 step");
    expect(dialog).toHaveTextContent("Pending1 step");
    expect(dialog).toHaveTextContent("may be out of date");
    expect(screen.queryByRole("checkbox")).toBeNull();
    await userEvent.click(within(dialog).getByRole("button", { name: "Close" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(posts(stub)).toEqual([]);

    await open();
    answerPosts(stub, created);
    await userEvent.click(startButton());
    await waitFor(() => expect(router.push).toHaveBeenCalledWith(`/executions/${NEXT}`));
    expect(posts(stub)).toEqual(['{"confirm":[]}']);
    // Until the new page is there, nobody can ask again.
    expect(screen.getByRole("button", { name: "Starting" })).toBeDisabled();
  });

  it("asks about each step whose outcome nobody knows", async () => {
    const stub = await show({ doubtful_steps: [PAY, MAIL] });
    answerPosts(stub, created);
    const dialog = await open();
    expect(dialog).toHaveTextContent("2 steps need your decision");
    expect(within(dialog).getAllByText("Outcome unknown")).toHaveLength(2);
    // Ticking a box is a decision, and no statement about what happened.
    expect(dialog).toHaveTextContent("If it did happen, don't continue");
    expect(startButton()).toBeDisabled();
    await userEvent.click(screen.getByRole("checkbox", { name: /Pay the invoice again/ }));
    expect(startButton()).toBeDisabled();
    const mail = screen.getByRole("checkbox", { name: /Write a mail again/ });
    expect(mail).toHaveAccessibleName(/The execution ended while it was in progress/);
    await userEvent.click(mail);
    await userEvent.click(mail);
    expect(startButton()).toBeDisabled();
    // Opening it again begins with nothing confirmed.
    await userEvent.click(within(dialog).getByRole("button", { name: "Close" }));
    await open();
    for (const box of screen.getAllByRole("checkbox")) {
      expect(box).not.toBeChecked();
      await userEvent.click(box);
    }
    await userEvent.click(startButton());
    await waitFor(() => expect(router.push).toHaveBeenCalled());
    expect(posts(stub)).toEqual(['{"confirm":["pay","mail"]}']);
  });

  it("sends one request, however often someone clicks", async () => {
    const stub = await show();
    await open();
    answerPosts(stub, () => new Promise(() => {}));
    await userEvent.dblClick(startButton());
    const sending = screen.getByRole("button", { name: "Starting" });
    expect(sending).toBeDisabled();
    await userEvent.click(sending);
    expect(posts(stub)).toHaveLength(1);
    // Escape doesn't hide it either.
    const cancel = new Event("cancel", { cancelable: true });
    act(() => void screen.getByRole("dialog").dispatchEvent(cancel));
    expect(cancel.defaultPrevented).toBe(true);
  });

  it.each([
    ["no answer", () => Promise.reject(new TypeError("Failed to fetch"))],
    ["503", async () => Response.json({ error: { code: "x" } }, { status: 503 })],
    ["nonsense", async () => new Response("<html>", { status: 201 })],
  ])("says that it doesn't know after %s, and may ask again", async (_, reply) => {
    const stub = await show();
    await open();
    answerPosts(stub, reply);
    await userEvent.click(startButton());
    expect(await screen.findByRole("alert")).toHaveTextContent("it isn't certain whether");
    expect(router.push).not.toHaveBeenCalled();
    answerPosts(stub, async () => Response.json({ ...RUN, id: NEXT }, { status: 200 }));
    await userEvent.click(startButton());
    await waitFor(() => expect(router.push).toHaveBeenCalledWith(`/executions/${NEXT}`));
  });

  it("asks for a confirmation that became necessary meanwhile", async () => {
    const stub = await show();
    await open();
    const error = { code: "confirmation_required", nodes: ["pay"] };
    answerPosts(stub, async () => Response.json({ error }, { status: 409 }));
    stub.replies[PATH] = { body: { ...PLAN, doubtful_steps: [PAY] } };
    await userEvent.click(startButton());
    expect(await screen.findByRole("alert")).toHaveTextContent("another step needs your decision");
    expect(await screen.findByRole("checkbox")).not.toBeChecked();
    expect(startButton()).toBeDisabled();
  });

  it("can't start any more once it has become impossible", async () => {
    const stub = await show();
    const dialog = await open();
    const error = { code: "workers_outdated" };
    answerPosts(stub, async () => Response.json({ error }, { status: 409 }));
    stub.replies[PATH] = { body: { ...PLAN, possible: false, obstacle: "workers_outdated" } };
    await userEvent.click(startButton());
    await waitFor(() => expect(dialog).toHaveTextContent("Not possible at the moment"));
    expect(startButton()).toBeDisabled();
  });

  it("confirms only what is still in doubt, and forgets an old answer", async () => {
    const stub = await show({ doubtful_steps: [PAY] });
    const dialog = await open();
    await userEvent.click(screen.getByRole("checkbox"));
    const error = { code: "confirmation_not_needed" };
    answerPosts(stub, async () => Response.json({ error }, { status: 409 }));
    stub.replies[PATH] = { body: PLAN };
    await userEvent.click(startButton());
    await waitFor(() => expect(screen.queryByRole("checkbox")).toBeNull());
    await userEvent.click(startButton());
    await waitFor(() => expect(posts(stub)).toHaveLength(2));
    expect(posts(stub).at(-1)).toBe('{"confirm":[]}');

    expect(await screen.findByRole("alert")).toBeVisible();
    await userEvent.click(within(dialog).getByRole("button", { name: "Close" }));
    await open();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it.each([
    ["retries_not_enabled", "switched off"],
    ["workers_outdated", "Update them first"],
    ["workflow_archived", "archived"],
    ["version_not_runnable", "can't execute this version"],
    ["run_not_recoverable", "incomplete"],
    ["something_new", "something_new"],
  ])("explains why it isn't possible: %s", async (code, words) => {
    await show({ possible: false, obstacle: code, reused_step_count: null });
    expect(screen.getByRole("status")).toHaveTextContent(words);
    expect(screen.getByRole("button", { name: "Continue in a new run" })).toBeDisabled();
    expect(screen.queryByText("Reused")).toBeNull();
  });

  it("leads to the run that continues it already", async () => {
    stubPaths({ [PATH]: { body: { ...PLAN, possible: false, recovered_by_run_id: NEXT } } });
    render(
      <Recovery id={RUN.id} title="x">
        x
      </Recovery>,
    );
    const link = await screen.findByRole("link", { name: NEXT });
    expect(link).toHaveAttribute("href", `/executions/${NEXT}`);
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("says how many steps it doesn't list", async () => {
    await show({ reused_step_count: 9999 });
    expect(screen.getAllByText(/Start, Check the total and 9,997 more/)[0]).toBeVisible();
    expect(screen.getAllByText("9,999 steps")[0]).toBeVisible();
  });
});

describe("executions that continue each other", () => {
  it("are listed with the way to each of them", async () => {
    const first = { ...RUN, state: "failed", recovered_by_run_id: NEXT };
    const second = { ...RUN, id: NEXT, recovers_run_id: RUN.id, step_counts: { reused: 3 } };
    stubPaths({ "/runs": page([second, first]) });
    render(<Chain id={NEXT} />);
    const [latest, original] = await screen.findAllByRole("listitem");
    expect(latest).toHaveTextContent(/99999999Succeeded.*3 reusedShown here$/);
    expect(original).toHaveTextContent(/11111111Failed.*The original$/);
    expect(within(original!).getByRole("link")).toHaveAttribute("href", `/executions/${RUN.id}`);
    expect(within(latest!).getByRole("link")).toHaveAttribute("aria-current", "true");
  });

  it("aren't mentioned for an execution without any", async () => {
    const { fetchStub } = stubPaths({ "/runs": page([RUN]) });
    const { container } = render(<Chain id={RUN.id} />);
    await waitFor(() => expect(container).toBeEmptyDOMElement());
    expect(String(fetchStub.mock.calls[0]![0])).toContain(`chain_of=${RUN.id}`);
  });
});

describe("an execution", () => {
  const paths = (run: object, step: object = STEP) => ({
    [`/runs/${RUN.id}`]: { body: { ...RUN, ...run } },
    [`/runs/${RUN.id}/steps`]: page([step]),
    [`/runs/${RUN.id}/events`]: page([EVENT]),
    [PATH]: { body: { ...PLAN, state: "cancelled" } },
    "/runs": page([RUN]),
  });

  it("shows where a reused step was executed", async () => {
    const step = { ...STEP, state: "reused", attempt: 0, last_attempt: null };
    stubPaths(paths({ recovers_run_id: NEXT }, { ...step, reused_from_run_id: NEXT }));
    render(<RunDetail id={RUN.id} />);
    const row = (await screen.findByText("Check the total")).closest("li")!;
    expect(row).toHaveTextContent("Reused");
    expect(row).toHaveTextContent("Not executed here. Its result comes from 99999999");
    const summary = screen.getByRole("region", { name: "Summary" });
    expect(summary).toHaveTextContent(`Continues ${NEXT}`);
    expect(summary).not.toHaveTextContent("Continued in");
    cleanup();
    stubPaths(paths({ recovered_by_run_id: NEXT }));
    render(<RunDetail id={RUN.id} />);
    const following = await screen.findByRole("region", { name: "Summary" });
    expect(following).toHaveTextContent(`Continued in ${NEXT}`);
    expect(following).not.toHaveTextContent("Continues");
  });

  it("can be continued if it was cancelled, and not if it goes on", async () => {
    const { replies } = stubPaths(paths({ state: "cancelled" }));
    const { unmount } = render(<RunDetail id={RUN.id} />);
    const button = await screen.findByRole("button", { name: "Continue in a new run" });
    await userEvent.click(button);
    expect(screen.getByRole("dialog")).toHaveTextContent("Cancelled22 Dec 2026");
    unmount();
    Object.assign(replies, paths({ state: "running" }));
    render(<RunDetail id={RUN.id} />);
    await screen.findByText("Check the total");
    expect(screen.queryByRole("button", { name: "Continue in a new run" })).toBeNull();
  });
});
