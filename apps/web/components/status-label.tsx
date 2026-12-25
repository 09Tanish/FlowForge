import { CircleCheck, CircleHelp, CircleX, LoaderCircle } from "lucide-react";
import type { State } from "@/lib/system-status";

const LOOK = {
  checking: {
    Icon: LoaderCircle,
    color: "text-wait",
    spin: "motion-safe:animate-spin",
  },
  ok: { Icon: CircleCheck, color: "text-ok", spin: "" },
  unavailable: { Icon: CircleX, color: "text-bad", spin: "" },
  unknown: { Icon: CircleHelp, color: "text-muted", spin: "" },
};

/** An icon plus words, so that state never depends on colour alone. */
export function StatusLabel({ state, children }: { state: State; children: string }) {
  const { Icon, color, spin } = LOOK[state];
  return (
    <span className={`inline-flex items-center gap-1.5 text-sm font-medium ${color}`}>
      <Icon aria-hidden className={`size-4 shrink-0 ${spin}`} />
      {children}
    </span>
  );
}
