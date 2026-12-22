"use client";

import { createContext, use, useCallback, useEffect, useState, type ReactNode } from "react";
import { ApiError, getHealth, getReadiness } from "@/lib/api";

const POLL_MS = 15_000;

export type State = "checking" | "ok" | "unavailable" | "unknown";

export type SystemStatus = {
  api: State;
  postgres: State;
  redis: State;
  /** Whether everything FlowForge depends on works. */
  overall: State;
  version?: string;
  error?: ApiError;
  refreshing: boolean;
  refresh: () => void;
};

type Result = Omit<SystemStatus, "refreshing" | "refresh">;

const INITIAL: Result = {
  api: "checking",
  postgres: "checking",
  redis: "checking",
  overall: "checking",
};

async function check(): Promise<Result> {
  const [health, readiness] = await Promise.allSettled([getHealth(), getReadiness()]);
  const failure = [health, readiness].find((result) => result.status === "rejected");
  const error = failure?.reason instanceof ApiError ? failure.reason : undefined;
  const api = health.status === "fulfilled" ? "ok" : "unavailable";
  const checks = readiness.status === "fulfilled" ? readiness.value.checks : undefined;
  const postgres = checks?.postgres ?? "unknown";
  const redis = checks?.redis ?? "unknown";
  return {
    api,
    postgres,
    redis,
    overall: [api, postgres, redis].every((state) => state === "ok") ? "ok" : "unavailable",
    version: health.status === "fulfilled" ? health.value.version : undefined,
    error,
  };
}

const Context = createContext<SystemStatus | null>(null);

export function SystemStatusProvider({ children }: { children: ReactNode }) {
  const [result, setResult] = useState(INITIAL);
  const [refreshing, setRefreshing] = useState(false);

  useEffect(() => {
    let active = true;
    const poll = async () => {
      const next = await check();
      if (active) setResult(next);
    };
    void poll();
    const timer = setInterval(poll, POLL_MS);
    return () => {
      active = false;
      clearInterval(timer);
    };
  }, []);

  const refresh = useCallback(async () => {
    setRefreshing(true);
    setResult(await check());
    setRefreshing(false);
  }, []);

  return <Context value={{ ...result, refreshing, refresh }}>{children}</Context>;
}

export function useSystemStatus(): SystemStatus {
  const status = use(Context);
  if (!status) throw new Error("useSystemStatus needs a SystemStatusProvider above it");
  return status;
}
