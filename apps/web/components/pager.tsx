"use client";

import { useState } from "react";

/** Remembers the way through the pages of a list, because the API only knows the next one. */
export function usePages() {
  const [cursors, setCursors] = useState<(string | null)[]>([null]);
  return {
    cursor: cursors[cursors.length - 1] ?? null,
    number: cursors.length,
    back: () => setCursors((all) => (all.length > 1 ? all.slice(0, -1) : all)),
    forward: (cursor: string) => setCursors((all) => [...all, cursor]),
  };
}

type Props = {
  pages: ReturnType<typeof usePages>;
  next: string | null;
  label: string;
};

const BUTTON =
  "border-line bg-surface hover:bg-canvas rounded-md border px-3 py-1.5 text-sm font-medium disabled:opacity-50";

/** Renders nothing if there is only one page. */
export function Pager({ pages, next, label }: Props) {
  if (pages.number === 1 && !next) return null;
  return (
    <nav aria-label={label} className="flex items-center gap-3">
      <button type="button" className={BUTTON} disabled={pages.number === 1} onClick={pages.back}>
        Previous
      </button>
      <span className="text-muted text-sm">Page {pages.number}</span>
      <button
        type="button"
        className={BUTTON}
        disabled={!next}
        onClick={() => next && pages.forward(next)}
      >
        Next
      </button>
    </nav>
  );
}
