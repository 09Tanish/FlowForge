import type { Metadata } from "next";
import { ConnectionDetails } from "@/components/connection-details";

export const metadata: Metadata = { title: "Settings" };

export default function SettingsPage() {
  return (
    <div className="grid gap-6">
      <header>
        <h1>Settings</h1>
        <p className="text-muted mt-1 max-w-prose">
          Nothing can be changed here yet. Accounts and access settings are planned for Phase 5.
          Until then, FlowForge is configured with environment variables.
        </p>
      </header>
      <ConnectionDetails />
    </div>
  );
}
