"use client";

import { Plus } from "lucide-react";
import { useCallback, useId, useState, type FormEvent, type ReactNode } from "react";
import { Dialog } from "@/components/dialog";
import { LoadState } from "@/components/load-state";
import { Pager, usePages } from "@/components/pager";
import { Field, Problem, RULES } from "@/components/password-form";
import { BUTTON, INPUT, PRIMARY } from "@/components/styles";
import { Cell, Table } from "@/components/table";
import { ROLES, type Role } from "@/lib/api";
import { explain } from "@/lib/explain";
import { formatDate } from "@/lib/format";
import { usePolling } from "@/lib/polling";
import { changeUser, createUser, getUsers, type User } from "@/lib/users";
import { asApiError } from "@/lib/workflows";

const everyHalfMinute = () => 30_000;

export function UserList() {
  const pages = usePages();
  return <UserPage key={pages.cursor} pages={pages} />;
}

type ChangeKind = "role" | "disable" | "enable" | "password";
type Action = { kind: "new" } | { kind: ChangeKind; user: User };

function UserPage({ pages }: { pages: ReturnType<typeof usePages> }) {
  const { cursor } = pages;
  const polled = usePolling(
    useCallback(() => getUsers(cursor), [cursor]),
    everyHalfMinute,
  );
  const [action, setAction] = useState<Action | null>(null);
  const [message, setMessage] = useState("");
  const done = (text: string) => {
    setAction(null);
    setMessage(text);
    polled.refresh();
  };
  return (
    <>
      <div className="flex flex-wrap items-center gap-3">
        <button type="button" className={PRIMARY} onClick={() => setAction({ kind: "new" })}>
          <Plus aria-hidden className="size-4" />
          New user
        </button>
        <p role="status" className="text-muted text-sm">
          {message}
        </p>
      </div>
      <LoadState polled={polled} what="The users">
        {({ items, next_cursor }) => (
          <>
            <Table label="Users" columns={["Name", "Role", "Status", "Last sign-in", "Actions"]}>
              {items.map((user) => (
                <tr key={user.id}>
                  <Cell name="Name" main>
                    {user.name}
                  </Cell>
                  <Cell name="Role">{user.role}</Cell>
                  <Cell name="Status">
                    {user.disabled_at ? "Disabled" : "Active"}
                    {user.must_change_password && ", has to choose a new password"}
                  </Cell>
                  <Cell name="Last sign-in">
                    {user.signed_in_at ? formatDate(user.signed_in_at) : "Never"}
                  </Cell>
                  <Cell name="Actions">
                    <span className="flex flex-wrap gap-2">
                      {(
                        [
                          ["role", "Change role"],
                          user.disabled_at ? ["enable", "Enable"] : ["disable", "Disable"],
                          ["password", "Set password"],
                        ] satisfies [ChangeKind, string][]
                      ).map(([kind, label]) => (
                        <button
                          key={kind}
                          type="button"
                          className={BUTTON}
                          aria-label={`${label} of ${user.name}`}
                          onClick={() => setAction({ kind, user })}
                        >
                          {label}
                        </button>
                      ))}
                    </span>
                  </Cell>
                </tr>
              ))}
            </Table>
            <Pager pages={pages} next={next_cursor} label="Pages of users" />
          </>
        )}
      </LoadState>
      {action?.kind === "new" && <NewUser close={() => setAction(null)} done={done} />}
      {action && action.kind !== "new" && (
        <Change kind={action.kind} user={action.user} close={() => setAction(null)} done={done} />
      )}
    </>
  );
}

/** A dialog whose button sends one change and shows why it was refused. */
function Send({
  title,
  submit,
  what,
  send,
  close,
  children,
}: {
  title: string;
  submit: string;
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

function RoleChoice({ value, onChange }: { value: Role; onChange: (role: Role) => void }) {
  const id = useId();
  return (
    <div className="grid gap-1">
      <label htmlFor={id} className="font-medium">
        Role
      </label>
      <select
        id={id}
        className={INPUT}
        value={value}
        onChange={(event) => onChange(event.target.value as Role)}
      >
        {ROLES.map((role) => (
          <option key={role}>{role}</option>
        ))}
      </select>
      <p className="text-muted">
        A viewer reads. An operator also runs workflows, an editor also changes them, and an admin
        also manages users.
      </p>
    </div>
  );
}

function NewPassword({ value, onChange }: { value: string; onChange: (text: string) => void }) {
  return (
    <Field
      label="Temporary password"
      type="password"
      autoComplete="new-password"
      required
      hint={`${RULES} It has to be replaced at the next sign-in.`}
      value={value}
      onChange={(event) => onChange(event.target.value)}
    />
  );
}

type Closing = { close: () => void; done: (message: string) => void };

function NewUser({ close, done }: Closing) {
  const [name, setName] = useState("");
  const [role, setRole] = useState<Role>("viewer");
  const [password, setPassword] = useState("");
  return (
    <Send
      title="New user"
      submit="Create the user"
      what="the user was created"
      close={close}
      send={async () => {
        const user = await createUser(name.trim(), role, password);
        done(`${user.name} is created.`);
      }}
    >
      <Field
        label="Name"
        autoComplete="off"
        autoCapitalize="none"
        spellCheck={false}
        required
        hint="Lower case letters, digits and . _ @ + -"
        value={name}
        onChange={(event) => setName(event.target.value)}
      />
      <RoleChoice value={role} onChange={setRole} />
      <NewPassword value={password} onChange={setPassword} />
    </Send>
  );
}

function Change({ kind, user, close, done }: Closing & { kind: ChangeKind; user: User }) {
  const [role, setRole] = useState(user.role);
  const [password, setPassword] = useState("");
  const { title, submit, change, message } = {
    role: {
      title: `Change the role of ${user.name}`,
      submit: "Change the role",
      change: { role },
      message: `${user.name} is now ${role}.`,
    },
    disable: {
      title: `Disable ${user.name}?`,
      submit: "Disable the user",
      change: { disabled: true },
      message: `${user.name} is disabled.`,
    },
    enable: {
      title: `Enable ${user.name}?`,
      submit: "Enable the user",
      change: { disabled: false },
      message: `${user.name} is enabled.`,
    },
    password: {
      title: `Set a new password for ${user.name}`,
      submit: "Set the password",
      change: { password },
      message: `${user.name} has a new password and is signed out.`,
    },
  }[kind];
  return (
    <Send
      title={title}
      submit={submit}
      what="it was changed"
      close={close}
      send={async () => {
        await changeUser(user.id, change);
        done(message);
      }}
    >
      {kind === "role" && <RoleChoice value={role} onChange={setRole} />}
      {kind === "disable" && (
        <p>They are signed out at once and can&apos;t sign in until somebody enables them.</p>
      )}
      {kind === "enable" && <p>They can sign in again with their password.</p>}
      {kind === "password" && <NewPassword value={password} onChange={setPassword} />}
    </Send>
  );
}
