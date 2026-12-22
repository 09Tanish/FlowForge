"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError } from "@/lib/api";

const AFTER_ERROR_MS = 5_000;

export type Polled<T> = {
  /** The newest answer. It stays while later requests fail. */
  data?: T;
  /** Why the last request failed. */
  error?: ApiError;
  refreshing: boolean;
  refresh: () => void;
};

/**
 * Loads something now and again later. An answer only counts if no newer request was started, so an
 * old one can't replace a newer one.
 *
 * `delay` says after which time to ask again, or null for never. Both functions must stay the same
 * between renders: a new one starts from the beginning.
 */
export function usePolling<T>(
  load: () => Promise<T>,
  delay: (data: T) => number | null,
): Polled<T> {
  const [result, setResult] = useState<{ data?: T; error?: ApiError }>({});
  const [refreshing, setRefreshing] = useState(false);
  const askNow = useRef<() => Promise<void>>(async () => {});

  useEffect(() => {
    const leaving = new AbortController();
    let newest = 0;
    let timer: ReturnType<typeof setTimeout> | undefined;

    const ask = async () => {
      clearTimeout(timer);
      const mine = ++newest;
      let next: { data: T } | { error: ApiError };
      try {
        next = { data: await load() };
      } catch (error) {
        next = {
          error: error instanceof ApiError ? error : new ApiError("unexpected", String(error)),
        };
      }
      if (leaving.signal.aborted || mine !== newest) return;
      setResult((before) => ("data" in next ? next : { data: before.data, error: next.error }));
      const wait = "data" in next ? delay(next.data) : AFTER_ERROR_MS;
      if (wait !== null) timer = setTimeout(askWhenVisible, wait);
    };
    const askWhenVisible = () => {
      if (!document.hidden) return void ask();
      const options = { once: true, signal: leaving.signal };
      document.addEventListener("visibilitychange", () => void ask(), options);
    };

    askNow.current = ask;
    void ask();
    return () => {
      leaving.abort();
      clearTimeout(timer);
    };
  }, [load, delay]);

  const refresh = useCallback(async () => {
    setRefreshing(true);
    await askNow.current();
    setRefreshing(false);
  }, []);

  return { ...result, refreshing, refresh };
}
