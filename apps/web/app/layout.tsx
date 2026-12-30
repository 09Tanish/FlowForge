import type { Metadata } from "next";
import { headers } from "next/headers";
import type { ReactNode } from "react";
import { SessionGate } from "@/components/session-gate";
import { Shell } from "@/components/shell";
import { THEME_SCRIPT } from "@/lib/theme-script";
import { SystemStatusProvider } from "@/lib/system-status";
import "./globals.css";

export const metadata: Metadata = {
  title: { default: "FlowForge", template: "%s – FlowForge" },
  description: "Workflow automation platform",
};

export default async function RootLayout({ children }: { children: ReactNode }) {
  // Set by proxy.ts for this one request. Reading it also makes Next.js render every page anew, so
  // that its own scripts get the same nonce.
  const nonce = (await headers()).get("x-nonce") ?? undefined;
  return (
    // The theme script sets data-theme before React loads, which React would otherwise report.
    <html lang="en" suppressHydrationWarning>
      <head>
        {/* Browsers hide a nonce from the page, which React would report as a difference. */}
        <script
          nonce={nonce}
          suppressHydrationWarning
          dangerouslySetInnerHTML={{ __html: THEME_SCRIPT }}
        />
      </head>
      <body>
        <SystemStatusProvider>
          <SessionGate>
            <Shell>{children}</Shell>
          </SessionGate>
        </SystemStatusProvider>
      </body>
    </html>
  );
}
