import type { Metadata } from "next";
import { Suspense } from "react";
import { FailureList } from "@/components/failure-list";

export const metadata: Metadata = { title: "Failures" };

export default function FailuresPage() {
  return (
    <div className="grid grid-cols-[minmax(0,1fr)] gap-6">
      <header>
        <h1>Failures</h1>
        <p className="text-muted mt-1">
          Every failed execution, latest first. Nothing tries them again automatically.
        </p>
      </header>
      {/* The filters are in the address, which only the browser knows. */}
      <Suspense>
        <FailureList />
      </Suspense>
    </div>
  );
}
