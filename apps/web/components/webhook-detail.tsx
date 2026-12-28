"use client";

import Link from "next/link";
import { useCallback, useState } from "react";
import { LoadState } from "@/components/load-state";
import { NeedsRole } from "@/components/needs-role";
import { Pager, usePages } from "@/components/pager";
import { Problem } from "@/components/password-form";
import { RunStateLabel } from "@/components/run-state";
import { SendDialog } from "@/components/send-dialog";
import { BUTTON } from "@/components/styles";
import { Cell, Table } from "@/components/table";
import { CopyField, WebhookSecret } from "@/components/webhook-secret";
import {
  getDeliveries,
  getWebhook,
  hookAddress,
  rotateSecret,
  setWebhookEnabled,
  type Webhook,
} from "@/lib/connectors";
import { explain } from "@/lib/explain";
import { formatDate } from "@/lib/format";
import { usePolling } from "@/lib/polling";
import { asApiError, getWorkflow } from "@/lib/workflows";

const never = () => null;
const often = () => 5_000;

/** How to sign, as in docs/api/webhooks.md. The secret stays a variable. */
const example = (address: string) => `BODY='{"order": 1001}'
TIME=$(date +%s); ID=order-1001
SIGNATURE=$(printf '%s.%s.%s' "$TIME" "$ID" "$BODY" \\
  | openssl dgst -sha256 -hmac "$SECRET" -r | cut -d' ' -f1)
curl -X POST ${address} -d "$BODY" \\
  -H "X-FlowForge-Timestamp: $TIME" -H "X-FlowForge-Delivery: $ID" \\
  -H "X-FlowForge-Signature: v1=$SIGNATURE"`;

export function WebhookDetail({ id }: { id: string }) {
  const polled = usePolling(
    useCallback(() => getWebhook(id), [id]),
    often,
  );
  return (
    <>
      <div>
        <Link href="/webhooks" className="text-accent text-sm underline">
          All webhooks
        </Link>
        <h1 className="mt-2 [overflow-wrap:anywhere]">{polled.data?.name ?? "Webhook"}</h1>
      </div>
      <LoadState polled={polled} what="This webhook">
        {(webhook) => <Shown webhook={webhook} reload={polled.refresh} />}
      </LoadState>
    </>
  );
}

function Shown({ webhook, reload }: { webhook: Webhook; reload: () => void }) {
  const workflow = usePolling(
    useCallback(() => getWorkflow(webhook.workflow_id), [webhook.workflow_id]),
    never,
  );
  const address = hookAddress(webhook);
  return (
    <>
      <section
        aria-label="Summary"
        className="bg-surface border-line grid gap-3 rounded-lg border p-4 text-sm"
      >
        <p role="status" className="font-semibold">
          {webhook.enabled ? "Enabled" : "Disabled: every request is refused."}
        </p>
        <p>
          Starts the newest published version of{" "}
          <Link href={`/workflows/${webhook.workflow_id}`} className="text-accent underline">
            {workflow.data?.name ?? webhook.workflow_id}
          </Link>
          {workflow.data?.latest_version === null && ", which has none yet"}.
        </p>
        <CopyField label="Address" value={address} />
      </section>
      <NeedsRole role="editor" what="Changing a webhook">
        <Actions webhook={webhook} reload={reload} />
      </NeedsRole>
      <section aria-labelledby="sign" className="grid gap-2 text-sm">
        <h2 id="sign">How to sign a request</h2>
        <p>
          Put the secret into <code>SECRET</code>. The signature is the HMAC-SHA256 of the time, the
          delivery ID and the body, joined by dots. The same delivery ID starts only one execution.
        </p>
        <pre
          tabIndex={0}
          aria-label="Example"
          className="border-line bg-surface overflow-auto rounded-md border p-3 font-mono text-xs"
        >
          {example(address)}
        </pre>
      </section>
      <section aria-labelledby="deliveries" className="grid gap-3">
        <h2 id="deliveries">Deliveries</h2>
        <Deliveries id={webhook.id} />
      </section>
    </>
  );
}

function Actions({ webhook, reload }: { webhook: Webhook; reload: () => void }) {
  const [rotating, setRotating] = useState(false);
  const [secret, setSecret] = useState("");
  const [problem, setProblem] = useState("");
  const [sending, setSending] = useState(false);
  const toggle = async () => {
    setSending(true);
    setProblem("");
    try {
      await setWebhookEnabled(webhook.id, !webhook.enabled);
    } catch (error) {
      setProblem(explain(asApiError(error), "it was changed"));
    }
    setSending(false);
    reload();
  };
  return (
    <div className="flex flex-wrap gap-2 text-sm">
      <button type="button" className={BUTTON} disabled={sending} onClick={() => void toggle()}>
        {webhook.enabled ? "Disable" : "Enable"}
      </button>
      <button type="button" className={BUTTON} onClick={() => setRotating(true)}>
        New secret
      </button>
      {problem && <Problem>{problem}</Problem>}
      {rotating && (
        <SendDialog
          title="Make a new secret?"
          submit="Replace the secret"
          what="the secret was replaced"
          close={() => setRotating(false)}
          send={async () => {
            const changed = await rotateSecret(webhook.id);
            setRotating(false);
            setSecret(changed.secret);
          }}
        >
          <p>
            The old secret stops working at once. Requests signed with it are refused until the
            calling system has the new one.
          </p>
        </SendDialog>
      )}
      {secret && (
        <WebhookSecret address={hookAddress(webhook)} secret={secret} close={() => setSecret("")} />
      )}
    </div>
  );
}

function Deliveries({ id }: { id: string }) {
  const pages = usePages();
  return <DeliveryPage key={pages.cursor} id={id} pages={pages} />;
}

function DeliveryPage({ id, pages }: { id: string; pages: ReturnType<typeof usePages> }) {
  const { cursor } = pages;
  const polled = usePolling(
    useCallback(() => getDeliveries(id, cursor), [id, cursor]),
    often,
  );
  return (
    <LoadState polled={polled} what="The deliveries">
      {({ items, next_cursor }) =>
        items.length === 0 && pages.number === 1 ? (
          <p className="text-muted text-sm">No request has started an execution yet.</p>
        ) : (
          <>
            <Table label="Deliveries" columns={["Delivery ID", "Execution", "State", "Received"]}>
              {items.map((delivery) => (
                <tr key={delivery.run_id}>
                  <Cell name="Delivery ID" main>
                    {delivery.delivery_id}
                  </Cell>
                  <Cell name="Execution">
                    <Link
                      href={`/executions/${delivery.run_id}`}
                      className="text-accent font-mono underline"
                    >
                      {delivery.run_id.slice(0, 8)}
                    </Link>
                  </Cell>
                  <Cell name="State">
                    <RunStateLabel state={delivery.state} />
                  </Cell>
                  <Cell name="Received">{formatDate(delivery.created_at)}</Cell>
                </tr>
              ))}
            </Table>
            <Pager pages={pages} next={next_cursor} label="Pages of deliveries" />
          </>
        )
      }
    </LoadState>
  );
}
