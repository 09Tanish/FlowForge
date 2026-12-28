"use client";

import { Plus, Webhook as WebhookIcon } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useCallback, useState } from "react";
import { Choice } from "@/components/choice";
import { EmptyState } from "@/components/empty-state";
import { LoadState } from "@/components/load-state";
import { NeedsRole } from "@/components/needs-role";
import { Pager, usePages } from "@/components/pager";
import { Field } from "@/components/password-form";
import { SendDialog } from "@/components/send-dialog";
import { INPUT, PRIMARY } from "@/components/styles";
import { Cell, Table } from "@/components/table";
import { WebhookSecret } from "@/components/webhook-secret";
import { getAllWorkflows, type WorkflowItem } from "@/lib/api";
import { createWebhook, getWebhooks, hookAddress, type Webhook } from "@/lib/connectors";
import { formatDate } from "@/lib/format";
import { usePolling } from "@/lib/polling";

const never = () => null;
const everyHalfMinute = () => 30_000;

export function WebhookList() {
  const router = useRouter();
  const workflowId = useSearchParams().get("workflow_id") ?? "";
  const workflows = usePolling(getAllWorkflows, never);
  const [creating, setCreating] = useState(false);
  const [made, setMade] = useState<(Webhook & { secret: string }) | null>(null);
  return (
    <>
      <div className="flex flex-wrap items-end justify-between gap-4">
        <search aria-label="Filters">
          <Choice
            label="Workflow"
            value={workflowId}
            options={(workflows.data ?? []).map((workflow) => [workflow.id, workflow.name])}
            onChange={(value) =>
              router.replace(value ? `/webhooks?workflow_id=${value}` : "/webhooks")
            }
          />
        </search>
        <NeedsRole role="editor" what="Creating a webhook">
          <button
            type="button"
            disabled={!workflows.data}
            onClick={() => setCreating(true)}
            className={PRIMARY}
          >
            <Plus aria-hidden className="size-4" />
            New webhook
          </button>
        </NeedsRole>
      </div>
      <Pages
        key={`${workflowId} ${made?.id}`}
        filter={workflowId && `workflow_id=${encodeURIComponent(workflowId)}`}
        workflows={workflows.data ?? []}
      />
      {creating && (
        <NewWebhook
          workflows={(workflows.data ?? []).filter((workflow) => !workflow.archived_at)}
          chosen={workflowId}
          close={() => setCreating(false)}
          done={(webhook) => {
            setCreating(false);
            setMade(webhook);
          }}
        />
      )}
      {made?.secret && (
        <WebhookSecret
          address={hookAddress(made)}
          secret={made.secret}
          close={() => setMade({ ...made, secret: "" })}
        />
      )}
    </>
  );
}

function NewWebhook({
  workflows,
  chosen,
  close,
  done,
}: {
  workflows: WorkflowItem[];
  chosen: string;
  close: () => void;
  done: (webhook: Webhook & { secret: string }) => void;
}) {
  const [workflow, setWorkflow] = useState(chosen);
  const [name, setName] = useState("");
  return (
    <SendDialog
      title="New webhook"
      submit="Create the webhook"
      what="it was created"
      close={close}
      send={async () => done(await createWebhook(workflow, name.trim()))}
    >
      <label className="grid gap-1 font-medium">
        Workflow to start
        <select
          className={INPUT}
          required
          value={workflow}
          onChange={(event) => setWorkflow(event.target.value)}
        >
          <option value="">Choose</option>
          {workflows.map((one) => (
            <option key={one.id} value={one.id}>
              {one.name}
              {one.latest_version === null ? " (not published yet)" : ""}
            </option>
          ))}
        </select>
      </label>
      <Field
        label="Name"
        autoComplete="off"
        required
        maxLength={200}
        hint="Such as the system that will call it."
        value={name}
        onChange={(event) => setName(event.target.value)}
      />
    </SendDialog>
  );
}

type Shared = { filter: string; workflows: WorkflowItem[] };

function Pages(props: Shared) {
  const pages = usePages();
  return <WebhookPage key={pages.cursor} {...props} pages={pages} />;
}

function WebhookPage({
  filter,
  workflows,
  pages,
}: Shared & { pages: ReturnType<typeof usePages> }) {
  const { cursor } = pages;
  const polled = usePolling(
    useCallback(() => getWebhooks(cursor, filter), [cursor, filter]),
    everyHalfMinute,
  );
  return (
    <LoadState polled={polled} what="The webhooks">
      {({ items, next_cursor }) =>
        items.length === 0 && pages.number === 1 ? (
          <EmptyState icon={WebhookIcon} title="No webhooks yet">
            A webhook lets another system start a workflow with a signed request.
          </EmptyState>
        ) : (
          <>
            <Table label="Webhooks" columns={["Name", "Workflow", "State", "Last received"]}>
              {items.map((webhook) => (
                <tr key={webhook.id}>
                  <Cell name="Name" main>
                    <Link href={`/webhooks/${webhook.id}`} className="text-accent underline">
                      {webhook.name}
                    </Link>
                  </Cell>
                  <Cell name="Workflow">
                    {workflows.find((one) => one.id === webhook.workflow_id)?.name ??
                      webhook.workflow_id.slice(0, 8)}
                  </Cell>
                  <Cell name="State">{webhook.enabled ? "Enabled" : "Disabled"}</Cell>
                  <Cell name="Last received">
                    {webhook.last_received_at ? formatDate(webhook.last_received_at) : "Never"}
                  </Cell>
                </tr>
              ))}
            </Table>
            <Pager pages={pages} next={next_cursor} label="Pages of webhooks" />
          </>
        )
      }
    </LoadState>
  );
}
