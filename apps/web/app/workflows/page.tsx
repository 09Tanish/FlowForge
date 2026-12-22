import { Workflow } from "lucide-react";
import type { Metadata } from "next";
import { EmptyState } from "@/components/empty-state";

export const metadata: Metadata = { title: "Workflows" };

export default function WorkflowsPage() {
  return (
    <div className="grid gap-6">
      <h1>Workflows</h1>
      <EmptyState icon={Workflow} title="Workflows aren't available yet">
        The engine that runs them is planned for Phase 1, and the visual builder for Phase 3. Your
        workflows will be listed here.
      </EmptyState>
    </div>
  );
}
