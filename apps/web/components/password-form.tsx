"use client";

import { useId, useState, type FormEvent, type InputHTMLAttributes, type ReactNode } from "react";
import { INPUT, PRIMARY } from "@/components/styles";
import { ApiError, changePassword } from "@/lib/api";
import { asApiError } from "@/lib/workflows";
import { explain } from "@/lib/explain";

export function Field({
  label,
  hint,
  ...input
}: InputHTMLAttributes<HTMLInputElement> & { label: string; hint?: string }) {
  const id = useId();
  return (
    <div className="grid gap-1">
      <label htmlFor={id} className="font-medium">
        {label}
      </label>
      <input id={id} className={INPUT} aria-describedby={hint ? `${id}h` : undefined} {...input} />
      {hint && (
        <p id={`${id}h`} className="text-muted">
          {hint}
        </p>
      )}
    </div>
  );
}

export const Problem = ({ children }: { children: ReactNode }) => (
  <p role="alert" className="border-bad border-l-2 pl-3">
    {children}
  </p>
);

export const RULES = "12 to 128 characters, without the name, and not a usual word with digits.";

export function PasswordForm({ name, done }: { name: string; done?: () => void }) {
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [again, setAgain] = useState("");
  const [state, setState] = useState<"idle" | "sending" | string>("idle");
  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (next !== again) return setState("The two new passwords aren't the same.");
    setState("sending");
    try {
      await changePassword(current, next);
      done?.();
    } catch (error) {
      const failed: ApiError = asApiError(error);
      setState(
        failed.code === "wrong_credentials"
          ? "The current password is wrong."
          : explain(failed, "your password was changed"),
      );
    }
  };
  return (
    <form onSubmit={(event) => void submit(event)} className="grid gap-3 text-sm">
      {/* For password managers: whose password this is. */}
      <input type="text" autoComplete="username" value={name} readOnly hidden />
      <Field
        label="Current password"
        type="password"
        autoComplete="current-password"
        required
        value={current}
        onChange={(event) => setCurrent(event.target.value)}
      />
      <Field
        label="New password"
        type="password"
        autoComplete="new-password"
        required
        hint={RULES}
        value={next}
        onChange={(event) => setNext(event.target.value)}
      />
      <Field
        label="New password again"
        type="password"
        autoComplete="new-password"
        required
        value={again}
        onChange={(event) => setAgain(event.target.value)}
      />
      {state !== "idle" && state !== "sending" && <Problem>{state}</Problem>}
      <button type="submit" disabled={state === "sending"} className={PRIMARY}>
        {state === "sending" ? "Changing" : "Change password"}
      </button>
    </form>
  );
}
