import type { ReactNode } from "react";

/** A table on wide screens. On narrow ones, each row becomes a block that names its values. */
export function Table({
  label,
  columns,
  children,
}: {
  label: string;
  columns: string[];
  children: ReactNode;
}) {
  return (
    <table
      aria-label={label}
      className="bg-surface border-line w-full border-separate border-spacing-0 rounded-lg border text-sm max-lg:block"
    >
      <thead className="max-lg:sr-only">
        <tr>
          {columns.map((column) => (
            <th
              key={column}
              scope="col"
              className="text-muted px-4 py-2.5 text-left font-medium whitespace-nowrap"
            >
              {column}
            </th>
          ))}
        </tr>
      </thead>
      <tbody className="max-lg:block max-lg:[&>tr]:block max-lg:[&>tr]:py-3 max-lg:[&>tr+tr]:border-t max-lg:[&>tr+tr]:border-line">
        {children}
      </tbody>
    </table>
  );
}

export function Cell({
  name,
  main = false,
  children,
}: {
  name: string;
  main?: boolean;
  children: ReactNode;
}) {
  return (
    <td className="lg:border-line px-4 max-lg:flex max-lg:gap-3 max-lg:py-0.5 lg:border-t lg:py-2.5 lg:align-top">
      <span className="text-muted w-32 shrink-0 lg:hidden">{name}</span>
      <span
        className={`min-w-0 break-words [overflow-wrap:anywhere] ${main ? "font-semibold" : ""}`}
      >
        {children}
      </span>
    </td>
  );
}
