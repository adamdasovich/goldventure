"use client";

import { useEffect, useRef, useState } from "react";
import { useAuth } from "@/contexts/AuthContext";
import { fetchTabJson } from "@/lib/companyTabs";

/**
 * One company-profile tab's payload (Management, Financial Statements),
 * fetched with the signed-in token so the tier gate applies.
 *
 * Refetched when the user signs in or out, not on AuthContext's 50-minute
 * token refresh, which changes nothing the user may see. A refetch keeps
 * what is on screen until the new payload lands, and keeps it if the refetch
 * fails: only a first load that fails shows `errorText`. A new `path` (another
 * company) starts from nothing.
 */
export function useCompanyTab<T>(path: string, errorText: string) {
  const { isLoading: authLoading, accessToken } = useAuth();
  const signedIn = Boolean(accessToken);
  const [data, setData] = useState<T | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const loadedPath = useRef<string | null>(null);

  useEffect(() => {
    if (authLoading) return;
    const controller = new AbortController();
    const refetch = loadedPath.current === path;
    (async () => {
      if (!refetch) {
        setData(null);
        setLoading(true);
      }
      setError(null);
      try {
        const payload = await fetchTabJson<T>(path, controller.signal);
        if (!controller.signal.aborted) {
          loadedPath.current = path;
          setData(payload);
        }
      } catch (err) {
        if (err instanceof Error && err.name === "AbortError") return;
        if (!refetch) setError(errorText);
      } finally {
        if (!controller.signal.aborted) setLoading(false);
      }
    })();
    return () => controller.abort();
  }, [path, signedIn, authLoading, errorText]);

  return { data, loading, error };
}
