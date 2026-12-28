"use client";

import { useId } from "react";

/** A labelled filter. The empty value is "All". */
export function Choice({
  label,
  value,
  options,
  onChange,
}: {
  label: string;
  value: string | null;
  options: [string, string][];
  onChange: (value: string) => void;
}) {
  const id = useId();
  // The address may have a value from another release. Then it has to be visible, too.
  const unknown = value && !options.some(([known]) => known === value);
  return (
    <div className="grid max-w-full gap-1 text-sm">
      <label htmlFor={id} className="text-muted">
        {label}
      </label>
      <select
        id={id}
        value={value ?? ""}
        onChange={(event) => onChange(event.target.value)}
        className="border-line bg-surface max-w-full rounded-md border px-2 py-1.5"
      >
        <option value="">All</option>
        {options.map(([option, words]) => (
          <option key={option} value={option}>
            {words}
          </option>
        ))}
        {unknown && <option value={value}>{value}</option>}
      </select>
    </div>
  );
}
