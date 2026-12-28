"use client";

import { TriangleAlert } from "lucide-react";
import { LoadState } from "@/components/load-state";
import { Cell, Table } from "@/components/table";
import { formatDate } from "@/lib/format";
import { getOperations, WORKER_STATES, worries, type Operations } from "@/lib/operations";
import { usePolling } from "@/lib/polling";

// The workers report every 5 seconds.
const often = () => 5_000;

const seconds = (value: number | null) =>
  value === null ? "–" : value < 120 ? `${Math.round(value)} s` : `${Math.round(value / 60)} min`;

export function OperationsPanel() {
  const polled = usePolling(getOperations, often);
  return (
    <LoadState polled={polled} what="The workers and the queue">
      {(operations) => <Numbers operations={operations} />}
    </LoadState>
  );
}

function Numbers({ operations }: { operations: Operations }) {
  const { orchestrator_active, runs, steps, workers, worker_list } = operations;
  const facts = [
    ["Orchestrator", orchestrator_active ? "Active" : "Not active"],
    ["Busy places", `${workers.busy} of ${workers.capacity}`],
    ...WORKER_STATES.map((state) => [`Workers ${state}`, String(workers[state])]),
    ["Steps waiting", String(steps.waiting)],
    ["Oldest waits for", seconds(steps.oldest_waiting_seconds)],
    ["Runs pending", String(runs.pending)],
    ["Runs running", String(runs.running)],
    ["Expired leases", String(steps.expired_leases)],
    ["Attempts recovered in the last day", String(steps.recovered_last_day)],
  ];
  const found = worries(operations);
  return (
    <>
      {found.length > 0 && (
        <ul
          aria-label="Warnings"
          className="bg-surface border-wait grid gap-2 rounded-lg border p-4 text-sm"
        >
          {found.map((worry) => (
            <li key={worry} className="flex gap-2">
              <TriangleAlert aria-hidden className="text-wait mt-0.5 size-4 shrink-0" />
              <span>
                <strong>Warning:</strong> {worry}
              </span>
            </li>
          ))}
        </ul>
      )}
      <dl className="bg-surface border-line grid gap-4 rounded-lg border p-4 text-sm sm:grid-cols-2 lg:grid-cols-4">
        {facts.map(([name, value]) => (
          <div key={name}>
            <dt className="text-muted">{name}</dt>
            <dd className="font-semibold">{value}</dd>
          </div>
        ))}
      </dl>
      {worker_list.length === 0 ? (
        <p className="text-muted text-sm">No worker has reported in the last day.</p>
      ) : (
        <Table label="Workers" columns={["Name", "State", "Busy places", "Last report"]}>
          {worker_list.map((worker) => (
            <tr key={worker.id}>
              <Cell name="Name" main>
                {worker.name}
              </Cell>
              <Cell name="State">{worker.state}</Cell>
              <Cell name="Busy places">
                {worker.busy} of {worker.capacity}
              </Cell>
              <Cell name="Last report">{formatDate(worker.last_heartbeat_at)}</Cell>
            </tr>
          ))}
        </Table>
      )}
    </>
  );
}
