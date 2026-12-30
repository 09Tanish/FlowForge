import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeAll, describe, expect, it, vi } from "vitest";
import { AuditLog } from "@/components/audit-log";
import { UserList } from "@/components/user-list";
import { page, stubPaths } from "./helpers";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
}));

const ADMIN = {
  id: "aaaaaaaa-0000-0000-0000-000000000000",
  name: "maria",
  role: "admin",
  must_change_password: false,
  disabled_at: null,
  signed_in_at: null,
  created_at: "2026-12-01T10:00:00Z",
};
const entry = (id: number, action: string, target_id: string) => ({
  id,
  at: "2026-12-28T12:00:00Z",
  user_id: ADMIN.id,
  user_name: "maria",
  action,
  target_id,
  about: action === "change_user" ? { role: "viewer" } : null,
  request_id: "r",
});

beforeAll(() => {
  HTMLDialogElement.prototype.showModal ??= function (this: HTMLDialogElement) {
    this.open = true;
  };
  HTMLDialogElement.prototype.close ??= function (this: HTMLDialogElement) {
    this.open = false;
  };
});

describe("users", () => {
  it("shows why the last administrator can't be disabled", async () => {
    const message = "This is the last administrator. Nobody could manage users any more.";
    const { fetchStub } = stubPaths({
      "/users": page([ADMIN]),
      [`/users/${ADMIN.id}`]: {
        status: 409,
        body: { error: { code: "last_administrator", message } },
      },
    });
    render(<UserList />);

    await userEvent.click(await screen.findByRole("button", { name: "Disable of maria" }));
    expect(fetchStub).toHaveBeenCalledTimes(1);
    await userEvent.click(screen.getByRole("button", { name: "Disable the user" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(message);
  });
});

describe("the audit log", () => {
  it("names actions and links to what can be opened", async () => {
    stubPaths({
      "/users": page([ADMIN]),
      "/audit": page([
        entry(3, "change_user", ADMIN.id),
        entry(2, "cancel_run", "run-1"),
        entry(1, "delete_schedule", "gone-1"),
      ]),
    });
    render(<AuditLog />);

    const table = await screen.findByRole("table", { name: "Audit log" });
    expect(within(table).getByText("Changed a user")).toBeInTheDocument();
    expect(within(table).getByText("role: viewer")).toBeInTheDocument();
    expect(within(table).getByRole("link", { name: "run-1" })).toHaveAttribute(
      "href",
      "/executions/run-1",
    );
    // A deleted schedule has no page any more.
    expect(within(table).queryByRole("link", { name: "gone-1" })).not.toBeInTheDocument();
  });
});
