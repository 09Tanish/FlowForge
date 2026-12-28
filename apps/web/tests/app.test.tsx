import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import DashboardPage from "@/app/page";
import ErrorPage from "@/app/error";
import SettingsPage from "@/app/settings/page";
import WorkflowsPage from "@/app/workflows/page";
import { Shell } from "@/components/shell";
import { SystemStatusProvider } from "@/lib/system-status";
import { HEALTHY, readiness, stubApi } from "./helpers";

const route = vi.hoisted(() => ({ pathname: "/" }));
vi.mock("@/components/operations", () => ({ OperationsPanel: () => null }));
vi.mock("next/navigation", () => ({
  usePathname: () => route.pathname,
  useRouter: () => ({ push: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
}));

function show(page: ReactNode, pathname = "/") {
  route.pathname = pathname;
  return render(
    <SystemStatusProvider>
      <Shell>{page}</Shell>
    </SystemStatusProvider>,
  );
}

afterEach(() => {
  vi.useRealTimers();
});

describe("shell", () => {
  it("links to every section and marks the current one", async () => {
    stubApi({ health: HEALTHY, ready: readiness() });
    show(<WorkflowsPage />, "/workflows");
    const links = within(screen.getByRole("navigation", { name: "Main" })).getAllByRole("link");
    expect(links.map((link) => [link.textContent, link.getAttribute("href")])).toEqual([
      ["Dashboard", "/"],
      ["Workflows", "/workflows"],
      ["Executions", "/executions"],
      ["Schedules", "/schedules"],
      ["Webhooks", "/webhooks"],
      ["Failures", "/failures"],
      ["Credentials", "/credentials"],
      ["Settings", "/settings"],
    ]);
    expect(
      links.filter((link) => link.ariaCurrent === "page" || link.getAttribute("aria-current")),
    ).toEqual([links[1]]);
    expect(await screen.findByText("System healthy")).toBeVisible();
  });

  it("keeps link names when the sidebar is collapsed", async () => {
    stubApi({ health: "pending", ready: "pending" });
    show(<DashboardPage />);
    await userEvent.click(screen.getByRole("button", { name: "Collapse sidebar" }));
    expect(screen.getByRole("button", { name: "Expand sidebar" })).toHaveAttribute(
      "aria-expanded",
      "false",
    );
    expect(screen.getByRole("link", { name: "Workflows" })).toBeInTheDocument();
  });

  it("switches the theme and remembers it", async () => {
    stubApi({ health: "pending", ready: "pending" });
    show(<DashboardPage />);
    await userEvent.click(screen.getByRole("button", { name: /light and dark/ }));
    expect(document.documentElement.dataset.theme).toBe("dark");
    expect(localStorage.getItem("theme")).toBe("dark");
  });
});

describe("system status", () => {
  it("says it is checking until the API answers", () => {
    stubApi({ health: "pending", ready: "pending" });
    show(<DashboardPage />);
    expect(screen.getByText("Connecting to API")).toBeVisible();
    expect(screen.getAllByText("Checking")).toHaveLength(3);
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("names the dependency that is down while the API stays connected", async () => {
    stubApi({ health: HEALTHY, ready: readiness("ok", "unavailable") });
    show(<DashboardPage />);
    expect(await screen.findByRole("alert")).toHaveTextContent("The API can't reach Redis");
    expect(screen.getByText("API connected")).toBeVisible();
    expect(screen.getByText("System unhealthy")).toBeVisible();
  });

  it("explains an unreachable API and recovers on request", async () => {
    const api = stubApi({ health: "down", ready: "down" });
    show(<DashboardPage />);
    expect(await screen.findByRole("alert")).toHaveTextContent("isn't answering");
    expect(screen.getByText("API disconnected")).toBeVisible();
    Object.assign(api, { health: HEALTHY, ready: readiness() });
    await userEvent.click(screen.getByRole("button", { name: "Check again" }));
    expect(await screen.findByText("System healthy")).toBeVisible();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("doesn't contradict itself when only the readiness check fails", async () => {
    stubApi({ health: HEALTHY, ready: { status: 500, body: {} } });
    show(<DashboardPage />);
    expect(await screen.findByRole("alert")).toHaveTextContent("The API works, but it didn't say");
    expect(screen.getByText("API connected")).toBeVisible();
    expect(screen.getAllByText("Unknown")).toHaveLength(2);
  });

  it("notices a change by itself", async () => {
    vi.useFakeTimers();
    const api = stubApi({ health: HEALTHY, ready: readiness() });
    show(<DashboardPage />);
    await act(() => vi.advanceTimersByTimeAsync(0));
    expect(screen.getByText("System healthy")).toBeVisible();
    api.ready = readiness("unavailable");
    await act(() => vi.advanceTimersByTimeAsync(15_000));
    expect(screen.getByRole("alert")).toHaveTextContent("The API can't reach PostgreSQL");
  });
});

describe("pages", () => {
  it("Settings shows the live API version", async () => {
    stubApi({ health: HEALTHY, ready: readiness() });
    show(<SettingsPage />, "/settings");
    expect(await screen.findByText("0.1.0")).toBeVisible();
  });

  it("the error page offers a way back", async () => {
    const reset = vi.fn();
    render(<ErrorPage error={new Error("secret detail")} reset={reset} />);
    expect(screen.queryByText(/secret detail/)).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Load again" }));
    expect(reset).toHaveBeenCalledOnce();
  });
});
