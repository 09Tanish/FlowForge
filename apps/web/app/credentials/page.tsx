import type { Metadata } from "next";
import { CredentialList } from "@/components/credential-list";

export const metadata: Metadata = { title: "Credentials" };

export default function CredentialsPage() {
  return (
    <div className="grid grid-cols-[minmax(0,1fr)] gap-6">
      <header>
        <h1>Credentials</h1>
        <p className="text-muted mt-1">
          Secrets for services outside. They can be set, never read.
        </p>
      </header>
      <CredentialList />
    </div>
  );
}
