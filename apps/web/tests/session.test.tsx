import { act, cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";
import { SessionGate } from "@/components/session-gate";
import { WorkflowList } from "@/components/workflow-list";
import { forgetSession, getRun, getSession, signIn, startSession } from "@/lib/api";
import { RUN } from "./helpers";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }));

const access = (token: string, role = "editor") => ({
  access_token: token,
  expires_in: 900,
  name: "maria",
  role,
  must_change_password: false,
});
const refusal = (status: number, code: string, headers?: HeadersInit) =>
  Response.json({ error: { code, message: code } }, { status, headers });

/** An API with sign-in. `valid` is the only token it accepts. */
function stubAuth({ role = "editor", valid = "t1" } = {}) {
  const api = { valid, next: "t1", session: true, calls: [] as string[] };
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init: RequestInit) => {
      const path = url.replace(/^.*\/api\/v1/, "").replace(/\?.*/, "");
      const bearer = new Headers(init.headers).get("Authorization");
      api.calls.push(`${path} ${bearer ?? "-"} ${init.credentials ?? "-"}`);
      if (path === "/auth") return Response.json({ enabled: true, needs_first_user: false });
      if (path === "/auth/refresh") {
        return api.session ? Response.json(access(api.next, role)) : refusal(401, "not_signed_in");
      }
      if (path === "/auth/sign-in")
        return refusal(429, "too_many_requests", { "Retry-After": "600" });
      if (bearer !== `Bearer ${api.valid}`) return refusal(401, "not_signed_in");
      if (path === "/workflows") return Response.json({ items: [], next_cursor: null });
      return Response.json({ ...RUN, id: "r" });
    }),
  );
  return api;
}
const count = (calls: string[], path: string) =>
  calls.filter((call) => call.startsWith(`${path} `)).length;

beforeAll(() => {
  HTMLDialogElement.prototype.showModal ??= function (this: HTMLDialogElement) {
    this.open = true;
  };
  HTMLDialogElement.prototype.close ??= function (this: HTMLDialogElement) {
    this.open = false;
  };
});
afterEach(() => {
  cleanup();
  forgetSession();
  vi.useRealTimers();
});

describe("the access token", () => {
  it("is renewed once for requests that fail together, and each is repeated once", async () => {
    const api = stubAuth();
    await startSession();
    api.valid = api.next = "t2";
    api.calls.length = 0;

    await Promise.all([getRun("a"), getRun("b"), getRun("c")]);

    expect(count(api.calls, "/auth/refresh")).toBe(1);
    expect(api.calls.filter((call) => call.startsWith("/runs/"))).toHaveLength(6);
    expect(api.calls).toContain("/runs/a Bearer t2 -");
    // The cookie goes to /auth, and nowhere else.
    expect(api.calls.filter((call) => call.endsWith("include"))).toEqual([
      "/auth/refresh Bearer t1 include",
    ]);
  });

  it("is not tried a third time", async () => {
    const api = stubAuth();
    await startSession();
    api.valid = "somebody else's";
    api.calls.length = 0;

    await expect(getRun("a")).rejects.toMatchObject({ status: 401 });

    expect(count(api.calls, "/runs/a")).toBe(2);
    expect(count(api.calls, "/auth/refresh")).toBe(1);
  });

  it("is never put into the storage of the browser", async () => {
    const stored = vi.spyOn(Storage.prototype, "setItem");
    stubAuth();
    await startSession();
    await getRun("a");

    expect(stored).not.toHaveBeenCalled();
    expect(localStorage).toHaveLength(0);
    expect(sessionStorage).toHaveLength(0);
  });

  it("is renewed a minute before it expires", async () => {
    vi.useFakeTimers();
    const api = stubAuth();
    await startSession();
    api.calls.length = 0;

    await vi.advanceTimersByTimeAsync(839_000);
    expect(api.calls).toEqual([]);
    await vi.advanceTimersByTimeAsync(2_000);
    expect(count(api.calls, "/auth/refresh")).toBe(1);
  });

  it("ends the session when the cookie is refused", async () => {
    const api = stubAuth();
    await startSession();
    api.session = false;
    api.valid = "t2";

    await expect(getRun("a")).rejects.toMatchObject({ status: 401 });

    expect(getSession()).toMatchObject({ state: "signed_out", was: "maria" });
  });
});

describe("the sign-in", () => {
  const app = (
    <SessionGate>
      <WorkflowList />
    </SessionGate>
  );

  it("is asked for without a session, and says how long to wait", async () => {
    const api = stubAuth();
    api.session = false;
    render(app);

    await userEvent.type(await screen.findByLabelText("Name"), "maria");
    expect(screen.getByLabelText("Name")).toHaveAttribute("autocomplete", "username");
    const password = screen.getByLabelText("Password");
    expect(password).toHaveAttribute("autocomplete", "current-password");
    await userEvent.type(password, "wrong");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Try again in 10 minutes.");
    expect(screen.queryByText("No workflows yet")).not.toBeInTheDocument();
    await expect(signIn("maria", "x")).rejects.toMatchObject({ retryAfter: 600 });
  });

  it("names the command when there is no user yet", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => Response.json({ enabled: true, needs_first_user: true })),
    );
    render(app);

    expect(await screen.findByText(/flowforge_api create-admin NAME/)).toBeInTheDocument();
  });

  it("keeps the page while a session that ended is renewed", async () => {
    const api = stubAuth();
    render(app);
    const field = await screen.findByLabelText("Name of a new workflow");
    await userEvent.type(field, "Not saved yet");

    api.session = false;
    api.valid = "t2";
    await act(() => getRun("a").catch(() => {}));

    expect(screen.getByRole("dialog", { name: "Sign in again", hidden: true })).toBeInTheDocument();
    expect(field).toHaveValue("Not saved yet");
  });

  it("offers a viewer nothing that changes anything", async () => {
    stubAuth({ role: "viewer" });
    render(app);

    expect(await screen.findByText("No workflows yet")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "New workflow" })).not.toBeInTheDocument();
    expect(screen.getByText(/needs the role editor/)).toBeInTheDocument();
  });
});
