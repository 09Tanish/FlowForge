import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { beforeAll, describe, expect, it, vi } from "vitest";
import { SettingsForm } from "@/components/builder/settings-form";
import { CredentialList } from "@/components/credential-list";
import { startedBy } from "@/components/run-state";
import { WebhookList } from "@/components/webhook-list";
import type { NodeType, Settings } from "@/lib/definition";
import contracts from "./node-types.json";
import { page, stubPaths } from "./helpers";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
}));

beforeAll(() => {
  HTMLDialogElement.prototype.showModal ??= function (this: HTMLDialogElement) {
    this.open = true;
  };
  HTMLDialogElement.prototype.close ??= function (this: HTMLDialogElement) {
    this.open = false;
  };
});

const credential = (over: object) => ({
  id: "c1",
  name: "Billing",
  kind: "bearer",
  header: null,
  allowed_hosts: ["billing.example.com"],
  created_at: "2026-12-01T10:00:00Z",
  updated_at: "2026-12-01T10:00:00Z",
  disabled_at: null,
  ...over,
});
const notConfigured = {
  status: 503,
  body: { error: { code: "credentials_not_configured", message: "Off." } },
};

describe("credentials", () => {
  it("forgets the secret with the dialog, and says what to set if they are off", async () => {
    const { replies, fetchStub } = stubPaths({ "/credentials": page([]) });
    render(<CredentialList />);
    await userEvent.click(await screen.findByRole("button", { name: "New credential" }));
    await userEvent.type(screen.getByLabelText("Name"), "Billing");
    const secret = screen.getByLabelText("Token");
    expect(secret).toHaveAttribute("type", "password");
    expect(secret).toHaveAttribute("autocomplete", "off");
    await userEvent.type(secret, "s3cret");
    await userEvent.type(screen.getByLabelText("Allowed hosts"), "A.example.com, b.example.com");

    replies["/credentials"] = notConfigured;
    await userEvent.click(screen.getByRole("button", { name: "Store the credential" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Set CREDENTIALS_KEY");
    const sent = fetchStub.mock.calls.at(-1) as unknown as [string, RequestInit];
    expect(JSON.parse(String(sent[1].body))).toMatchObject({
      secret: "s3cret",
      allowed_hosts: ["a.example.com", "b.example.com"],
    });

    await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
    await userEvent.click(screen.getByRole("button", { name: "New credential" }));
    expect(screen.getByLabelText("Token")).toHaveValue("");
  });
});

describe("webhooks", () => {
  it("shows the secret once, and never again after it is closed", async () => {
    const hook = {
      id: "h1",
      workflow_id: "w1",
      name: "Shop",
      path: "/api/v1/hooks/h1",
      enabled: true,
      max_body_bytes: 1000,
      created_at: "2026-12-01T10:00:00Z",
      last_received_at: null,
    };
    const workflow = {
      id: "w1",
      name: "Orders",
      revision: 1,
      latest_version: 1,
      updated_at: "2026-12-01T10:00:00Z",
      archived_at: null,
    };
    stubPaths({
      "/workflows": page([workflow]),
      "/webhooks": page([]),
      "/workflows/w1/webhooks": { status: 201, body: { ...hook, secret: "only-once" } },
    });
    render(<WebhookList />);
    const create = await screen.findByRole("button", { name: "New webhook" });
    await vi.waitFor(() => expect(create).toBeEnabled());
    await userEvent.click(create);
    await userEvent.selectOptions(screen.getByLabelText("Workflow to start"), "w1");
    await userEvent.type(screen.getByLabelText("Name"), "Shop");
    await userEvent.click(screen.getByRole("button", { name: "Create the webhook" }));

    expect(await screen.findByLabelText("Secret")).toHaveValue("only-once");
    expect(screen.getByLabelText("Address")).toHaveValue("http://localhost:8000/api/v1/hooks/h1");
    await userEvent.click(screen.getByRole("button", { name: "I have stored it" }));
    expect(screen.queryByDisplayValue("only-once")).not.toBeInTheDocument();
  });
});

const typeNamed = (name: string) =>
  contracts.items.find((type) => type.name === name) as unknown as NodeType;

function Form({ type, seen }: { type: string; seen: (settings: Settings) => void }) {
  const [settings, setSettings] = useState<Settings>({});
  return (
    <SettingsForm
      node={{ id: "n", type, type_version: 1, name: "n", settings }}
      type={typeNamed(type)}
      disabled={false}
      onUnreadable={() => {}}
      onChange={(next) => {
        setSettings(next);
        seen(next);
      }}
    />
  );
}

async function entry(group: string, second: string, name: string, value: string) {
  const fieldset = within(screen.getByRole("group", { name: new RegExp(group) }));
  await userEvent.click(fieldset.getByRole("button", { name: "Add entry" }));
  await userEvent.type(fieldset.getByLabelText("Name 1"), name);
  await userEvent.type(fieldset.getByLabelText(`${second} 1`), value);
}

describe("the settings of the new node types", () => {
  it("edits maps, status numbers and the choice of a credential", async () => {
    stubPaths({
      "/credentials": page([
        credential({}),
        credential({ id: "c2", name: "Old", disabled_at: "2026-12-02T10:00:00Z" }),
      ]),
    });
    const seen = vi.fn();
    render(<Form type="http.send" seen={seen} />);

    await entry("Query parameters", "Value", "page", "2");
    await entry("Headers", "Value", "Accept", "text/plain");
    await entry("Body fields", "Path", "all", "order");
    await userEvent.type(screen.getByLabelText(/Expected status/), "200, 204");
    await screen.findByRole("option", { name: "Old (bearer) - disabled" });
    await userEvent.selectOptions(screen.getByLabelText(/Credential/), "c1");

    expect(seen).toHaveBeenLastCalledWith({
      query: { page: "2" },
      headers: { Accept: "text/plain" },
      body_fields: { all: "order" },
      expected_status: [200, 204],
      credential: "c1",
    });
  });

  it("reads fixed values as JSON, and keeps an empty path", async () => {
    const seen = vi.fn();
    render(<Form type="data.set_fields" seen={seen} />);

    await entry("Fixed values", "Value", "checked", "true");
    await entry("Values from the input", "Path", "whole", "x");
    await userEvent.clear(screen.getByLabelText("Path 1"));

    expect(seen).toHaveBeenLastCalledWith({ values: { checked: true }, paths: { whole: "" } });
    expect(screen.queryByText("Every entry needs a value.")).not.toBeInTheDocument();
  });
});

describe("what started a run", () => {
  it("is shown only if the API says it", () => {
    expect(startedBy("webhook")).toBe("A webhook");
    expect(startedBy(undefined)).toBeUndefined();
    expect(startedBy("something new")).toBeUndefined();
  });
});
