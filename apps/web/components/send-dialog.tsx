"use client";

import { useState, type FormEvent, type ReactNode } from "react";
import { Dialog } from "@/components/dialog";
import { Problem } from "@/components/password-form";
import { BUTTON, PRIMARY } from "@/components/styles";
import { explain } from "@/lib/explain";
import { asApiError } from "@/lib/workflows";

/** A dialog whose button sends one change and shows why it was refused. */
export function SendDialog({
  title,
  submit,
  what,
  send,
  close,
  children,
}: {
  title: string;
  submit: string;
  /** Such as "it was saved", for an answer that never came. */
  what: string;
  send: () => Promise<void>;
  close: () => void;
  children: ReactNode;
}) {
  const [state, setState] = useState<"idle" | "sending" | string>("idle");
  const sending = state === "sending";
  const start = async (event: FormEvent) => {
    event.preventDefault();
    setState("sending");
    try {
      await send();
    } catch (error) {
      setState(explain(asApiError(error), what));
    }
  };
  return (
    <Dialog title={title} onClose={close} locked={sending}>
      <form onSubmit={(event) => void start(event)} className="grid gap-3">
        {children}
        {state !== "idle" && !sending && <Problem>{state}</Problem>}
        <div className="flex flex-wrap gap-3">
          <button type="submit" disabled={sending} className={PRIMARY}>
            {sending ? "Sending" : submit}
          </button>
          <button type="button" disabled={sending} onClick={close} className={BUTTON}>
            Cancel
          </button>
        </div>
      </form>
    </Dialog>
  );
}
