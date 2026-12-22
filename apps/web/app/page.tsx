import { ConnectionError } from "@/components/connection-error";
import { SystemMap } from "@/components/system-map";

const PLANNED = [
  { name: "Running workflows", phase: "Phase 1" },
  { name: "Scheduled runs and scalable workers", phase: "Phase 2" },
  { name: "Visual workflow builder", phase: "Phase 3" },
  { name: "Integrations with other services", phase: "Phase 4" },
  { name: "Sign-in, roles and usage metrics", phase: "Phase 5" },
];

export default function DashboardPage() {
  return (
    <div className="grid gap-10">
      <header>
        <h1>Dashboard</h1>
        <p className="text-muted mt-1">The parts of FlowForge that exist today, checked live.</p>
      </header>
      <section aria-labelledby="system" className="grid gap-4">
        <h2 id="system">System status</h2>
        <ConnectionError />
        <SystemMap />
      </section>
      <section aria-labelledby="planned">
        <h2 id="planned">Not built yet</h2>
        <ul className="border-line divide-line mt-3 max-w-2xl divide-y border-y">
          {PLANNED.map(({ name, phase }) => (
            <li key={name} className="flex justify-between gap-4 py-2.5 text-sm">
              <span>{name}</span>
              <span className="text-muted shrink-0">{phase}</span>
            </li>
          ))}
        </ul>
      </section>
    </div>
  );
}
