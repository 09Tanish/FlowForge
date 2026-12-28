import type { Metadata } from "next";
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

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    // The theme script sets data-theme before React loads, which React would otherwise report.
    <html lang="en" suppressHydrationWarning>
      <head>
        <script dangerouslySetInnerHTML={{ __html: THEME_SCRIPT }} />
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
