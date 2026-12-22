import type { LucideIcon } from "lucide-react";

type Props = { icon: LucideIcon; title: string; children: string };

export function EmptyState({ icon: Icon, title, children }: Props) {
  return (
    <div className="border-line rounded-lg border border-dashed px-6 py-14">
      <Icon aria-hidden className="text-accent size-7" strokeWidth={1.5} />
      <h2 className="mt-4">{title}</h2>
      <p className="text-muted mt-1 max-w-prose">{children}</p>
    </div>
  );
}
