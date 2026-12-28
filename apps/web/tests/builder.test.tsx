import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeAll, describe, expect, it, vi } from "vitest";
import { Builder } from "@/components/builder/builder";
import { RunButton } from "@/components/run-dialog";
import { RunGraph } from "@/components/run-graph";
import { RunTiming } from "@/components/run-timing";
import contracts from "./node-types.json";
import { page, RUN, stubPaths, TIMING } from "./helpers";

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

const draft = (name: string, nodes: object[] = []) => ({
  schema_version: 1,
  id: "w",
  version: 1,
  name,
  description: "",
  nodes,
  edges: [],
  metadata: {},
});
const workflow = (name: string, revision: number, nodes: object[] = []) => ({
  id: "w",
  name,
  revision,
  latest_version: null,
  updated_at: RUN.created_at,
  archived_at: null,
  draft: draft(name, nodes),
});
const CONDITION = {
  id: "check",
  type: "core.condition",
  type_version: 1,
  name: "Check",
  settings: { field: "total", operator: "greater_than", value: 1000 },
  metadata: { editor: { x: 0, y: 0 } },
};

type Call = [string, RequestInit?];
const sent = (fetchStub: { mock: { calls: unknown[] } }, method: string) =>
  (fetchStub.mock.calls as Call[])
    .filter(([, options]) => options?.method === method)
    .map(([, options]) => ({
      headers: options!.headers as Record<string, string>,
      body: options!.body ? JSON.parse(options!.body as string) : undefined,
    }));

/** Reading gives `current`; each change is answered by the next of `answers`. */
function server(current: () => object, answers: { status: number; body: unknown }[]) {
  const stub = stubPaths({ "/node-types": { body: contracts } });
  const read = stub.fetchStub.getMockImplementation()!;
  stub.fetchStub.mockImplementation((async (url: string, options?: RequestInit) => {
    if (options?.method) {
      const answer = answers.shift()!;
      return Response.json(answer.body, { status: answer.status });
    }
    return url.endsWith("/workflows/w") ? Response.json(current()) : read(url);
  }) as typeof read);
  return stub.fetchStub;
}

const rename = async (text: string) => {
  const name = await screen.findByRole("textbox", { name: "Name" });
  await userEvent.clear(name);
  await userEvent.type(name, text);
};
const save = () => userEvent.click(screen.getByRole("button", { name: "Save" }));
const OUTDATED = { status: 412, body: { error: { code: "revision_outdated" } } };

describe("saving after somebody else", () => {
  it("shows both, and overwrites only after a second confirmation", async () => {
    let current: object = workflow("Orders", 1);
    const fetchStub = server(() => current, [OUTDATED, { status: 200, body: workflow("Mine", 3) }]);
    render(<Builder id="w" />);
    await rename("Mine");
    expect(screen.getByText("● Unsaved changes")).toBeVisible();
    current = workflow("Theirs", 2);
    await save();
    const dialog = await screen.findByRole("dialog", {
      name: "Somebody else has saved this workflow",
    });
    expect(within(dialog).getByRole("row", { name: /Name/ })).toHaveTextContent("MineTheirs");
    expect(sent(fetchStub, "PATCH")[0]?.headers["If-Match"]).toBe('"1"');

    await userEvent.click(within(dialog).getByRole("button", { name: "Save mine over it" }));
    expect(sent(fetchStub, "PATCH")).toHaveLength(1);
    await userEvent.click(
      within(dialog).getByRole("button", { name: "Yes, replace the other version" }),
    );
    await waitFor(() => expect(screen.getByText("All changes saved")).toBeVisible());
    expect(sent(fetchStub, "PATCH")[1]).toMatchObject({
      headers: { "If-Match": '"2"' },
      body: { name: "Mine" },
    });
  });

  it("can load the other version instead", async () => {
    let current: object = workflow("Orders", 1);
    const fetchStub = server(() => current, [OUTDATED]);
    render(<Builder id="w" />);
    await rename("Mine");
    current = workflow("Theirs", 2);
    await save();
    await userEvent.click(await screen.findByRole("button", { name: "Load the other version" }));
    expect(screen.getByRole("heading", { level: 1, name: "Theirs" })).toBeVisible();
    expect(screen.getByText("All changes saved")).toBeVisible();
    expect(sent(fetchStub, "PATCH")).toHaveLength(1);
  });

  it("is quiet if its own answer got lost", async () => {
    let current: object = workflow("Orders", 1);
    server(() => current, [OUTDATED]);
    render(<Builder id="w" />);
    await rename("Mine");
    current = workflow("Mine", 2);
    await save();
    expect(await screen.findByText("All changes saved")).toBeVisible();
    expect(screen.queryByRole("dialog")).toBeNull();
  });
});

describe("builder", () => {
  it("undoes with the keyboard, warns before leaving, and lists issues", async () => {
    const fetchStub = server(
      () => workflow("Orders", 1),
      [
        { status: 200, body: workflow("Orders", 1) },
        {
          status: 200,
          body: {
            is_valid: false,
            issues: [
              {
                code: "no_start",
                severity: "error",
                message: "No node starts the workflow.",
                path: "",
                nodes: [],
                edges: [],
                hint: null,
              },
            ],
          },
        },
      ],
    );
    render(<Builder id="w" />);
    await userEvent.click(await screen.findByRole("button", { name: "Add Constant value" }));
    expect(screen.getByRole("textbox", { name: "Node name" })).toHaveValue("Constant value");
    const leaving = new Event("beforeunload", { cancelable: true });
    window.dispatchEvent(leaving);
    expect(leaving.defaultPrevented).toBe(true);
    act(() => void fireEvent.keyDown(document.body, { key: "z", ctrlKey: true }));
    expect(screen.getByText("All changes saved")).toBeVisible();
    fireEvent.keyDown(document.body, { key: "Z", ctrlKey: true, shiftKey: true });
    expect(screen.getByText("● Unsaved changes")).toBeVisible();
    await userEvent.click(screen.getByRole("button", { name: "Check" }));
    const issues = await screen.findByRole("region", { name: "Issues" });
    expect(issues).toHaveTextContent("No node starts the workflow.");
    expect(sent(fetchStub, "PATCH")[0]?.body.nodes).toHaveLength(1);
  });

  it("hides the value of a condition for 'exists', and doesn't save unreadable JSON", async () => {
    const fetchStub = server(
      () => workflow("Orders", 1, [CONDITION]),
      [{ status: 200, body: workflow("Orders", 2, [CONDITION]) }],
    );
    render(<Builder id="w" />);
    // React Flow hides nodes until it can measure them, which jsdom can't.
    const card = await screen.findByTitle("Check");
    fireEvent.click(card);
    const value = await screen.findByRole("textbox", { name: "Value" });
    await userEvent.clear(value);
    await userEvent.type(value, "abc");
    expect(screen.getByText(/this isn't JSON/)).toBeVisible();
    expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();
    await userEvent.selectOptions(screen.getByRole("combobox", { name: "Operator" }), "exists");
    expect(screen.queryByRole("textbox", { name: "Value" })).toBeNull();
    await save();
    expect(sent(fetchStub, "PATCH")[0]?.body.nodes[0].settings).toEqual({
      field: "total",
      operator: "exists",
    });
  });
});

describe("starting a run", () => {
  it("repeats a request without an answer with the same key", async () => {
    const stub = stubPaths({
      "/workflows/w/versions": page([{ version: 2, published_at: RUN.created_at }]),
    });
    const read = stub.fetchStub.getMockImplementation()!;
    let answers = 0;
    stub.fetchStub.mockImplementation((async (url: string, options?: RequestInit) => {
      if (!options?.method) return read(url);
      answers += 1;
      if (answers === 1) throw new TypeError("lost");
      return Response.json({ id: "r1" }, { status: 201 });
    }) as typeof read);
    render(<RunButton workflowId="w" label="Run" version={2} input={{ total: 1 }} />);
    await userEvent.click(screen.getByRole("button", { name: "Run" }));
    await userEvent.click(screen.getByRole("button", { name: "Start the run" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("never creates a second one");
    await userEvent.click(screen.getByRole("button", { name: "Start the run" }));
    await waitFor(() => expect(router.push).toHaveBeenCalledWith("/executions/r1"));
    const [first, second] = sent(stub.fetchStub, "POST");
    expect(first?.headers["Idempotency-Key"]).toMatch(/^[0-9a-f]{32}$/);
    expect(second?.headers["Idempotency-Key"]).toBe(first?.headers["Idempotency-Key"]);
    expect(second?.body).toEqual({ version: 2, input: { total: 1 } });
  });
});

describe("timeline", () => {
  const entry = {
    node_id: "a",
    name: "Report",
    attempt: 2,
    phase: "executing",
    outcome: null,
    error_code: null,
    queue_ms: null,
    executing_ms: 4000,
    retry_ms: null,
  };

  it("says where the time went, and what isn't known", async () => {
    stubPaths({ [`/runs/${RUN.id}/timeline`]: { body: { ...TIMING, items: [entry] } } });
    render(<RunTiming id={RUN.id} active={false} />);
    expect(
      await screen.findByText("Most of the time went into executing steps: 4.0 s of 4.3 s."),
    ).toBeVisible();
    const row = screen.getByRole("row", { name: /Report, attempt 2/ });
    expect(row).toHaveTextContent("Executing");
    expect(row).toHaveTextContent("Queuenot known");
    expect(screen.getByText("Waiting for a worker")).toBeVisible();
  });
});

describe("a run that the engine can't read", () => {
  it("says so while it isn't finished", async () => {
    stubPaths({
      "/workflows/w/versions/3": {
        body: {
          version: 3,
          definition: draft("Old", [
            { id: "x", type: "later.node", type_version: 1, name: "From later" },
          ]),
        },
      },
      "/node-types": { body: contracts },
      [`/runs/${RUN.id}/steps`]: page([]),
    });
    render(<RunGraph runId={RUN.id} workflowId="w" version={3} active />);
    expect(await screen.findByRole("alert")).toHaveTextContent("From later (later.node)");
  });
});
