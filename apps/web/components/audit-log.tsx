"use client";

import { ScrollText } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useCallback, useId, type ReactNode } from "react";
import { EmptyState } from "@/components/empty-state";
import { LoadState } from "@/components/load-state";
import { Pager, usePages } from "@/components/pager";
import { BUTTON, INPUT } from "@/components/styles";
import { Cell, Table } from "@/components/table";
import { formatDate } from "@/lib/format";
import { usePolling } from "@/lib/polling";
import { getAllUsers, getAudit, type AuditEntry } from "@/lib/users";

const everyHalfMinute = () => 30_000;
const never = () => null;

/** What the API calls a request, and where what it changed can be seen. */
const ACTIONS: Record<string, [words: string, at?: string]> = {
  create_admin: ["Created an administrator"],
  sign_in: ["Signed in"],
  change_password: ["Changed the own password"],
  create_user: ["Created a user"],
  change_user: ["Changed a user"],
  create_workflow: ["Created a workflow", "/workflows"],
  update_draft: ["Saved a draft", "/workflows"],
  publish: ["Published a workflow", "/workflows"],
  archive: ["Archived a workflow", "/workflows"],
  submit_run: ["Started an execution", "/executions"],
  cancel_run: ["Cancelled an execution", "/executions"],
  empty_run: ["Removed the data of an execution", "/executions"],
  recover_run: ["Continued an execution", "/executions"],
  save_review: ["Reviewed a failure", "/failures"],
  create_schedule: ["Created a schedule", "/schedules"],
  update_schedule: ["Changed a schedule", "/schedules"],
  pause: ["Paused a schedule", "/schedules"],
  resume: ["Resumed a schedule", "/schedules"],
  delete_schedule: ["Deleted a schedule"],
  create_credential: ["Stored a credential"],
  replace_secret: ["Replaced the secret of a credential"],
  disable_credential: ["Disabled a credential"],
  create_webhook: ["Created a webhook", "/webhooks"],
  update_webhook: ["Changed a webhook", "/webhooks"],
  rotate_secret: ["Made a new webhook secret", "/webhooks"],
};

/** The filters are in the address, so a filtered log can be linked to and reloaded. */
export function AuditLog() {
  const router = useRouter();
  const params = useSearchParams();
  const user = params.get("user_id") ?? "";
  const target = params.get("target_id") ?? "";
  const users = usePolling(getAllUsers, never);
  const userId = useId();
  const targetId = useId();
  const show = (next: { user_id?: string; target_id?: string }) => {
    const query = new URLSearchParams(
      Object.entries({ user_id: user, target_id: target, ...next }).filter(([, value]) => value),
    );
    router.replace(`/audit?${query}`);
  };
  const names = new Map(users.data?.map((found) => [found.id, found.name]));
  return (
    <>
      <form
        key={target}
        className="flex flex-wrap items-end gap-3 text-sm"
        onSubmit={(event) => {
          event.preventDefault();
          const value = new FormData(event.currentTarget).get("target");
          show({ target_id: String(value).trim() });
        }}
      >
        <div className="grid gap-1">
          <label htmlFor={userId} className="font-medium">
            Changed by
          </label>
          <select
            id={userId}
            className={INPUT}
            value={user}
            onChange={(event) => show({ user_id: event.target.value })}
          >
            <option value="">Anybody</option>
            {users.data?.map((found) => (
              <option key={found.id} value={found.id}>
                {found.name}
              </option>
            ))}
          </select>
        </div>
        <div className="grid min-w-0 flex-1 gap-1 sm:max-w-sm">
          <label htmlFor={targetId} className="font-medium">
            ID of what was changed
          </label>
          <input id={targetId} name="target" defaultValue={target} className={INPUT} />
        </div>
        <button type="submit" className={BUTTON}>
          Filter
        </button>
        {(user || target) && (
          <button type="button" className={BUTTON} onClick={() => router.replace("/audit")}>
            Show everything
          </button>
        )}
      </form>
      <Entries
        key={`${user} ${target}`}
        user={user}
        target={target}
        names={names}
        only={(id) => show({ target_id: id })}
      />
    </>
  );
}

type EntriesProps = {
  user: string;
  target: string;
  names: Map<string, string>;
  only: (target: string) => void;
};

function Entries(props: EntriesProps) {
  const pages = usePages();
  return <EntryPage key={pages.cursor} pages={pages} {...props} />;
}

function EntryPage({
  pages,
  user,
  target,
  names,
  only,
}: EntriesProps & { pages: ReturnType<typeof usePages> }) {
  const { cursor } = pages;
  const polled = usePolling(
    useCallback(() => getAudit(cursor, user, target), [cursor, user, target]),
    everyHalfMinute,
  );
  return (
    <LoadState polled={polled} what="The audit log">
      {({ items, next_cursor }) =>
        items.length === 0 && pages.number === 1 ? (
          <EmptyState icon={ScrollText} title="Nothing found">
            Nothing matches these filters.
          </EmptyState>
        ) : (
          <>
            <Table label="Audit log" columns={["Time", "Who", "What", "On", "Details"]}>
              {items.map((entry) => (
                <tr key={entry.id}>
                  <Cell name="Time">{formatDate(entry.at)}</Cell>
                  <Cell name="Who" main>
                    {entry.user_name ??
                      (entry.action === "create_admin" ? "Command line" : "Unknown")}
                  </Cell>
                  <Cell name="What">{ACTIONS[entry.action]?.[0] ?? entry.action}</Cell>
                  <Cell name="On">
                    <Target entry={entry} names={names} only={only} />
                  </Cell>
                  <Cell name="Details">{describe(entry.about)}</Cell>
                </tr>
              ))}
            </Table>
            <Pager pages={pages} next={next_cursor} label="Pages of the audit log" />
          </>
        )
      }
    </LoadState>
  );
}

const describe = (about: AuditEntry["about"]) =>
  Object.entries(about ?? {})
    .map(([name, value]) => `${name}: ${Array.isArray(value) ? value.join(", ") : String(value)}`)
    .join("; ") || "–";

function Target({
  entry: { action, target_id: id },
  names,
  only,
}: {
  entry: AuditEntry;
  names: Map<string, string>;
  only: (target: string) => void;
}): ReactNode {
  if (!id) return "–";
  const at = ACTIONS[action]?.[1];
  const name = names.get(id);
  const short = name ?? id.slice(0, 8);
  return (
    <span className="flex flex-wrap items-center gap-x-3">
      {at ? (
        <Link href={`${at}/${id}`} className="text-accent font-mono text-xs underline">
          {short}
        </Link>
      ) : (
        <span className={name ? "" : "font-mono text-xs"}>{short}</span>
      )}
      <button type="button" className="text-muted underline" onClick={() => only(id)}>
        Only this<span className="sr-only">: {short}</span>
      </button>
    </span>
  );
}
