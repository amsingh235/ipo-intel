"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError } from "./api";

export interface ApiState<T> {
  data: T | null;
  error: ApiError | null;
  loading: boolean;
  reload: () => void;
}

/** Fetch a GET endpoint. `path = null` disables. `refreshMs` polls real endpoints (never simulates). */
export function useApi<T>(path: string | null, opts?: { refreshMs?: number }): ApiState<T> {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [loading, setLoading] = useState<boolean>(path !== null);
  const [tick, setTick] = useState(0);
  const first = useRef(true);

  useEffect(() => {
    if (path === null) { setLoading(false); return; }
    let cancelled = false;
    if (first.current || tick === 0) setLoading(true);
    first.current = false;
    api<T>(path)
      .then((d) => { if (!cancelled) { setData(d); setError(null); } })
      .catch((e: unknown) => { if (!cancelled) { setError(e instanceof ApiError ? e : new ApiError(String(e), 0)); setData(null); } })
      .finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
  }, [path, tick]);

  useEffect(() => {
    if (!opts?.refreshMs || path === null) return;
    const h = setInterval(() => setTick((t) => t + 1), opts.refreshMs);
    return () => clearInterval(h);
  }, [opts?.refreshMs, path]);

  const reload = useCallback(() => setTick((t) => t + 1), []);
  return { data, error, loading, reload };
}

export function useDebounced<T>(value: T, ms = 300): T {
  const [v, setV] = useState(value);
  useEffect(() => { const h = setTimeout(() => setV(value), ms); return () => clearTimeout(h); }, [value, ms]);
  return v;
}
