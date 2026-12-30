/** Credentials and webhooks: docs/api/credentials.md and docs/api/webhooks.md */

import {
  API_URL,
  isBoolean,
  isNumber,
  isRunState,
  isString,
  listOf,
  oneOf,
  orNull,
  page,
  pageOf,
  request,
  shape,
  type Page,
  type RunState,
} from "@/lib/api";

export const KINDS = ["bearer", "basic", "api_key"] as const;
export type Kind = (typeof KINDS)[number];
export type Credential = {
  id: string;
  name: string;
  kind: Kind;
  header: string | null;
  allowed_hosts: string[];
  created_at: string;
  updated_at: string;
  disabled_at: string | null;
};
export type Webhook = {
  id: string;
  workflow_id: string;
  name: string;
  /** Where to send, without the address of the API. */
  path: string;
  enabled: boolean;
  max_body_bytes: number;
  created_at: string;
  last_received_at: string | null;
};
export type Delivery = { delivery_id: string; run_id: string; state: RunState; created_at: string };

const isCredential = shape<Credential>({
  id: isString,
  name: isString,
  kind: oneOf(...KINDS),
  header: orNull(isString),
  allowed_hosts: listOf(isString),
  created_at: isString,
  updated_at: isString,
  disabled_at: orNull(isString),
});
const WEBHOOK = {
  id: isString,
  workflow_id: isString,
  name: isString,
  path: isString,
  enabled: isBoolean,
  max_body_bytes: isNumber,
  created_at: isString,
  last_received_at: orNull(isString),
};
const isWebhook = shape<Webhook>(WEBHOOK);
const isWithSecret = shape<Webhook & { secret: string }>({ ...WEBHOOK, secret: isString });
const isDelivery = shape<Delivery>({
  delivery_id: isString,
  run_id: isString,
  state: isRunState,
  created_at: isString,
});

const json = (method: string, body: unknown) => ({
  method,
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
});
const credentialPath = (id: string) => `/credentials/${encodeURIComponent(id)}`;
const webhookPath = (id: string) => `/webhooks/${encodeURIComponent(id)}`;

export const getCredentials = (cursor: string | null, limit = 20) =>
  request(page("/credentials", limit, cursor), pageOf(isCredential));
/** For the choice in the builder. */
export const getAllCredentials = async () => {
  const all: Credential[] = [];
  let cursor: string | null = null;
  // shortcut: the first 500 credentials. Search when somebody has more.
  for (let number = 0; number < 5; number += 1) {
    const found: Page<Credential> = await getCredentials(cursor, 100);
    all.push(...found.items);
    cursor = found.next_cursor;
    if (!cursor) break;
  }
  return all;
};
export type NewCredential = {
  name: string;
  kind: Kind;
  secret: string;
  username?: string;
  header?: string;
  allowed_hosts: string[];
};
export const createCredential = (wanted: NewCredential) =>
  request("/credentials", isCredential, { ...json("POST", wanted), acceptedStatuses: [201] });
export const replaceSecret = (
  id: string,
  change: { secret: string; username?: string; allowed_hosts?: string[] },
) => request(`${credentialPath(id)}/secret`, isCredential, json("PUT", change));
export const disableCredential = (id: string) =>
  request(credentialPath(id), (body): body is undefined => body === undefined, {
    method: "DELETE",
    acceptedStatuses: [204],
  });

/** The filter is a query, such as "workflow_id=…". */
export const getWebhooks = (cursor: string | null, filter = "") =>
  request(`${page("/webhooks", 20, cursor)}${filter && `&${filter}`}`, pageOf(isWebhook));
export const getWebhook = (id: string) => request(webhookPath(id), isWebhook);
export const createWebhook = (workflowId: string, name: string) =>
  request(`/workflows/${encodeURIComponent(workflowId)}/webhooks`, isWithSecret, {
    ...json("POST", { name }),
    acceptedStatuses: [201],
  });
export const setWebhookEnabled = (id: string, enabled: boolean) =>
  request(webhookPath(id), isWebhook, json("PATCH", { enabled }));
export const rotateSecret = (id: string) =>
  request(`${webhookPath(id)}/rotate`, isWithSecret, { method: "POST" });
export const getDeliveries = (id: string, cursor: string | null) =>
  request(page(`${webhookPath(id)}/deliveries`, 20, cursor), pageOf(isDelivery));
export const hookAddress = (webhook: Webhook) => `${API_URL}${webhook.path}`;
