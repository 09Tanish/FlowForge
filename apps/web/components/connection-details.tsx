"use client";

import { API_URL } from "@/lib/api";
import { useSystemStatus } from "@/lib/system-status";

export function ConnectionDetails() {
  const { api, version } = useSystemStatus();
  const missing = api === "checking" ? "Checking" : "Unknown while the API is down";
  return (
    <section aria-labelledby="connection">
      <h2 id="connection">Connection</h2>
      <dl className="border-line divide-line mt-3 max-w-2xl divide-y border-y text-sm">
        <div className="flex justify-between gap-4 py-2.5">
          <dt>API address</dt>
          <dd className="text-muted break-all">{API_URL}</dd>
        </div>
        <div className="flex justify-between gap-4 py-2.5">
          <dt>API version</dt>
          <dd className="text-muted">{version ?? missing}</dd>
        </div>
      </dl>
    </section>
  );
}
