import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeAll, describe, expect, it, vi } from "vitest";
import { ScheduleDetail } from "@/components/schedule-detail";
import { ScheduleDialog } from "@/components/schedule-dialog";
import { describeRule } from "@/lib/schedules";
import { page, RUN, stubPaths } from "./helpers";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }));

beforeAll(() => {
  HTMLDialogElement.prototype.showModal ??= function (this: HTMLDialogElement) {
    this.open = true;
  };
  HTMLDialogElement.prototype.close ??= function (this: HTMLDialogElement) {
    this.open = false;
  };
});

const SCHEDULE = {
  id: "s",
  workflow_id: "w",
  workflow_version: 1,
  latest_version: 2,
  cron: "30 2 * * mon-fri",
  interval_seconds: null,
  time_zone: "Europe/Berlin",
  missed: "skip",
  overlap: "allow",
  enabled: true,
  paused_reason: null,
  next_at: "2027-03-29T00:30:00Z",
  overdue: false,
  revision: 4,
  input: { n: 1 },
  next_occurrences: ["2027-03-29T00:30:00Z"],
};
const PUBLISHED = {
  id: "w",
  name: "Review orders",
  revision: 1,
  latest_version: 2,
  updated_at: RUN.created_at,
  archived_at: null,
};

describe("rules in words", () => {
  it.each([
    ["* * * * *", "Every minute"],
    ["*/15 * * * *", "Every 15 minutes"],
    ["5 * * * *", "Every hour at minute 5"],
    ["30 2 * * *", "Every day at 02:30"],
    ["0 9 * * mon-fri", "On Monday to Friday at 09:00"],
    ["0 9 * * 0,6", "On Sunday, Saturday at 09:00"],
    ["0 0 13 * *", "On day 13 of each month at 00:00"],
    // Not the same distance every time, or not one of the common forms: as written.
    ["*/7 * * * *", "Cron */7 * * * *"],
    ["0 0 13 * fri", "Cron 0 0 13 * fri"],
    ["0 9 1 1 *", "Cron 0 9 1 1 *"],
  ])("%s", (cron, words) => {
    expect(describeRule({ cron, interval_seconds: null })).toBe(words);
  });

  it("names the largest unit of an interval", () => {
    const rule = (interval_seconds: number) => describeRule({ cron: null, interval_seconds });
    expect([rule(3600), rule(5400), rule(90)]).toEqual([
      "Every hour",
      "Every 90 minutes",
      "Every 90 seconds",
    ]);
  });
});

describe("schedule form", () => {
  const bodies = (fetchStub: { mock: { calls: unknown[] } }) =>
    (fetchStub.mock.calls as [string, RequestInit?][])
      .filter(([, options]) => options?.method)
      .map(([, options]) => ({
        headers: options!.headers as Record<string, string>,
        body: JSON.parse(options!.body as string),
      }));

  it("sends an interval in seconds, and names the refused field", async () => {
    const { fetchStub } = stubPaths({
      "/workflows/w/schedules": {
        status: 422,
        body: { error: { code: "unprocessable_content", fields: ["body.interval_seconds: No"] } },
      },
    });
    render(<ScheduleDialog workflows={[PUBLISHED]} onSaved={vi.fn()} onClose={vi.fn()} />);
    const user = userEvent.setup();
    await user.selectOptions(screen.getByLabelText("Repeat"), "interval");
    await user.clear(screen.getByLabelText("Every"));
    await user.type(screen.getByLabelText("Every"), "2");
    await user.selectOptions(screen.getByLabelText("Unit"), "hour");
    await user.click(screen.getByRole("button", { name: "Create the schedule" }));
    expect(await screen.findByText("interval_seconds: No")).toBeVisible();
    expect(bodies(fetchStub)[0]!.body).toEqual({
      interval_seconds: 7200,
      missed: "skip",
      overlap: "allow",
      input: {},
    });
  });

  it("changes with the revision, without sending back unchanged input", async () => {
    const { fetchStub } = stubPaths({ "/schedules/s": { body: SCHEDULE } });
    const saved = vi.fn();
    render(<ScheduleDialog schedule={SCHEDULE as never} onSaved={saved} onClose={vi.fn()} />);
    const user = userEvent.setup();
    await user.click(screen.getByRole("checkbox", { name: /Run version 2/ }));
    await user.click(screen.getByRole("button", { name: "Save the schedule" }));
    await waitFor(() => expect(saved).toHaveBeenCalled());
    const [{ headers, body }] = bodies(fetchStub) as [ReturnType<typeof bodies>[number]];
    expect(headers["If-Match"]).toBe('"4"');
    expect(body).toEqual({
      cron: "30 2 * * mon-fri",
      time_zone: "Europe/Berlin",
      missed: "skip",
      overlap: "allow",
      version: null,
    });
  });
});

describe("a schedule", () => {
  it("says why it is paused, and what was refused", async () => {
    stubPaths({
      "/schedules/s": {
        body: {
          ...SCHEDULE,
          enabled: false,
          paused_reason: "invalid_version",
          next_at: null,
          next_occurrences: [],
        },
      },
      "/schedules/s/occurrences": page([
        {
          due_at: "2027-03-29T00:30:00Z",
          outcome: "refused",
          run_id: null,
          reason: "workers_outdated",
          missed: 1000,
          missed_at_least: true,
        },
      ]),
    });
    render(<ScheduleDetail id="s" />);
    expect(await screen.findByText(/No run may be created from this version/)).toBeVisible();
    expect(screen.getByRole("button", { name: "Resume" })).toBeEnabled();
    expect(
      await screen.findByText("Refused: the workers are too old for this version"),
    ).toBeVisible();
    expect(screen.getByText("At least 1,000 times")).toBeVisible();
  });

  it("says when no scheduler seems to run", async () => {
    stubPaths({ "/schedules/s": { body: { ...SCHEDULE, overdue: true } } });
    render(<ScheduleDetail id="s" />);
    expect(await screen.findByText(/no scheduler seems to run/)).toBeVisible();
    expect(screen.getByText("Overdue")).toBeVisible();
  });
});
