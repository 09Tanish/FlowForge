"use client";

import { KeyRound, Plus } from "lucide-react";
import { useCallback, useId, useState } from "react";
import { EmptyState } from "@/components/empty-state";
import { LoadState } from "@/components/load-state";
import { Pager, usePages } from "@/components/pager";
import { Field } from "@/components/password-form";
import { SendDialog } from "@/components/send-dialog";
import { BUTTON, INPUT, PRIMARY } from "@/components/styles";
import { Cell, Table } from "@/components/table";
import {
  createCredential,
  disableCredential,
  getCredentials,
  KINDS,
  replaceSecret,
  type Credential,
  type Kind,
} from "@/lib/connectors";
import { formatDate } from "@/lib/format";
import { usePolling } from "@/lib/polling";
import { useCan } from "@/lib/session";

const everyHalfMinute = () => 30_000;

const WORDS: Record<Kind, string> = {
  bearer: "Bearer token",
  basic: "User name and password",
  api_key: "API key in a header",
};

export function CredentialList() {
  const pages = usePages();
  return <CredentialPage key={pages.cursor} pages={pages} />;
}

type Action = { kind: "new" } | { kind: "replace" | "disable"; credential: Credential };

function CredentialPage({ pages }: { pages: ReturnType<typeof usePages> }) {
  const { cursor } = pages;
  const manages = useCan("admin");
  const polled = usePolling(
    useCallback(() => getCredentials(cursor), [cursor]),
    everyHalfMinute,
  );
  const [action, setAction] = useState<Action | null>(null);
  const [message, setMessage] = useState("");
  const close = () => setAction(null);
  const done = (text: string) => {
    close();
    setMessage(text);
    polled.refresh();
  };
  return (
    <>
      <div className="flex flex-wrap items-center gap-3">
        {manages ? (
          <button type="button" className={PRIMARY} onClick={() => setAction({ kind: "new" })}>
            <Plus aria-hidden className="size-4" />
            New credential
          </button>
        ) : (
          <p className="text-muted text-sm">Managing credentials needs the role admin.</p>
        )}
        <p role="status" className="text-muted text-sm">
          {message}
        </p>
      </div>
      <LoadState polled={polled} what="The credentials">
        {({ items, next_cursor }) =>
          items.length === 0 && pages.number === 1 ? (
            <EmptyState icon={KeyRound} title="No credentials yet">
              A credential is a token, key or password that an HTTP node sends to a service.
            </EmptyState>
          ) : (
            <>
              <Table
                label="Credentials"
                columns={["Name", "Kind", "Sent only to", "Changed", "State"].concat(
                  manages ? ["Actions"] : [],
                )}
              >
                {items.map((credential) => (
                  <tr key={credential.id}>
                    <Cell name="Name" main>
                      {credential.name}
                    </Cell>
                    <Cell name="Kind">
                      {WORDS[credential.kind]}
                      {credential.header && ` (${credential.header})`}
                    </Cell>
                    <Cell name="Sent only to">{credential.allowed_hosts.join(", ")}</Cell>
                    <Cell name="Changed">{formatDate(credential.updated_at)}</Cell>
                    <Cell name="State">{credential.disabled_at ? "Disabled" : "Active"}</Cell>
                    {manages && (
                      <Cell name="Actions">
                        {credential.disabled_at ? (
                          "–"
                        ) : (
                          <span className="flex flex-wrap gap-2">
                            <button
                              type="button"
                              className={BUTTON}
                              aria-label={`Replace the secret of ${credential.name}`}
                              onClick={() => setAction({ kind: "replace", credential })}
                            >
                              Replace secret
                            </button>
                            <button
                              type="button"
                              className={BUTTON}
                              aria-label={`Disable ${credential.name}`}
                              onClick={() => setAction({ kind: "disable", credential })}
                            >
                              Disable
                            </button>
                          </span>
                        )}
                      </Cell>
                    )}
                  </tr>
                ))}
              </Table>
              <Pager pages={pages} next={next_cursor} label="Pages of credentials" />
            </>
          )
        }
      </LoadState>
      {/* The secret lives in the state of the dialog, and goes with it. */}
      {action?.kind === "new" && <NewCredential close={close} done={done} />}
      {action?.kind === "replace" && (
        <Replace credential={action.credential} close={close} done={done} />
      )}
      {action?.kind === "disable" && (
        <SendDialog
          title={`Disable ${action.credential.name}?`}
          submit="Disable for good"
          what="it was disabled"
          close={close}
          send={async () => {
            await disableCredential(action.credential.id);
            done(`${action.credential.name} is disabled.`);
          }}
        >
          <p>
            Its secret is erased, and it can&apos;t be enabled again. Workflows that use it can no
            longer be published, and their steps that need it fail from now on.
          </p>
        </SendDialog>
      )}
    </>
  );
}

type Closing = { close: () => void; done: (message: string) => void };

const hostsOf = (text: string) =>
  text
    .toLowerCase()
    .split(/[\s,]+/)
    .filter(Boolean);

function Hosts(props: { value: string; onChange: (text: string) => void; required: boolean }) {
  return (
    <Field
      label={props.required ? "Allowed hosts" : "New allowed hosts (optional)"}
      autoComplete="off"
      spellCheck={false}
      required={props.required}
      hint="Host names without https:// or port, separated by commas. The secret goes nowhere else."
      value={props.value}
      onChange={(event) => props.onChange(event.target.value)}
    />
  );
}

function SecretFields({
  kind,
  username,
  setUsername,
  secret,
  setSecret,
}: {
  kind: Kind;
  username: string;
  setUsername: (text: string) => void;
  secret: string;
  setSecret: (text: string) => void;
}) {
  return (
    <>
      {kind === "basic" && (
        <Field
          label="User name"
          autoComplete="off"
          spellCheck={false}
          required
          value={username}
          onChange={(event) => setUsername(event.target.value)}
        />
      )}
      <Field
        label={kind === "basic" ? "Password" : kind === "bearer" ? "Token" : "Key"}
        type="password"
        autoComplete="off"
        required
        hint="It is stored encrypted and never shown again."
        value={secret}
        onChange={(event) => setSecret(event.target.value)}
      />
    </>
  );
}

function NewCredential({ close, done }: Closing) {
  const [name, setName] = useState("");
  const [kind, setKind] = useState<Kind>("bearer");
  const [header, setHeader] = useState("");
  const [username, setUsername] = useState("");
  const [secret, setSecret] = useState("");
  const [hosts, setHosts] = useState("");
  const id = useId();
  return (
    <SendDialog
      title="New credential"
      submit="Store the credential"
      what="it was stored"
      close={close}
      send={async () => {
        await createCredential({
          name: name.trim(),
          kind,
          secret,
          ...(kind === "basic" ? { username } : {}),
          ...(kind === "api_key" ? { header: header.trim() } : {}),
          allowed_hosts: hostsOf(hosts),
        });
        done(`${name.trim()} is stored.`);
      }}
    >
      <Field
        label="Name"
        autoComplete="off"
        required
        maxLength={200}
        value={name}
        onChange={(event) => setName(event.target.value)}
      />
      <div className="grid gap-1">
        <label htmlFor={id} className="font-medium">
          Kind
        </label>
        <select
          id={id}
          className={INPUT}
          value={kind}
          onChange={(event) => setKind(event.target.value as Kind)}
        >
          {KINDS.map((value) => (
            <option key={value} value={value}>
              {WORDS[value]}
            </option>
          ))}
        </select>
      </div>
      {kind === "api_key" && (
        <Field
          label="Header that carries the key"
          autoComplete="off"
          spellCheck={false}
          required
          value={header}
          onChange={(event) => setHeader(event.target.value)}
        />
      )}
      <SecretFields
        kind={kind}
        username={username}
        setUsername={setUsername}
        secret={secret}
        setSecret={setSecret}
      />
      <Hosts value={hosts} onChange={setHosts} required />
    </SendDialog>
  );
}

function Replace({ credential, close, done }: Closing & { credential: Credential }) {
  const [username, setUsername] = useState("");
  const [secret, setSecret] = useState("");
  const [hosts, setHosts] = useState("");
  return (
    <SendDialog
      title={`Replace the secret of ${credential.name}`}
      submit="Replace the secret"
      what="it was replaced"
      close={close}
      send={async () => {
        await replaceSecret(credential.id, {
          secret,
          ...(credential.kind === "basic" ? { username } : {}),
          ...(hostsOf(hosts).length ? { allowed_hosts: hostsOf(hosts) } : {}),
        });
        done(`The secret of ${credential.name} is replaced.`);
      }}
    >
      <p>Workflows use the new one from their next step on.</p>
      <SecretFields
        kind={credential.kind}
        username={username}
        setUsername={setUsername}
        secret={secret}
        setSecret={setSecret}
      />
      <Hosts value={hosts} onChange={setHosts} required={false} />
    </SendDialog>
  );
}
