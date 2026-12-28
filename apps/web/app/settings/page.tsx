import type { Metadata } from "next";
import { ConnectionDetails } from "@/components/connection-details";

export const metadata: Metadata = { title: "Settings" };

export default function SettingsPage() {
  return (
    <div className="grid gap-6">
      <header>
        <h1>Settings</h1>
        <p className="text-muted mt-1 max-w-prose">
          Nothing can be changed here. FlowForge is configured with environment variables, and
          accounts are managed by administrators under Users.
        </p>
      </header>
      <ConnectionDetails />
    </div>
  );
}
