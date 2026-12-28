"use client";

import { useSyncExternalStore } from "react";
import { CHECKING, getSession, onSession, ROLES, type Role } from "@/lib/api";

export const useSession = () => useSyncExternalStore(onSession, getSession, () => CHECKING);

/**
 * Whether to offer what needs this role. Only a signed-in person is limited here: without sign-in
 * everything is allowed, and the API stays the authority in every case.
 */
export function useCan(role: Role): boolean {
  const session = useSession();
  return session.state !== "signed_in" || ROLES.indexOf(session.role) >= ROLES.indexOf(role);
}
