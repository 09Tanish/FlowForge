"use client";

import { FORBIDDEN } from "@/lib/explain";
import { useCan } from "@/lib/session";
import { useRouter } from "next/navigation";
import { useCallback, useId, useRef, useState, type FormEvent, type ReactNode } from "react";
import { Dialog } from "@/components/dialog";
import { LoadState } from "@/components/load-state";
import { BUTTON, INPUT, PRIMARY } from "@/components/styles";
import { ApiError } from "@/lib/api";
import { stable } from "@/lib/definition";
import { usePolling } from "@/lib/polling";
import { asApiError, createRun, getVersions, isUncertain } from "@/lib/workflows";

const never = () => null;

/** A random key. crypto.randomUUID only exists on localhost and over HTTPS. */
const newKey = () =>
  [...crypto.getRandomValues(new Uint8Array(16))]
    .map((byte) => byte.toString(16).padStart(2, "0"))
    .join("");

type Props = {
  workflowId: string;
  /** What the button says, such as "Run" or "Run again". */
  label: string;
  version: number;
  input?: Record<string, unknown>;
  icon?: ReactNode;
  disabled?: boolean;
  note?: string;
};

export function RunButton(props: Props) {
  const [open, setOpen] = useState(false);
  // Kept while the dialog is closed: repeating the same run must not create a second one.
  const key = useRef<{ of: string; key: string } | null>(null);
  // The page around it says why there is no button.
  const may = useCan("operator");
  if (!may) return null;
  return (
    <>
      <button
        type="button"
        disabled={props.disabled}
        onClick={() => setOpen(true)}
        className={BUTTON}
      >
        {props.icon}
        {props.label}
      </button>
      {open && <RunDialog {...props} keysRef={key} close={() => setOpen(false)} />}
    </>
  );
}

function RunDialog({
  workflowId,
  version: initial,
  input,
  note,
  keysRef,
  close,
}: Props & { keysRef: React.RefObject<{ of: string; key: string } | null>; close: () => void }) {
  const router = useRouter();
  const [version, setVersion] = useState(initial);
  const [text, setText] = useState(JSON.stringify(input ?? {}, null, 2));
  const [state, setState] = useState<"idle" | "sending" | ApiError>("idle");
  const [problem, setProblem] = useState<string | null>(null);
  const versions = usePolling(
    useCallback(() => getVersions(workflowId, null), [workflowId]),
    never,
  );
  const versionId = useId();
  const inputId = useId();
  const sending = state === "sending";

  const start = async (event: FormEvent) => {
    event.preventDefault();
    let parsed: unknown;
    try {
      parsed = JSON.parse(text.trim() || "{}");
    } catch {
      return setProblem("This isn't valid JSON.");
    }
    if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) {
      return setProblem('The input has to be an object, such as {"total": 80}.');
    }
    setProblem(null);
    const body = { version, input: parsed as Record<string, unknown> };
    const of = stable(body);
    if (keysRef.current?.of !== of) keysRef.current = { of, key: newKey() };
    setState("sending");
    try {
      const run = await createRun(workflowId, body, keysRef.current.key);
      keysRef.current = null;
      router.push(`/executions/${run.id}`); // Still sending until the new page is there.
    } catch (error) {
      setState(asApiError(error));
    }
  };

  return (
    <Dialog title="Run the workflow" onClose={close} locked={sending}>
      {note && <p className="border-wait border-l-2 pl-3">{note}</p>}
      <form onSubmit={(event) => void start(event)} className="grid gap-3">
        <div className="grid gap-1">
          <label htmlFor={versionId} className="font-medium">
            Version
          </label>
          <LoadState polled={versions} what="The versions">
            {({ items }) => (
              <select
                id={versionId}
                value={version}
                onChange={(event) => setVersion(Number(event.target.value))}
                className={INPUT}
              >
                {!items.some((item) => item.version === initial) && (
                  <option value={initial}>Version {initial}</option>
                )}
                {items.map((item) => (
                  <option key={item.version} value={item.version}>
                    Version {item.version}
                  </option>
                ))}
              </select>
            )}
          </LoadState>
        </div>
        <div className="grid gap-1">
          <label htmlFor={inputId} className="font-medium">
            Input (JSON object)
          </label>
          <textarea
            id={inputId}
            value={text}
            onChange={(event) => setText(event.target.value)}
            spellCheck={false}
            aria-invalid={Boolean(problem)}
            className={`${INPUT} min-h-32 font-mono text-xs`}
          />
          <p className="text-muted text-xs">Don&apos;t put passwords or keys in it.</p>
          {problem && <p className="text-bad text-xs font-medium">{problem}</p>}
        </div>
        {state instanceof ApiError && (
          <p role="alert" className="border-bad border-l-2 pl-3">
            {isUncertain(state)
              ? "No answer arrived, so it isn't certain whether the run exists. Trying again is safe: it never creates a second one."
              : state.code === "forbidden"
                ? FORBIDDEN
                : `Nothing was started. The API refused it: ${state.code ?? `HTTP ${state.status}`}.`}
          </p>
        )}
        <div className="flex flex-wrap gap-3">
          <button type="submit" disabled={sending} className={PRIMARY}>
            {sending ? "Starting" : "Start the run"}
          </button>
          <button type="button" disabled={sending} onClick={close} className={BUTTON}>
            Close
          </button>
        </div>
      </form>
    </Dialog>
  );
}
