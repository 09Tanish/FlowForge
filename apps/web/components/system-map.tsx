"use client";

import { Database, Layers, Monitor, Server, type LucideIcon } from "lucide-react";
import { StatusLabel } from "@/components/status-label";
import { useSystemStatus, type State } from "@/lib/system-status";

const WORDS: Record<State, string> = {
  checking: "Checking",
  ok: "Working",
  unavailable: "Can't be reached",
  unknown: "Unknown",
};

type NodeProps = { icon: LucideIcon; name: string; role: string; state: State };

function Node({ icon: Icon, name, role, state }: NodeProps) {
  return (
    <div className="bg-surface border-line flex flex-col justify-center rounded-lg border p-4">
      <div className="flex items-center gap-2">
        <Icon aria-hidden className="text-muted size-4" />
        <h3 className="font-semibold">{name}</h3>
      </div>
      <p className="text-muted mt-1 mb-3 text-sm">{role}</p>
      <StatusLabel state={state}>{WORDS[state]}</StatusLabel>
    </div>
  );
}

/** A solid line is a working connection. A dashed one is not confirmed. */
function Link({ state }: { state: State }) {
  const look = {
    checking: "border-dashed border-wait",
    ok: "border-solid border-ok",
    unavailable: "border-dashed border-bad",
    unknown: "border-dashed border-muted",
  }[state];
  return (
    <div
      aria-hidden
      className={`ml-6 h-5 border-l-2 lg:ml-0 lg:h-0 lg:w-10 lg:self-center lg:border-t-2 lg:border-l-0 ${look}`}
    />
  );
}

export function SystemMap() {
  const { api, postgres, redis } = useSystemStatus();
  return (
    <div className="grid lg:grid-cols-[1fr_auto_1fr_auto]">
      <Node icon={Monitor} name="This browser" role="Shows the interface" state="ok" />
      <Link state={api} />
      <Node icon={Server} name="API" role="Answers every request" state={api} />
      <div className="grid lg:grid-cols-[auto_minmax(13rem,1fr)] lg:gap-y-4">
        <Link state={postgres} />
        <Node
          icon={Database}
          name="PostgreSQL"
          role="Keeps all data and hands out work"
          state={postgres}
        />
        <Link state={redis} />
        <Node icon={Layers} name="Redis" role="Carries step messages to workers" state={redis} />
      </div>
    </div>
  );
}
