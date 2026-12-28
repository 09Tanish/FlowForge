/** Schedules as docs/api/schedules.md describes them. All requests go through api.ts. */

import {
  isBoolean,
  isNumber,
  isObject,
  isString,
  listOf,
  oneOf,
  orNull,
  page,
  pageOf,
  request,
  shape,
} from "@/lib/api";

export type Missed = "skip" | "latest";
export type Overlap = "allow" | "skip";
export type ScheduleSummary = {
  id: string;
  workflow_id: string;
  workflow_version: number;
  latest_version: number;
  cron: string | null;
  interval_seconds: number | null;
  time_zone: string;
  missed: Missed;
  overlap: Overlap;
  enabled: boolean;
  /** "by_person", "workflow_archived" or "invalid_version". */
  paused_reason: string | null;
  next_at: string | null;
  /** Due for more than a minute: no scheduler seems to work. */
  overdue: boolean;
  revision: number;
};
export type Schedule = ScheduleSummary & {
  input: Record<string, unknown>;
  next_occurrences: string[];
};
export type Occurrence = {
  due_at: string;
  outcome: string;
  run_id: string | null;
  reason: string | null;
  missed: number;
  missed_at_least: boolean;
};
export type Cadence = { cron: string; time_zone: string } | { interval_seconds: number };
export type ScheduleFields = Partial<{
  cron: string;
  interval_seconds: number;
  time_zone: string;
  version: number | null;
  input: Record<string, unknown>;
  missed: Missed;
  overlap: Overlap;
}>;

const SUMMARY = {
  id: isString,
  workflow_id: isString,
  workflow_version: isNumber,
  latest_version: isNumber,
  cron: orNull(isString),
  interval_seconds: orNull(isNumber),
  time_zone: isString,
  missed: oneOf<Missed>("skip", "latest"),
  overlap: oneOf<Overlap>("allow", "skip"),
  enabled: isBoolean,
  paused_reason: orNull(isString),
  next_at: orNull(isString),
  overdue: isBoolean,
  revision: isNumber,
};
const isSchedule = shape<Schedule>({
  ...SUMMARY,
  input: isObject,
  next_occurrences: listOf(isString),
});
const isOccurrence = shape<Occurrence>({
  due_at: isString,
  outcome: isString,
  run_id: orNull(isString),
  reason: orNull(isString),
  missed: isNumber,
  missed_at_least: isBoolean,
});

const path = (id: string) => `/schedules/${encodeURIComponent(id)}`;
const json = (method: string, body: unknown, headers: Record<string, string> = {}) => ({
  method,
  headers: { "Content-Type": "application/json", ...headers },
  body: JSON.stringify(body),
});

/** The filter is a query, such as "workflow_id=…&enabled=false". */
export const getSchedules = (cursor: string | null, filter = "") =>
  request(
    `${page("/schedules", 20, cursor)}${filter && `&${filter}`}`,
    pageOf(shape<ScheduleSummary>(SUMMARY)),
  );
export const getSchedule = (id: string) => request(path(id), isSchedule);
export const createSchedule = (workflowId: string, fields: ScheduleFields) =>
  request(`/workflows/${encodeURIComponent(workflowId)}/schedules`, isSchedule, {
    ...json("POST", fields),
    acceptedStatuses: [201],
  });
export const updateSchedule = (id: string, revision: number, fields: ScheduleFields) =>
  request(path(id), isSchedule, json("PATCH", fields, { "If-Match": `"${revision}"` }));
export const pauseSchedule = (id: string) =>
  request(`${path(id)}/pause`, isSchedule, { method: "POST" });
export const resumeSchedule = (id: string) =>
  request(`${path(id)}/resume`, isSchedule, { method: "POST" });
export const deleteSchedule = (id: string) =>
  request(path(id), (body): body is undefined => body === undefined, {
    method: "DELETE",
    acceptedStatuses: [204],
  });
export const getOccurrences = (id: string, cursor: string | null, limit = 20) =>
  request(page(`${path(id)}/occurrences`, limit, cursor), pageOf(isOccurrence));
export const previewSchedule = (cadence: Cadence) =>
  request(
    "/schedules/preview",
    shape<{ occurrences: string[] }>({ occurrences: listOf(isString) }),
    json("POST", cadence),
  );

const DAYS = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];
const UNITS = [
  [86_400, "day"],
  [3_600, "hour"],
  [60, "minute"],
  [1, "second"],
] as const;

/** The largest unit that divides the interval. */
export function interval(seconds: number): {
  count: number;
  unit: "day" | "hour" | "minute" | "second";
} {
  const [size, unit] = UNITS.find(([size]) => seconds % size === 0) ?? UNITS[3];
  return { count: seconds / size, unit };
}

const every = (count: number, unit: string) =>
  count === 1 ? `Every ${unit}` : `Every ${count} ${unit}s`;

function weekday(text: string): string | null {
  const names = DAYS.map((day) => day.slice(0, 3).toLowerCase());
  const index = /^[0-7]$/.test(text) ? Number(text) % 7 : names.indexOf(text.toLowerCase());
  return DAYS[index] ?? null;
}

function weekdays(field: string): string | null {
  const parts = field.split(",").map((part) => {
    const ends = part.split("-").map(weekday);
    return ends.length <= 2 && ends.every(Boolean) ? ends.join(" to ") : null;
  });
  return parts.every(Boolean) ? parts.join(", ") : null;
}

/** The common forms in words. Everything else is shown as it was written, never guessed. */
export function describeRule({
  cron,
  interval_seconds: seconds,
}: {
  cron: string | null;
  interval_seconds: number | null;
}): string {
  if (seconds !== null) {
    const { count, unit } = interval(seconds);
    return every(count, unit);
  }
  const written = `Cron ${cron}`;
  const fields = (cron ?? "").trim().split(/\s+/);
  if (fields.length !== 5) return written;
  const [minute, hour, day, month, weekdayField] = fields as [
    string,
    string,
    string,
    string,
    string,
  ];
  if (month !== "*") return written;
  const anyDay = day === "*" && weekdayField === "*";
  if (anyDay && hour === "*") {
    if (minute === "*") return "Every minute";
    const step = /^\*\/(\d+)$/.exec(minute)?.[1];
    // Only a step that divides the hour keeps the same distance.
    if (step && 60 % Number(step) === 0) return every(Number(step), "minute");
    if (/^\d+$/.test(minute)) return `Every hour at minute ${Number(minute)}`;
    return written;
  }
  if (!/^\d+$/.test(minute) || !/^\d+$/.test(hour)) return written;
  const time = `${hour.padStart(2, "0")}:${minute.padStart(2, "0")}`;
  if (anyDay) return `Every day at ${time}`;
  if (day === "*") {
    const names = weekdays(weekdayField);
    return names ? `On ${names} at ${time}` : written;
  }
  if (weekdayField === "*" && /^\d+$/.test(day)) return `On day ${day} of each month at ${time}`;
  return written;
}

/** In the zone of the schedule. The times themselves always come from the API. */
export function formatInZone(iso: string, timeZone: string): string {
  const format = (zone: string) =>
    new Intl.DateTimeFormat("en-GB", {
      dateStyle: "medium",
      timeStyle: "short",
      timeZone: zone,
    }).format(new Date(iso));
  try {
    return `${format(timeZone)} (${timeZone})`;
  } catch {
    return `${format("UTC")} (UTC)`; // A zone that this browser doesn't know.
  }
}
