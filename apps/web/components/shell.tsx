"use client";

import {
  Anvil,
  CalendarClock,
  KeyRound,
  Webhook,
  ScrollText,
  Users,
  LayoutDashboard,
  ListChecks,
  Menu,
  PanelLeftClose,
  PanelLeftOpen,
  Settings,
  TriangleAlert,
  Workflow,
  X,
} from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useState, type ReactNode } from "react";
import { AccountMenu } from "@/components/account-menu";
import { StatusLabel } from "@/components/status-label";
import { ThemeToggle } from "@/components/theme-toggle";
import { useSession } from "@/lib/session";
import { useSystemStatus, type State } from "@/lib/system-status";

const ROUTES = [
  { href: "/", label: "Dashboard", Icon: LayoutDashboard },
  { href: "/workflows", label: "Workflows", Icon: Workflow },
  { href: "/executions", label: "Executions", Icon: ListChecks },
  { href: "/schedules", label: "Schedules", Icon: CalendarClock },
  { href: "/webhooks", label: "Webhooks", Icon: Webhook },
  { href: "/failures", label: "Failures", Icon: TriangleAlert },
  { href: "/credentials", label: "Credentials", Icon: KeyRound },
  { href: "/settings", label: "Settings", Icon: Settings },
];

const ADMIN_ROUTES = [
  { href: "/users", label: "Users", Icon: Users },
  { href: "/audit", label: "Audit log", Icon: ScrollText },
];

const API_WORDS: Record<State, string> = {
  checking: "Connecting to API",
  ok: "API connected",
  unavailable: "API disconnected",
  unknown: "API unknown",
};

const SYSTEM_WORDS: Record<State, string> = {
  checking: "Checking system",
  ok: "System healthy",
  unavailable: "System unhealthy",
  unknown: "System unknown",
};

function Brand({ compact = false }: { compact?: boolean }) {
  return (
    <Link href="/" className="flex items-center gap-2.5">
      <Anvil aria-hidden className="text-accent size-6 shrink-0" />
      <span
        className={compact ? "sr-only" : "text-lg font-bold tracking-tight [font-stretch:118%]"}
      >
        FlowForge
      </span>
    </Link>
  );
}

function Navigation({
  compact = false,
  onNavigate,
}: {
  compact?: boolean;
  onNavigate?: () => void;
}) {
  const pathname = usePathname();
  const session = useSession();
  const admin = session.state === "signed_in" && session.role === "admin";
  return (
    <nav aria-label="Main">
      <ul className="grid gap-1">
        {[...ROUTES, ...(admin ? ADMIN_ROUTES : [])].map(({ href, label, Icon }) => {
          const current = href === "/" ? pathname === "/" : pathname.startsWith(href);
          return (
            <li key={href}>
              <Link
                href={href}
                onClick={onNavigate}
                aria-current={current ? "page" : undefined}
                title={compact ? label : undefined}
                className={`flex items-center gap-3 rounded-md px-3 py-2 text-sm font-medium ${
                  current
                    ? "bg-accent-soft text-accent"
                    : "text-muted hover:bg-canvas hover:text-ink"
                }`}
              >
                <Icon aria-hidden className="size-5 shrink-0" />
                <span className={compact ? "sr-only" : ""}>{label}</span>
              </Link>
            </li>
          );
        })}
      </ul>
    </nav>
  );
}

export function Shell({ children }: { children: ReactNode }) {
  const [collapsed, setCollapsed] = useState(false);
  const [menuOpen, setMenuOpen] = useState(false);
  const { api, overall } = useSystemStatus();
  const CollapseIcon = collapsed ? PanelLeftOpen : PanelLeftClose;
  const MenuIcon = menuOpen ? X : Menu;

  return (
    <div className="flex min-h-dvh">
      <a
        href="#content"
        className="bg-surface sr-only z-10 rounded-md px-4 py-2 focus:not-sr-only focus:fixed focus:top-2 focus:left-2"
      >
        Skip to content
      </a>

      <aside
        className={`bg-surface border-line sticky top-0 hidden h-dvh shrink-0 flex-col gap-6 border-r px-3 py-4 md:flex ${
          collapsed ? "w-[4.25rem]" : "w-60"
        }`}
      >
        <div className="px-2.5">
          <Brand compact={collapsed} />
        </div>
        <Navigation compact={collapsed} />
        <button
          type="button"
          onClick={() => setCollapsed(!collapsed)}
          aria-expanded={!collapsed}
          title={collapsed ? "Expand sidebar" : undefined}
          className="text-muted hover:bg-canvas hover:text-ink mt-auto flex items-center gap-3 rounded-md px-3 py-2 text-sm font-medium"
        >
          <CollapseIcon aria-hidden className="size-5 shrink-0" />
          <span className={collapsed ? "sr-only" : ""}>
            {collapsed ? "Expand sidebar" : "Collapse sidebar"}
          </span>
        </button>
      </aside>

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="bg-surface border-line border-b px-4 py-2 md:px-8">
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
            <button
              type="button"
              onClick={() => setMenuOpen(!menuOpen)}
              aria-expanded={menuOpen}
              aria-label="Menu"
              className="hover:bg-canvas rounded-md p-2 md:hidden"
            >
              <MenuIcon aria-hidden className="size-5" />
            </button>
            <div className="md:hidden">
              <Brand />
            </div>
            <div
              role="status"
              className="order-last flex w-full gap-x-5 py-1 md:order-none md:w-auto"
            >
              <StatusLabel state={api}>{API_WORDS[api]}</StatusLabel>
              <StatusLabel state={overall}>{SYSTEM_WORDS[overall]}</StatusLabel>
            </div>
            <div className="ml-auto flex items-center gap-2">
              <AccountMenu />
              <ThemeToggle />
            </div>
          </div>
          {menuOpen && (
            <div className="py-3 md:hidden">
              <Navigation onNavigate={() => setMenuOpen(false)} />
            </div>
          )}
        </header>
        <main
          id="content"
          className="w-full max-w-6xl flex-1 px-4 py-8 has-[[data-wide]]:max-w-none md:px-8"
        >
          {children}
        </main>
      </div>
    </div>
  );
}
