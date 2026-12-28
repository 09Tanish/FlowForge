import { ConnectionError } from "@/components/connection-error";
import { OperationsPanel } from "@/components/operations";
import { SystemMap } from "@/components/system-map";

export default function DashboardPage() {
  return (
    <div className="grid gap-10">
      <header>
        <h1>Dashboard</h1>
        <p className="text-muted mt-1">How the system is doing right now.</p>
      </header>
      <section aria-labelledby="system" className="grid gap-4">
        <h2 id="system">System status</h2>
        <ConnectionError />
        <SystemMap />
      </section>
      <section aria-labelledby="work" className="grid gap-4">
        <h2 id="work">Workers and queue</h2>
        <OperationsPanel />
      </section>
    </div>
  );
}
