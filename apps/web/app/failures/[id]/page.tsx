import type { Metadata } from "next";
import { FailureDetail } from "@/components/failure-detail";

export const metadata: Metadata = { title: "Failure" };

export default async function FailurePage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return (
    <div className="grid grid-cols-[minmax(0,1fr)] gap-6">
      <FailureDetail key={id} id={id} />
    </div>
  );
}
