"use client";

import { FORBIDDEN } from "@/lib/explain";
import { useId, useState, type FormEvent, type ReactNode } from "react";
import { Dialog } from "@/components/dialog";
import { BUTTON, INPUT, PRIMARY } from "@/components/styles";
import { ApiError, type WorkflowItem } from "@/lib/api";
import {
  createSchedule,
  formatInZone,
  interval,
  previewSchedule,
  updateSchedule,
  type Cadence,
  type Missed,
  type Overlap,
  type Schedule,
  type ScheduleFields,
} from "@/lib/schedules";
import { asApiError, isUncertain } from "@/lib/workflows";

const SECONDS = { second: 1, minute: 60, hour: 3_600, day: 86_400 };

type Props = {
  /** The one to change. Without it, a new one is made for one of the workflows. */
  schedule?: Schedule;
  workflows?: WorkflowItem[];
  workflowId?: string;
  onSaved: (schedule: Schedule) => void;
  onClose: () => void;
};

function Field({ label, children }: { label: string; children: (id: string) => ReactNode }) {
  const id = useId();
  return (
    <div className="grid content-start gap-1">
      <label htmlFor={id} className="font-medium">
        {label}
      </label>
      {children(id)}
    </div>
  );
}

export function ScheduleDialog({ schedule, workflows, workflowId, onSaved, onClose }: Props) {
  const published = (workflows ?? []).filter((one) => one.latest_version && !one.archived_at);
  const [workflow, setWorkflow] = useState(
    published.find((one) => one.id === workflowId)?.id ?? published[0]?.id ?? "",
  );
  const start = schedule?.interval_seconds ? interval(schedule.interval_seconds) : null;
  const [kind, setKind] = useState(start ? "interval" : "cron");
  const [cron, setCron] = useState(schedule?.cron ?? "0 9 * * mon-fri");
  const [zone, setZone] = useState(schedule?.time_zone ?? "UTC");
  const [count, setCount] = useState(String(start?.count ?? 15));
  const [unit, setUnit] = useState<keyof typeof SECONDS>(start?.unit ?? "minute");
  const [missed, setMissed] = useState<Missed>(schedule?.missed ?? "skip");
  const [overlap, setOverlap] = useState<Overlap>(schedule?.overlap ?? "allow");
  const [initialInput] = useState(JSON.stringify(schedule?.input ?? {}, null, 2));
  const [text, setText] = useState(initialInput);
  const [move, setMove] = useState(false);
  const [times, setTimes] = useState<{ of: string; times: string[] } | null>(null);
  const [state, setState] = useState<"idle" | "sending" | ApiError>("idle");
  const [problem, setProblem] = useState<string | null>(null);

  const cadence: Cadence =
    kind === "cron"
      ? { cron: cron.trim(), time_zone: zone }
      : { interval_seconds: Number(count) * SECONDS[unit] };
  const shown = times?.of === JSON.stringify(cadence) ? times.times : null;
  const zones = ["UTC", ...Intl.supportedValuesOf("timeZone").filter((one) => one !== "UTC")];
  if (!zones.includes(zone)) zones.push(zone);
  const sending = state === "sending";

  const preview = async () => {
    setState("sending");
    try {
      const { occurrences } = await previewSchedule(cadence);
      setTimes({ of: JSON.stringify(cadence), times: occurrences });
      setState("idle");
    } catch (error) {
      setState(asApiError(error));
    }
  };

  const save = async (event: FormEvent) => {
    event.preventDefault();
    let input: unknown;
    try {
      input = JSON.parse(text.trim() || "{}");
    } catch {
      return setProblem("This isn't valid JSON.");
    }
    if (typeof input !== "object" || input === null || Array.isArray(input)) {
      return setProblem('The input has to be an object, such as {"total": 80}.');
    }
    setProblem(null);
    const fields: ScheduleFields = { ...cadence, missed, overlap };
    // Unchanged input isn't sent back: the browser might have rounded its numbers.
    if (!schedule || text !== initialInput) fields.input = input as Record<string, unknown>;
    if (move) fields.version = null;
    setState("sending");
    try {
      onSaved(
        schedule
          ? await updateSchedule(schedule.id, schedule.revision, fields)
          : await createSchedule(workflow, fields),
      );
    } catch (error) {
      setState(asApiError(error));
    }
  };

  return (
    <Dialog
      title={schedule ? "Change the schedule" : "New schedule"}
      onClose={onClose}
      locked={sending}
    >
      {!schedule && !published.length ? (
        <>
          <p>Only a published workflow can be scheduled, and there is none yet.</p>
          <button type="button" onClick={onClose} className={BUTTON}>
            Close
          </button>
        </>
      ) : (
        <form onSubmit={(event) => void save(event)} className="grid gap-3" noValidate>
          {!schedule && (
            <Field label="Workflow">
              {(id) => (
                <select
                  id={id}
                  value={workflow}
                  onChange={(event) => setWorkflow(event.target.value)}
                  className={INPUT}
                >
                  {published.map((one) => (
                    <option key={one.id} value={one.id}>
                      {one.name} (version {one.latest_version})
                    </option>
                  ))}
                </select>
              )}
            </Field>
          )}
          {schedule && schedule.latest_version > schedule.workflow_version && (
            <label className="flex gap-2">
              <input type="checkbox" checked={move} onChange={(e) => setMove(e.target.checked)} />
              Run version {schedule.latest_version} from now on, instead of{" "}
              {schedule.workflow_version}
            </label>
          )}
          <Field label="Repeat">
            {(id) => (
              <select
                id={id}
                value={kind}
                onChange={(event) => setKind(event.target.value)}
                className={INPUT}
              >
                <option value="cron">At times of the calendar (cron)</option>
                <option value="interval">Every so often (interval)</option>
              </select>
            )}
          </Field>
          {kind === "cron" ? (
            <>
              <Field label="Cron expression">
                {(id) => (
                  <>
                    <input
                      id={id}
                      value={cron}
                      onChange={(event) => setCron(event.target.value)}
                      aria-describedby={`${id}-hint`}
                      spellCheck={false}
                      className={`${INPUT} font-mono`}
                    />
                    <p id={`${id}-hint`} className="text-muted text-xs">
                      Minute, hour, day of month, month, weekday.
                    </p>
                  </>
                )}
              </Field>
              <Field label="Time zone">
                {(id) => (
                  <select
                    id={id}
                    value={zone}
                    onChange={(event) => setZone(event.target.value)}
                    className={INPUT}
                  >
                    {zones.map((one) => (
                      <option key={one}>{one}</option>
                    ))}
                  </select>
                )}
              </Field>
            </>
          ) : (
            <div className="grid grid-cols-2 gap-3">
              <Field label="Every">
                {(id) => (
                  <input
                    id={id}
                    type="number"
                    min={1}
                    step={1}
                    value={count}
                    onChange={(event) => setCount(event.target.value)}
                    className={INPUT}
                  />
                )}
              </Field>
              <Field label="Unit">
                {(id) => (
                  <select
                    id={id}
                    value={unit}
                    onChange={(event) => setUnit(event.target.value as keyof typeof SECONDS)}
                    className={INPUT}
                  >
                    {Object.keys(SECONDS).map((one) => (
                      <option key={one} value={one}>
                        {one}s
                      </option>
                    ))}
                  </select>
                )}
              </Field>
            </div>
          )}
          <div className="grid justify-items-start gap-1">
            <button
              type="button"
              disabled={sending}
              onClick={() => void preview()}
              className={BUTTON}
            >
              Show the next times
            </button>
            <div role="status">
              {shown && (
                <ul aria-label="Next times" className="text-muted">
                  {shown.map((time) => (
                    <li key={time}>{formatInZone(time, kind === "cron" ? zone : "UTC")}</li>
                  ))}
                </ul>
              )}
            </div>
          </div>
          <Field label="If a time is missed">
            {(id) => (
              <select
                id={id}
                value={missed}
                onChange={(event) => setMissed(event.target.value as Missed)}
                className={INPUT}
              >
                <option value="skip">Skip it</option>
                <option value="latest">Run once, for the latest one</option>
              </select>
            )}
          </Field>
          <Field label="If the run before hasn't ended">
            {(id) => (
              <select
                id={id}
                value={overlap}
                onChange={(event) => setOverlap(event.target.value as Overlap)}
                className={INPUT}
              >
                <option value="allow">Start another one anyway</option>
                <option value="skip">Skip this time</option>
              </select>
            )}
          </Field>
          <Field label="Input of every run (JSON object)">
            {(id) => (
              <>
                <textarea
                  id={id}
                  value={text}
                  onChange={(event) => setText(event.target.value)}
                  spellCheck={false}
                  aria-invalid={Boolean(problem)}
                  className={`${INPUT} min-h-24 font-mono text-xs`}
                />
                <p className="text-muted text-xs">Don&apos;t put passwords or keys in it.</p>
              </>
            )}
          </Field>
          {problem && (
            <p role="alert" className="text-bad text-xs font-medium">
              {problem}
            </p>
          )}
          {state instanceof ApiError && <Refused error={state} creating={!schedule} />}
          <div className="flex flex-wrap gap-3">
            <button type="submit" disabled={sending} className={PRIMARY}>
              {schedule ? "Save the schedule" : "Create the schedule"}
            </button>
            <button type="button" disabled={sending} onClick={onClose} className={BUTTON}>
              Close
            </button>
          </div>
        </form>
      )}
    </Dialog>
  );
}

function Refused({ error, creating }: { error: ApiError; creating: boolean }) {
  return (
    <div role="alert" className="border-bad border-l-2 pl-3">
      {error.status === 412 ? (
        <p>Somebody else has changed it. Close this, look at it, and change it again.</p>
      ) : isUncertain(error) ? (
        <p>
          No answer arrived.{" "}
          {creating
            ? "Look in the list before trying again, or there may be two."
            : "It isn't certain whether it was saved."}
        </p>
      ) : (
        <>
          <p>
            {error.code === "forbidden"
              ? FORBIDDEN
              : `The API refused it: ${error.code ?? `HTTP ${error.status}`}.`}
          </p>
          {error.fields && (
            <ul>
              {error.fields.map((field) => (
                <li key={field}>{field.replace(/^body\./, "")}</li>
              ))}
            </ul>
          )}
        </>
      )}
    </div>
  );
}
