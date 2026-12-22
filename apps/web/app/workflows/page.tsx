import type { Metadata } from "next";
import { WorkflowList } from "@/components/workflow-list";

export const metadata: Metadata = { title: "Workflows" };

export default function WorkflowsPage() {
  return (
    <div className="grid grid-cols-[minmax(0,1fr)] gap-6">
      <header>
        <h1>Workflows</h1>
        <p className="text-muted mt-1">
          Read only for now. They are created and published through the API.
        </p>
      </header>
      <WorkflowList />
    </div>
  );
}
