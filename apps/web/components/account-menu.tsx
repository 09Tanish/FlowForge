"use client";

import { CircleUser } from "lucide-react";
import { useState } from "react";
import { Dialog } from "@/components/dialog";
import { PasswordForm } from "@/components/password-form";
import { SignOutButton } from "@/components/session-gate";
import { BUTTON } from "@/components/styles";
import { useSession } from "@/lib/session";

/** Nothing at all without sign-in. */
export function AccountMenu() {
  const session = useSession();
  const [open, setOpen] = useState<"menu" | "password" | "changed" | null>(null);
  if (session.state !== "signed_in") return null;
  const { name, role } = session;
  return (
    <>
      <button
        type="button"
        className={BUTTON}
        aria-label={`Account: ${name}, ${role}`}
        onClick={() => setOpen("menu")}
      >
        <CircleUser aria-hidden className="size-4" />
        <span className="hidden max-w-40 truncate sm:inline">{name}</span>
      </button>
      {open && (
        <Dialog
          title={open === "password" ? "Change password" : "Account"}
          onClose={() => setOpen(null)}
        >
          {open === "password" ? (
            <PasswordForm name={name} done={() => setOpen("changed")} />
          ) : (
            <>
              <p className="[overflow-wrap:anywhere]">
                Signed in as <strong>{name}</strong>, with the role {role}.
              </p>
              {open === "changed" && (
                <p role="status">Your password is changed. Your other sessions have ended.</p>
              )}
              <button type="button" className={BUTTON} onClick={() => setOpen("password")}>
                Change password
              </button>
              <SignOutButton />
            </>
          )}
          <button type="button" className={BUTTON} onClick={() => setOpen(null)}>
            Close
          </button>
        </Dialog>
      )}
    </>
  );
}
