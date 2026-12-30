import type { Metadata } from "next";
import { WebhookDetail } from "@/components/webhook-detail";

export const metadata: Metadata = { title: "Webhook" };

export default async function WebhookPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return (
    <div className="grid grid-cols-[minmax(0,1fr)] gap-6">
      <WebhookDetail key={id} id={id} />
    </div>
  );
}
