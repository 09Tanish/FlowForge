import type { Metadata } from "next";
import { ScheduleDetail } from "@/components/schedule-detail";

export const metadata: Metadata = { title: "Schedule" };

export default async function SchedulePage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return (
    <div className="grid grid-cols-[minmax(0,1fr)] gap-6">
      <ScheduleDetail key={id} id={id} />
    </div>
  );
}
