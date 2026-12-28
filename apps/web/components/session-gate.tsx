"use client";

import { Anvil, LoaderCircle } from "lucide-react";
import { Fragment, useEffect, useState, type FormEvent, type ReactNode } from "react";
import { Dialog } from "@/components/dialog";
import { Field, PasswordForm, Problem } from "@/components/password-form";
import { BUTTON, PRIMARY } from "@/components/styles";
import { ThemeToggle } from "@/components/theme-toggle";
import { API_URL, signIn, signOut, startSession, type ApiError } from "@/lib/api";
import { waiting } from "@/lib/explain";
import { useSession } from "@/lib/session";
import { asApiError } from "@/lib/workflows";

/**
 * Decides what a person sees: the sign-in page, a required new password, or the application. The
 * address stays as it is, so after signing in they are where they wanted to be.
 */
export function SessionGate({ children }: { children: ReactNode }) {
  const session = useSession();
  useEffect(() => {
    void startSession();
  }, []);
  useEffect(() => {
    if (session.state !== "unreachable") return;
    const timer = setTimeout(() => void startSession(), 5_000);
    return () => clearTimeout(timer);
  }, [session]);

  if (session.state === "checking") {
    return (
      <p role="status" className="text-muted flex items-center gap-2 p-6 text-sm">
        <LoaderCircle aria-hidden className="size-4 motion-safe:animate-spin" />
        Loading
      </p>
    );
  }
  if (session.state === "signed_out" && session.was === undefined) {
    return (
      <Alone title="Sign in">
        {session.needsFirstUser && <FirstUser />}
        <SignInForm />
      </Alone>
    );
  }
  if (session.state === "signed_in" && session.mustChangePassword) {
    return (
      <Alone title="Choose a new password">
        <p>Somebody else chose your password. Replace it before you go on.</p>
        <PasswordForm name={session.name} />
        <SignOutButton />
      </Alone>
    );
  }
  const person =
    session.state === "signed_in"
      ? session.name
      : session.state === "signed_out"
        ? session.was
        : "";
  return (
    <>
      {/* Kept while a session has ended, so that nothing unsaved is lost. A new person starts over. */}
      <Fragment key={person}>{children}</Fragment>
      {session.state === "signed_out" && (
        <Dialog title="Sign in again" onClose={() => {}} locked>
          <p>Your session has ended. What is on this page is still here.</p>
          <SignInForm />
        </Dialog>
      )}
    </>
  );
}

function Alone({ title, children }: { title: string; children: ReactNode }) {
  return (
    <main className="mx-auto grid w-full max-w-sm gap-4 px-4 py-10 text-sm">
      <div className="flex items-center gap-2.5">
        <Anvil aria-hidden className="text-accent size-6 shrink-0" />
        <span className="mr-auto text-lg font-bold">FlowForge</span>
        <ThemeToggle />
      </div>
      <h1>{title}</h1>
      {children}
    </main>
  );
}

function FirstUser() {
  return (
    <div className="bg-accent-soft grid gap-2 rounded-lg p-3">
      <p className="font-semibold">There is no user yet</p>
      <p>Create the first administrator where the API runs, then sign in here.</p>
      <code className="bg-surface block rounded-md p-2 font-mono text-xs [overflow-wrap:anywhere]">
        docker compose exec api python -m flowforge_api create-admin NAME
      </code>
    </div>
  );
}

function refused(error: ApiError): string {
  if (error.code === "wrong_credentials") return "Name or password is wrong.";
  if (error.code === "too_many_requests") return `Too many attempts. ${waiting(error)}`;
  if (error.code === "origin_not_allowed") {
    return "The API doesn't accept a sign-in from this address. Check CORS_ORIGINS.";
  }
  if (error.kind === "unreachable") return `The API at ${API_URL} isn't answering.`;
  return "Signing in failed: the API gave an answer this page can't use.";
}

function SignInForm() {
  const [name, setName] = useState("");
  const [password, setPassword] = useState("");
  const [state, setState] = useState<"idle" | "sending" | ApiError>("idle");
  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setState("sending");
    try {
      await signIn(name, password);
    } catch (error) {
      setState(asApiError(error));
    }
  };
  return (
    <form onSubmit={(event) => void submit(event)} className="grid gap-3">
      <Field
        label="Name"
        name="username"
        autoComplete="username"
        autoCapitalize="none"
        spellCheck={false}
        required
        value={name}
        onChange={(event) => setName(event.target.value)}
      />
      <Field
        label="Password"
        name="password"
        type="password"
        autoComplete="current-password"
        required
        value={password}
        onChange={(event) => setPassword(event.target.value)}
      />
      {typeof state === "object" && <Problem>{refused(state)}</Problem>}
      <button type="submit" disabled={state === "sending"} className={PRIMARY}>
        {state === "sending" ? "Signing in" : "Sign in"}
      </button>
    </form>
  );
}

export function SignOutButton() {
  const [failed, setFailed] = useState(false);
  return (
    <>
      <button
        type="button"
        className={BUTTON}
        onClick={() =>
          // Loading anew also drops everything that was read for this person.
          void signOut().then(
            // eslint-disable-next-line @next/next/no-location-assign-relative-destination
            () => window.location.assign("/"),
            () => setFailed(true),
          )
        }
      >
        Sign out
      </button>
      {failed && <Problem>The API didn&apos;t confirm it. You are still signed in.</Problem>}
    </>
  );
}
