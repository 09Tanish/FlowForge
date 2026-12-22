import { ListChecks } from "lucide-react";
import type { Metadata } from "next";
import { EmptyState } from "@/components/empty-state";

export const metadata: Metadata = { title: "Executions" };

export default function ExecutionsPage() {
  return (
    <div className="grid gap-6">
      <h1>Executions</h1>
      <EmptyState icon={ListChecks} title="Executions aren't available yet">
        Running workflows is planned for Phase 1. Each run and its result will be listed here.
      </EmptyState>
    </div>
  );
}
