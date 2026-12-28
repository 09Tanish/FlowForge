import type { Metadata } from "next";
import { Suspense } from "react";
import { WebhookList } from "@/components/webhook-list";

export const metadata: Metadata = { title: "Webhooks" };

export default function WebhooksPage() {
  return (
    <div className="grid grid-cols-[minmax(0,1fr)] gap-6">
      <header>
        <h1>Webhooks</h1>
        <p className="text-muted mt-1">Runs that another system starts.</p>
      </header>
      <Suspense>
        <WebhookList />
      </Suspense>
    </div>
  );
}
