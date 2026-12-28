"use client";

import type { ReactNode } from "react";
import { useSession } from "@/lib/session";

export function AdminOnly({ children }: { children: ReactNode }) {
  const session = useSession();
  if (session.state === "off") {
    return <p>Sign-in is switched off in this installation, so there are no users to manage.</p>;
  }
  if (session.state === "signed_in" && session.role !== "admin") {
    return <p>This page is for administrators. Your role is {session.role}.</p>;
  }
  return children;
}
