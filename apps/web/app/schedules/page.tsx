import type { Metadata } from "next";
import { Suspense } from "react";
import { ScheduleList } from "@/components/schedule-list";

export const metadata: Metadata = { title: "Schedules" };

export default function SchedulesPage() {
  return (
    <div className="grid grid-cols-[minmax(0,1fr)] gap-6">
      <header>
        <h1>Schedules</h1>
        <p className="text-muted mt-1">Runs that start by themselves.</p>
      </header>
      <Suspense>
        <ScheduleList />
      </Suspense>
    </div>
  );
}
