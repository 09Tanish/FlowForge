import type { Metadata } from "next";
import { RunDetail } from "@/components/run-detail";

export const metadata: Metadata = { title: "Execution" };

export default async function ExecutionPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return (
    <div className="grid grid-cols-[minmax(0,1fr)] gap-6">
      <RunDetail key={id} id={id} />
    </div>
  );
}
