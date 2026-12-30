"use client";

import { Plus, Trash2 } from "lucide-react";
import { useCallback, useEffect, useId, useState } from "react";
import { BUTTON, INPUT } from "@/components/styles";
import { stable, type NodeType, type Settings, type WorkflowNode } from "@/lib/definition";
import { usePolling } from "@/lib/polling";
import { fieldProblem, fieldsOf, type Field } from "@/lib/schema";
import { getAllCredentials } from "@/lib/connectors";

type Props = {
  node: WorkflowNode;
  type: NodeType;
  disabled: boolean;
  onChange: (settings: Settings, field: string) => void;
  /** Text that isn't in the workflow, because it can't be read, must not get lost by saving. */
  onUnreadable: (field: string, unreadable: boolean) => void;
};

export function SettingsForm({ node, type, disabled, onChange, onUnreadable }: Props) {
  const settings = node.settings ?? {};
  const condition = node.type === "core.condition" || node.type === "data.filter";
  const exists = condition && settings.operator === "exists";
  const fields = fieldsOf(type.settings_schema)
    .filter((field) => !(exists && field.name === "value"))
    // A condition needs a value for every operator except "exists".
    .map((field) =>
      condition && field.name === "value"
        ? { ...field, required: Boolean(settings.operator) }
        : field,
    );
  const change = (name: string, value: unknown) => {
    const next = { ...settings };
    if (value === undefined) delete next[name];
    else next[name] = value;
    if (condition && next.operator === "exists") delete next.value;
    onChange(next, name);
  };
  const unknown = Object.keys(settings).filter(
    (name) => !fieldsOf(type.settings_schema).some((field) => field.name === name),
  );
  if (!fields.length && !unknown.length) {
    return <p className="text-muted">This node has no settings.</p>;
  }
  return (
    <div className="grid gap-4">
      {fields.map((field) => (
        <Control
          key={field.name}
          field={field}
          value={settings[field.name]}
          disabled={disabled}
          onChange={(value) => change(field.name, value)}
          onUnreadable={onUnreadable}
        />
      ))}
      {unknown.length > 0 && (
        <p className="text-muted">
          Settings that this form doesn&apos;t know are kept: {unknown.join(", ")}.
        </p>
      )}
    </div>
  );
}

type ControlProps = {
  field: Field;
  value: unknown;
  disabled: boolean;
  onChange: (value: unknown) => void;
  onUnreadable: Props["onUnreadable"];
};

function Control(props: ControlProps) {
  const { field, value, disabled, onChange } = props;
  const id = useId();
  const [unreadable, setUnreadable] = useState<string | null>(null);
  const problem = unreadable ?? fieldProblem(field, value);
  const common = {
    id,
    disabled,
    className: INPUT,
    "aria-invalid": Boolean(problem),
    "aria-describedby": problem ? `${id}-problem` : undefined,
  };
  const label = `${field.label}${field.required ? "" : " (optional)"}`;
  const { onUnreadable } = props;
  const report = useCallback(
    (reason: string | null) => {
      setUnreadable(reason);
      onUnreadable(field.name, Boolean(reason));
    },
    [field.name, onUnreadable],
  );
  // A field that disappears, such as the value of "exists", takes its text with it.
  useEffect(() => () => onUnreadable(field.name, false), [field.name, onUnreadable]);
  let control;
  switch (field.kind) {
    case "enum":
      control = (
        <select
          {...common}
          value={String(value ?? "")}
          onChange={(event) => onChange(event.target.value || undefined)}
        >
          <option value="">Choose</option>
          {field.schema.enum?.map((option) => (
            <option key={String(option)} value={String(option)}>
              {String(option).replaceAll("_", " ")}
            </option>
          ))}
        </select>
      );
      break;
    case "boolean":
      return (
        <label className="flex items-center gap-2 font-medium">
          <input
            type="checkbox"
            disabled={disabled}
            checked={value === true}
            onChange={(event) => onChange(event.target.checked)}
            className="size-4"
          />
          {label}
        </label>
      );
    case "credential":
      control = <CredentialSelect common={common} value={value} onChange={onChange} />;
      break;
    case "string":
      control = (
        <>
          <input
            {...common}
            value={typeof value === "string" ? value : ""}
            onChange={(event) =>
              onChange(
                event.target.value === "" && !field.required ? undefined : event.target.value,
              )
            }
          />
          {field.name === "body_path" && (
            <label className="flex items-center gap-2">
              <input
                type="checkbox"
                disabled={disabled}
                checked={value === ""}
                onChange={(event) => onChange(event.target.checked ? "" : undefined)}
                className="size-4"
              />
              Send the whole input as the body
            </label>
          )}
          {field.name === "path" && (
            <p className="text-muted text-xs">
              Names and positions with dots, such as order.lines.0. Empty means everything.
            </p>
          )}
        </>
      );
      break;
    case "map":
    case "values":
      return <MapControl {...props} label={label} problem={problem} report={report} />;
    case "numbers":
      control = <Numbers {...common} value={value} onChange={onChange} report={report} />;
      break;
    default:
      control = (
        <TextValue
          {...common}
          number={field.kind === "number"}
          value={value}
          onChange={onChange}
          report={report}
        />
      );
  }
  return (
    <div className="grid gap-1">
      <label htmlFor={id} className="font-medium">
        {label}
      </label>
      {control}
      <Problem id={`${id}-problem`} problem={problem} />
    </div>
  );
}

function Problem({ id, problem }: { id: string; problem: string | null }) {
  if (!problem) return null;
  return (
    <p id={id} className="text-bad text-xs font-medium">
      {problem}
    </p>
  );
}

type Common = { id: string; disabled: boolean; className: string };

/** Keeps what was typed while the workflow has the value that came from it, or the one before. */
function useDraft<T>(value: unknown) {
  const [draft, setDraft] = useState<{ typed: T; of: string } | null>(null);
  const current = stable(value) ?? "";
  return {
    typed: draft && draft.of === current ? draft.typed : null,
    keep: (typed: T, of: unknown) => setDraft({ typed, of: stable(of) ?? "" }),
  };
}

/** A number, or any JSON value. */
function TextValue({
  number,
  value,
  onChange,
  report,
  ...common
}: Common & {
  number: boolean;
  value: unknown;
  onChange: (value: unknown) => void;
  report: (reason: string | null) => void;
}) {
  const draft = useDraft<string>(value);
  const shown =
    draft.typed ??
    (value === undefined ? "" : number ? String(value) : JSON.stringify(value, null, 2));
  const read = (text: string) => {
    let parsed: unknown;
    try {
      parsed = text.trim() === "" ? undefined : (JSON.parse(text) as unknown);
      if (number && parsed !== undefined && typeof parsed !== "number") throw new SyntaxError();
    } catch {
      draft.keep(text, value);
      report(
        number
          ? "Not saved yet: this isn't a number."
          : 'Not saved yet: this isn\'t JSON. Text needs quotes, such as "Hello".',
      );
      return;
    }
    draft.keep(text, parsed);
    report(null);
    onChange(parsed);
  };
  if (number) {
    return (
      <input {...common} inputMode="decimal" value={shown} onChange={(e) => read(e.target.value)} />
    );
  }
  return (
    <textarea
      {...common}
      className={`${common.className} min-h-16 font-mono text-xs`}
      spellCheck={false}
      placeholder='A JSON value, such as 1000, "text" or {"a": 1}'
      value={shown}
      onChange={(event) => read(event.target.value)}
    />
  );
}

type Row = [string, string];

/** What the two columns of a map are, by the name of the setting. */
const COLUMNS: Record<string, [second: string, hint: string]> = {
  query: ["Value", "Parameter name and value."],
  headers: ["Value", "Header name and value. Secrets belong in a credential."],
  body_fields: ["Path", "Field of the body, and the path of the input that it comes from."],
  values: ["Value", 'Field name and a JSON value, such as 1, true or "text".'],
  paths: ["Path", "Field name, and the path of the input that it comes from."],
};

/** A list of HTTP status numbers, separated by commas. */
function Numbers({
  value,
  onChange,
  report,
  ...common
}: Common & {
  value: unknown;
  onChange: (value: unknown) => void;
  report: (reason: string | null) => void;
}) {
  const draft = useDraft<string>(value);
  const shown = draft.typed ?? (Array.isArray(value) ? value.join(", ") : "");
  const read = (text: string) => {
    const parts = text.split(/[\s,]+/).filter(Boolean);
    const numbers = parts.map(Number);
    if (parts.length > 20 || numbers.some((n) => !Number.isInteger(n) || n < 100 || n > 599)) {
      draft.keep(text, value);
      return report("Not saved yet: status numbers from 100 to 599, at most 20.");
    }
    const next = numbers.length ? numbers : undefined;
    draft.keep(text, next);
    report(null);
    onChange(next);
  };
  return (
    <input
      {...common}
      inputMode="numeric"
      placeholder="Empty: every 2xx"
      value={shown}
      onChange={(event) => read(event.target.value)}
    />
  );
}

function MapControl({
  field,
  value,
  disabled,
  onChange,
  label,
  problem,
  report,
}: ControlProps & {
  label: string;
  problem: string | null;
  report: (reason: string | null) => void;
}) {
  const id = useId();
  const draft = useDraft<Row[]>(value);
  const json = field.kind === "values";
  const [second, hint] = COLUMNS[field.name] ?? [
    "Field",
    "New name, and the field that it comes from.",
  ];
  const rows: Row[] =
    draft.typed ??
    Object.entries((value ?? {}) as Record<string, unknown>).map(([k, v]) => [
      k,
      json ? JSON.stringify(v) : String(v),
    ]);
  const edit = (next: Row[]) => {
    const names = next.map(([name]) => name);
    const reason = names.includes("")
      ? "Not saved yet: every entry needs a name."
      : new Set(names).size < names.length
        ? "Not saved yet: two entries have the same name."
        : json && next.some(([, text]) => !isJson(text))
          ? 'Not saved yet: every value has to be JSON. Text needs quotes, such as "Hello".'
          : null;
    report(reason);
    if (reason) return draft.keep(next, value);
    const entries = next.map(([name, text]) => [name, json ? (JSON.parse(text) as unknown) : text]);
    const map = next.length ? Object.fromEntries(entries) : undefined;
    draft.keep(next, map);
    onChange(map);
  };
  const set = (index: number, side: 0 | 1, text: string) =>
    edit(
      rows.map((row, i) =>
        i === index ? ((side === 0 ? [text, row[1]] : [row[0], text]) as Row) : row,
      ),
    );
  return (
    <fieldset className="grid gap-2">
      <legend className="mb-1 font-medium">{label}</legend>
      <p className="text-muted text-xs">{hint}</p>
      {rows.map(([name, from], index) => (
        <div key={index} className="flex items-center gap-1.5">
          <input
            aria-label={`Name ${index + 1}`}
            disabled={disabled}
            value={name}
            onChange={(event) => set(index, 0, event.target.value)}
            className={INPUT}
          />
          <input
            aria-label={`${second} ${index + 1}`}
            disabled={disabled}
            value={from}
            onChange={(event) => set(index, 1, event.target.value)}
            className={INPUT}
          />
          <button
            type="button"
            disabled={disabled}
            aria-label={`Remove entry ${index + 1}`}
            onClick={() => edit(rows.filter((_, i) => i !== index))}
            className={`${BUTTON} px-2`}
          >
            <Trash2 aria-hidden className="size-4" />
          </button>
        </div>
      ))}
      <button
        type="button"
        disabled={disabled || rows.some(([name]) => !name)}
        onClick={() => edit([...rows, ["", ""]])}
        className={`${BUTTON} justify-self-start`}
      >
        <Plus aria-hidden className="size-4" />
        Add entry
      </button>
      <Problem id={`${id}-problem`} problem={problem} />
    </fieldset>
  );
}

const isJson = (text: string) => {
  try {
    JSON.parse(text);
    return true;
  } catch {
    return false;
  }
};

const never = () => null;

function CredentialSelect({
  common,
  value,
  onChange,
}: {
  common: Common;
  value: unknown;
  onChange: (value: unknown) => void;
}) {
  const { data, error } = usePolling(getAllCredentials, never);
  const current = typeof value === "string" ? value : "";
  const chosen = data?.find((credential) => credential.id === current);
  return (
    <>
      <select
        {...common}
        value={current}
        onChange={(event) => onChange(event.target.value || undefined)}
      >
        <option value="">None</option>
        {data?.map((credential) => (
          <option
            key={credential.id}
            value={credential.id}
            disabled={Boolean(credential.disabled_at) && credential.id !== current}
          >
            {credential.name} ({credential.kind}){credential.disabled_at && " - disabled"}
          </option>
        ))}
        {current && !chosen && <option value={current}>{current}</option>}
      </select>
      {current && data && (!chosen || chosen.disabled_at) && (
        <p className="text-bad text-xs font-medium">
          This credential doesn&apos;t exist or is disabled. Choose another one.
        </p>
      )}
      {chosen && !chosen.disabled_at && (
        <p className="text-muted text-xs">Sent only to: {chosen.allowed_hosts.join(", ")}</p>
      )}
      {error && (
        <p className="text-muted text-xs">
          The credentials can&apos;t be loaded. The saved one is kept.
        </p>
      )}
      {data?.length === 0 && <p className="text-muted text-xs">There are no credentials.</p>}
    </>
  );
}
