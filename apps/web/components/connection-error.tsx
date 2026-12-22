"use client";

import { RotateCw } from "lucide-react";
import { API_URL } from "@/lib/api";
import { useSystemStatus } from "@/lib/system-status";

/** Says what is wrong and how to fix it. Renders nothing while all is well. */
export function ConnectionError() {
  const { api, postgres, redis, overall, error, refreshing, refresh } = useSystemStatus();
  if (overall !== "unavailable") return null;

  const down = [postgres === "unavailable" && "PostgreSQL", redis === "unavailable" && "Redis"]
    .filter(Boolean)
    .join(" and ");

  let title = `The API can't reach ${down}`;
  let advice = "Check the containers with “docker compose ps”. This page updates by itself.";
  if (api !== "ok" && error?.kind === "unreachable") {
    title = `The API at ${API_URL} isn't answering`;
    advice = "Start it with “docker compose up”. This page updates by itself.";
  } else if (api === "ok" && error) {
    title = "The API works, but it didn't say whether PostgreSQL and Redis do";
    advice = "Look at its log with “docker compose logs api”. This page updates by itself.";
  } else if (error) {
    title = "The API gave an answer this page can't use";
    advice = `Check that ${API_URL} is the FlowForge API.`;
  }

  return (
    <div
      role="alert"
      className="bg-surface border-bad flex flex-wrap items-center justify-between gap-4 rounded-lg border p-4"
    >
      <div>
        <p className="font-semibold">{title}</p>
        <p className="text-muted mt-1 text-sm">{advice}</p>
        {error?.requestId && (
          <p className="text-muted mt-1 text-sm">Request ID: {error.requestId}</p>
        )}
      </div>
      <button
        type="button"
        onClick={refresh}
        disabled={refreshing}
        className="border-line hover:bg-canvas inline-flex items-center gap-2 rounded-md border px-3 py-1.5 text-sm font-medium disabled:opacity-60"
      >
        <RotateCw
          aria-hidden
          className={`size-4 ${refreshing ? "motion-safe:animate-spin" : ""}`}
        />
        {refreshing ? "Checking" : "Check again"}
      </button>
    </div>
  );
}
