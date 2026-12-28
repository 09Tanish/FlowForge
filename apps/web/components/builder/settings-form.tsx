"use client";

import { Plus, Trash2 } from "lucide-react";
import { useCallback, useEffect, useId, useState } from "react";
import { BUTTON, INPUT } from "@/components/styles";
import type { ApiError } from "@/lib/api";
import { stable, type NodeType, type Settings, type WorkflowNode } from "@/lib/definition";
import { usePolling } from "@/lib/polling";
import { fieldProblem, fieldsOf, type Field } from "@/lib/schema";
import { getCredentials } from "@/lib/workflows";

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
  const condition = node.type === "core.condition";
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
        <input
          {...common}
          value={typeof value === "string" ? value : ""}
          onChange={(event) =>
            onChange(event.target.value === "" && !field.required ? undefined : event.target.value)
          }
        />
      );
      break;
    case "map":
      return <MapControl {...props} label={label} problem={problem} report={report} />;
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

function MapControl({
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
  const rows: Row[] =
    draft.typed ??
    Object.entries((value ?? {}) as Record<string, unknown>).map(([k, v]) => [k, String(v)]);
  const edit = (next: Row[]) => {
    const names = next.map(([name]) => name);
    const reason = names.includes("")
      ? "Not saved yet: every entry needs a name."
      : new Set(names).size < names.length
        ? "Not saved yet: two entries have the same name."
        : null;
    report(reason);
    if (reason) return draft.keep(next, value);
    const map = next.length ? Object.fromEntries(next) : undefined;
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
      <p className="text-muted text-xs">New name, and the field that it comes from.</p>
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
            aria-label={`Field ${index + 1}`}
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
  const { data, error } = usePolling(getCredentials, never);
  const current = typeof value === "string" ? value : "";
  return (
    <>
      <select
        {...common}
        value={current}
        onChange={(event) => onChange(event.target.value || undefined)}
      >
        <option value="">None</option>
        {data?.items.map((credential) => (
          <option key={credential.id} value={credential.id}>
            {credential.name} ({credential.kind})
          </option>
        ))}
        {current && !data?.items.some((c) => c.id === current) && (
          <option value={current}>{current}</option>
        )}
      </select>
      {error && <p className="text-muted text-xs">{credentialProblem(error)}</p>}
      {data?.items.length === 0 && <p className="text-muted text-xs">There are no credentials.</p>}
    </>
  );
}

const credentialProblem = (error: ApiError) =>
  error.status === 404
    ? "This API can't list credentials yet. The saved one is kept."
    : "The credentials can't be loaded. The saved one is kept.";
