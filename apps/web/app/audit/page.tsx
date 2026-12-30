import type { Metadata } from "next";
import { Suspense } from "react";
import { AdminOnly } from "@/components/admin-only";
import { AuditLog } from "@/components/audit-log";

export const metadata: Metadata = { title: "Audit log" };

export default function AuditPage() {
  return (
    <div className="grid grid-cols-[minmax(0,1fr)] gap-6">
      <header>
        <h1>Audit log</h1>
        <p className="text-muted mt-1">Who changed what, newest first.</p>
      </header>
      <AdminOnly>
        <Suspense>
          <AuditLog />
        </Suspense>
      </AdminOnly>
    </div>
  );
}
