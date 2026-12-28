import type { Metadata } from "next";
import { Builder } from "@/components/builder/builder";

export const metadata: Metadata = { title: "Workflow" };

export default async function WorkflowPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <Builder key={id} id={id} />;
}
