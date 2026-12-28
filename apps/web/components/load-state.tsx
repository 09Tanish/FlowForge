"use client";

import { LoaderCircle } from "lucide-react";
import type { ReactNode } from "react";
import { API_URL } from "@/lib/api";
import type { Polled } from "@/lib/polling";

type Props<T> = {
  polled: Polled<T>;
  /** Such as "The workflows". */
  what: string;
  children: (data: T) => ReactNode;
};

/** Shows data, or that it is loading, or why it can't be shown or may be out of date. */
export function LoadState<T>({ polled, what, children }: Props<T>) {
  const { data, error, refreshing, refresh } = polled;
  return (
    <>
      {error && (
        <div
          role="alert"
          className="bg-surface border-bad flex flex-wrap items-center justify-between gap-4 rounded-lg border p-4"
        >
          <div>
            <p className="font-semibold">
              {data === undefined ? `${what} can't be shown` : `${what} may be out of date`}
            </p>
            <p className="text-muted mt-1 text-sm">
              {error.kind === "unreachable"
                ? `The API at ${API_URL} isn't answering.`
                : error.code === "forbidden"
                  ? "Your role doesn't allow this."
                  : error.status === 503
                    ? "The API can't reach its database."
                    : "The API gave an answer this page can't use."}{" "}
              This page tries again by itself.
            </p>
            {error.requestId && (
              <p className="text-muted mt-1 text-sm break-all">Request ID: {error.requestId}</p>
            )}
          </div>
          <button
            type="button"
            onClick={refresh}
            disabled={refreshing}
            className="border-line hover:bg-canvas rounded-md border px-3 py-1.5 text-sm font-medium disabled:opacity-60"
          >
            {refreshing ? "Trying" : "Try again"}
          </button>
        </div>
      )}
      {data !== undefined
        ? children(data)
        : !error && (
            <p role="status" className="text-muted flex items-center gap-2 text-sm">
              <LoaderCircle aria-hidden className="size-4 motion-safe:animate-spin" />
              Loading
            </p>
          )}
    </>
  );
}
