import type { Metadata } from "next";
import { Suspense } from "react";
import { RunList } from "@/components/run-list";

export const metadata: Metadata = { title: "Executions" };

export default function ExecutionsPage() {
  return (
    <div className="grid grid-cols-[minmax(0,1fr)] gap-6">
      <header>
        <h1>Executions</h1>
        <p className="text-muted mt-1">Every run of a workflow, newest first.</p>
      </header>
      <Suspense>
        <RunList />
      </Suspense>
    </div>
  );
}
