"use client";

import type { ReactNode } from "react";
import type { Role } from "@/lib/api";
import { useCan } from "@/lib/session";

/** Shows what needs a role, or says that it does. */
export function NeedsRole({
  role,
  what,
  children,
}: {
  role: Role;
  /** Such as "Running a workflow". */
  what: string;
  children: ReactNode;
}) {
  return useCan(role) ? (
    children
  ) : (
    <p className="text-muted text-sm">
      {what} needs the role {role}.
    </p>
  );
}
