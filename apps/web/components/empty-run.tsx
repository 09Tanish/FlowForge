"use client";

import { Eraser } from "lucide-react";
import { useState } from "react";
import { Dialog } from "@/components/dialog";
import { BUTTON, PRIMARY } from "@/components/styles";
import type { ApiError } from "@/lib/api";
import { explain } from "@/lib/explain";
import { useCan } from "@/lib/session";
import { asApiError, emptyRun } from "@/lib/workflows";

/** For sensitive data that got into an execution by mistake. Only for administrators. */
export function EmptyRun({ id, reload }: { id: string; reload: () => void }) {
  const allowed = useCan("admin");
  const [confirming, setConfirming] = useState(false);
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  if (!allowed) return null;
  const empty = async () => {
    setSending(true);
    setError(null);
    try {
      await emptyRun(id);
      setConfirming(false);
    } catch (failed) {
      setError(asApiError(failed));
    }
    setSending(false);
    reload();
  };
  return (
    <>
      <button
        type="button"
        className={BUTTON}
        onClick={() => {
          setError(null);
          setConfirming(true);
        }}
      >
        <Eraser aria-hidden className="size-4" />
        Remove the data
      </button>
      {confirming && (
        <Dialog
          title="Remove the data of this execution?"
          onClose={() => setConfirming(false)}
          locked={sending}
        >
          <p>
            Its input and all outputs of its steps are erased.{" "}
            <strong>This can&apos;t be undone</strong>, and the execution can&apos;t be continued
            afterwards. States, times and reviews stay.
          </p>
          <p>
            If executions continue each other, this erases the data of all of them. Schedules,
            workflows and backups may still contain it.
          </p>
          {error && (
            <p role="alert" className="border-bad border-l-2 pl-3">
              {explain(error, "the data was removed")}
            </p>
          )}
          <div className="flex gap-3">
            <button
              type="button"
              className={PRIMARY}
              disabled={sending}
              onClick={() => void empty()}
            >
              Yes, remove it
            </button>
            <button type="button" className={BUTTON} onClick={() => setConfirming(false)}>
              Close
            </button>
          </div>
        </Dialog>
      )}
    </>
  );
}
