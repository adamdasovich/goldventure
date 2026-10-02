"use client";

import { useEffect, useRef, useState } from "react";
import { useAuth } from "@/contexts/AuthContext";
import { fetchTabJson } from "@/lib/companyTabs";

/**
 * One company-profile tab's payload (Management, Financial Statements),
 * fetched with the signed-in token so the tier gate applies.
 *
 * Refetched when the user signs in or out, not on AuthContext's 50-minute
 * token refresh, which changes nothing the user may see. What is on screen
 * stays while a refetch runs. If the refetch fails, `errorText` shows; the old
 * payload stays only when it is no more than the user may now see (the
 * anonymous teaser after signing in), and goes when it was fetched signed in
 * and the user has signed out. A new `path` (another company) starts empty.
 */
export function useCompanyTab<T>(path: string, errorText: string) {
  const { isLoading: authLoading, accessToken } = useAuth();
  const signedIn = Boolean(accessToken);
  const [data, setData] = useState<T | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  // Which payload `data` is: its path, and whether it was fetched signed in.
  const shown = useRef<{ path: string; signedIn: boolean } | null>(null);

  useEffect(() => {
    if (authLoading) return;
    const controller = new AbortController();
    (async () => {
      if (shown.current?.path !== path) {
        shown.current = null;
        setData(null);
        setLoading(true);
      }
      setError(null);
      try {
        const payload = await fetchTabJson<T>(path, controller.signal);
        if (!controller.signal.aborted) {
          shown.current = { path, signedIn };
          setData(payload);
        }
      } catch (err) {
        // A superseded request's error (apiFetch can turn an aborted body
        // read into an ApiError) belongs to no state on screen.
        if (controller.signal.aborted) return;
        if (err instanceof Error && err.name === "AbortError") return;
        if (shown.current?.signedIn && !signedIn) {
          // Signed out: what was fetched signed in may not stay.
          shown.current = null;
          setData(null);
        }
        setError(errorText);
      } finally {
        if (!controller.signal.aborted) setLoading(false);
      }
    })();
    return () => controller.abort();
  }, [path, signedIn, authLoading, errorText]);

  return { data, loading, error };
}
