"use client";

import {
  createContext,
  useContext,
  useState,
  useEffect,
  useRef,
  useCallback,
  ReactNode,
} from "react";
import { trackSignUp } from "@/lib/analytics";

interface SubscriptionFeatures {
  tier: string;
  daily_chat_limit: number;
  // "all" for Miner, { excludes } for Prospector, an explicit list for Explorer.
  investor_tools: string[] | "all" | { excludes: string[] };
  miner_only_tools?: string[];
}

interface SubscriptionInfo {
  tier: string;
  effective_tier: string;
  features?: SubscriptionFeatures;
}

interface User {
  id: number;
  username: string;
  email: string;
  full_name: string;
  user_type: string;
  is_staff?: boolean;
  is_superuser?: boolean;
  company_id?: number | null;
  company_name?: string | null;
  subscription?: SubscriptionInfo;
}

interface AuthContextType {
  user: User | null;
  accessToken: string | null;
  isAuthenticated: boolean;
  isLoading: boolean;
  subscription: SubscriptionInfo;
  login: (username: string, password: string) => Promise<void>;
  register: (
    username: string,
    email: string,
    password: string,
    fullName: string,
    userType: string,
  ) => Promise<void>;
  logout: (options?: { redirect?: boolean }) => void;
  // Resolves to the new access token; to `null` when the session is really
  // over (the refresh token was rejected and no other tab replaced it); to
  // `undefined` when nothing was decided (server 5xx/429, network failure):
  // callers keep the session and retry later.
  refreshAccessToken: () => Promise<string | null | undefined>;
}

const AuthContext = createContext<AuthContextType | undefined>(undefined);

// Token refresh interval: 50 minutes (tokens expire in 1 hour)
const TOKEN_REFRESH_INTERVAL = 50 * 60 * 1000;
// localStorage key a tab writes while it is refreshing (see refreshAccessToken).
const REFRESH_CLAIM_KEY = "jmi_refresh_claim";

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [accessToken, setAccessToken] = useState<string | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const refreshIntervalRef = useRef<NodeJS.Timeout | null>(null);
  const refreshPromiseRef = useRef<Promise<string | null | undefined> | null>(
    null,
  );

  const logout = (options?: { redirect?: boolean }) => {
    // Clear the token refresh interval
    if (refreshIntervalRef.current) {
      clearInterval(refreshIntervalRef.current);
      refreshIntervalRef.current = null;
    }

    setUser(null);
    setAccessToken(null);
    localStorage.removeItem("accessToken");
    localStorage.removeItem("refreshToken");
    localStorage.removeItem("user");
    // Force reload to clear all state (skipped for background/session-expiry
    // cleanup so deep links are not hijacked to the homepage)
    if (options?.redirect !== false) {
      window.location.assign(new URL("/", window.location.origin));
    }
  };

  const fetchCurrentUser = async (token: string) => {
    const response = await fetch(
      `${process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000/api"}/auth/me/`,
      {
        headers: {
          Authorization: `Bearer ${token}`,
        },
      },
    );

    if (!response.ok) {
      throw new Error("Failed to fetch user");
    }

    const userData = await response.json();
    setUser(userData);
    localStorage.setItem("user", JSON.stringify(userData));
  };

  // Refresh the access token using the refresh token
  const refreshAccessToken = useCallback(async (): Promise<
    string | null | undefined
  > => {
    // Concurrent callers share the in-flight refresh. The old guard returned
    // the CURRENT token instead — which is exactly the token the caller is
    // holding because it just 401ed, so a chat send racing the 50-minute
    // interval refresh would retry with the dead token and show "session
    // expired" to a validly logged-in user.
    if (refreshPromiseRef.current) {
      return refreshPromiseRef.current;
    }

    const refreshToken = localStorage.getItem("refreshToken");
    if (!refreshToken) {
      return null;
    }

    // Cross-tab claim: each tab records that it is refreshing. A loser whose
    // 401 arrives while another tab's claim is on record (or was placed in
    // the last ten seconds) waits for that tab's tokens; a tab that was the
    // only one refreshing gives up at once, so a genuinely dead session is
    // reported without a six-second pause.
    const claim = `${Date.now()}-${Math.random()}`;
    let otherTabRefreshing = false;
    try {
      const prior = localStorage.getItem(REFRESH_CLAIM_KEY);
      const priorAt = prior ? parseInt(prior, 10) : NaN;
      otherTabRefreshing =
        Number.isFinite(priorAt) && Date.now() - priorAt < 10_000;
      localStorage.setItem(REFRESH_CLAIM_KEY, claim);
    } catch {
      // storage unavailable: behave as a single tab
    }
    const releaseClaim = () => {
      try {
        if (localStorage.getItem(REFRESH_CLAIM_KEY) === claim) {
          localStorage.removeItem(REFRESH_CLAIM_KEY);
        }
      } catch {
        // ignore
      }
    };

    const doRefresh = async (): Promise<string | null | undefined> => {
      try {
        // NOTE: the backend route is /api/token/refresh/ (config/urls.py) —
        // the old /auth/token/refresh/ path does not exist, so every refresh
        // 404ed and the catch below logged every user out ~50 minutes in.
        const response = await fetch(
          `${process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000/api"}/token/refresh/`,
          {
            method: "POST",
            headers: {
              "Content-Type": "application/json",
            },
            body: JSON.stringify({ refresh: refreshToken }),
          },
        );

        if (response.status >= 500 || response.status === 429) {
          // The server, not the token, failed. Keep the session; the next
          // interval tick or 401-driven call retries with the same token.
          releaseClaim();
          return undefined;
        }
        if (!response.ok) {
          // Refresh token is invalid, log out
          throw new Error("Refresh token expired");
        }

        const data = await response.json();
        const newAccessToken = data.access;

        setAccessToken(newAccessToken);
        localStorage.setItem("accessToken", newAccessToken);

        // If a new refresh token was returned (token rotation), store it
        if (data.refresh) {
          localStorage.setItem("refreshToken", data.refresh);
        }
        releaseClaim();
        return newAccessToken;
      } catch (err) {
        if (err instanceof TypeError) {
          // fetch() itself failed (offline, DNS, aborted): nothing is known
          // about the token, so keep the session and retry later.
          releaseClaim();
          return undefined;
        }
        // Since 2026-10-23 the backend blacklists a refresh token the moment
        // it is rotated, so when two tabs refresh with the same token (both
        // restored at once, both 50-minute timers firing together) the loser
        // gets a 401 for a session that is perfectly alive in the other tab.
        // If another tab has claimed a refresh, give it up to ~6 s to finish
        // writing and adopt the tokens it stored; otherwise one immediate
        // re-read covers a winner that already finished.
        const adoptOtherTab = (): string | null => {
          const storedRefresh = localStorage.getItem("refreshToken");
          const storedAccess = localStorage.getItem("accessToken");
          if (storedRefresh && storedRefresh !== refreshToken && storedAccess) {
            setAccessToken(storedAccess);
            return storedAccess;
          }
          return null;
        };
        let claimedByOther = otherTabRefreshing;
        try {
          claimedByOther ||= localStorage.getItem(REFRESH_CLAIM_KEY) !== claim;
        } catch {
          // ignore
        }
        const attempts = claimedByOther ? 12 : 1;
        for (let i = 0; i < attempts; i++) {
          if (i > 0) await new Promise((r) => setTimeout(r, 500));
          const adopted = adoptOtherTab();
          if (adopted) return adopted;
        }
        releaseClaim();
        // Refresh failed, clear the session — but WITHOUT the hard redirect:
        // this path fires from background refreshes and page-mount checks,
        // and yanking the user to the homepage discarded whatever deep link
        // they had actually opened.
        logout({ redirect: false });
        return null;
      }
    };

    const promise = doRefresh().finally(() => {
      refreshPromiseRef.current = null;
    });
    refreshPromiseRef.current = promise;
    return promise;
  }, []);

  // Set up automatic token refresh
  const setupTokenRefresh = useCallback(() => {
    // Clear any existing interval
    if (refreshIntervalRef.current) {
      clearInterval(refreshIntervalRef.current);
    }

    // Set up new refresh interval
    refreshIntervalRef.current = setInterval(() => {
      refreshAccessToken();
    }, TOKEN_REFRESH_INTERVAL);
  }, [refreshAccessToken]);

  // Load user from localStorage on mount
  // Fire the deferred sign_up conversion on the page load that FOLLOWS
  // registration. register() sets this flag and then reloads; firing the event
  // before the reload drops it, because the reload wipes gtag's in-memory queue
  // before analytics.js can dispatch it.
  useEffect(() => {
    try {
      if (sessionStorage.getItem("jmi_pending_signup") === "1") {
        sessionStorage.removeItem("jmi_pending_signup");
        trackSignUp("email");
      }
    } catch {
      // sessionStorage unavailable — nothing to do.
    }
  }, []);

  /* eslint-disable react-hooks/set-state-in-effect -- the session is restored
     from localStorage after mount: reading it during render would differ from
     the server HTML (no session) and fail hydration */
  useEffect(() => {
    const storedToken = localStorage.getItem("accessToken");
    const storedUser = localStorage.getItem("user");

    if (storedToken && storedUser) {
      setAccessToken(storedToken);
      // Safely parse user data with error handling
      try {
        setUser(JSON.parse(storedUser));
      } catch {
        // Corrupted user data, clear storage
        localStorage.removeItem("user");
        localStorage.removeItem("accessToken");
        localStorage.removeItem("refreshToken");
        setIsLoading(false);
        return;
      }

      // Verify token is still valid, or try to refresh it.
      // Failures here clear state without redirecting — the user opened a
      // specific page; don't hijack them to the homepage over stale tokens.
      fetchCurrentUser(storedToken).catch(async () => {
        // Token might be expired, try to refresh
        const newToken = await refreshAccessToken();
        if (newToken) {
          // Refresh succeeded, fetch user with new token
          fetchCurrentUser(newToken).catch(() => {
            logout({ redirect: false });
          });
        } else if (newToken === null) {
          // The refresh token was rejected: the session is over.
          logout({ redirect: false });
        }
        // undefined: the server or network failed, nothing was decided.
        // Keep the stored session; the 50-minute refresh retries, and a
        // real 401 on a later call takes the rejected path above.
      });

      // Set up automatic token refresh
      setupTokenRefresh();
    }
    setIsLoading(false);

    // Cleanup on unmount
    return () => {
      if (refreshIntervalRef.current) {
        clearInterval(refreshIntervalRef.current);
      }
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- mount-only session restore; the helpers it calls are stable or deliberately re-created
  }, []);
  /* eslint-enable react-hooks/set-state-in-effect */

  const login = async (username: string, password: string) => {
    // Clear any existing auth data first
    localStorage.removeItem("accessToken");
    localStorage.removeItem("refreshToken");
    localStorage.removeItem("user");
    setUser(null);
    setAccessToken(null);

    const response = await fetch(
      `${process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000/api"}/auth/login/`,
      {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
        },
        body: JSON.stringify({ username, password }),
      },
    );

    if (!response.ok) {
      const error = await response.json();
      throw new Error(error.error || "Login failed");
    }

    const data = await response.json();

    setUser(data.user);
    setAccessToken(data.access);

    localStorage.setItem("accessToken", data.access);
    localStorage.setItem("refreshToken", data.refresh);
    localStorage.setItem("user", JSON.stringify(data.user));

    // Set up automatic token refresh
    setupTokenRefresh();

    // Force reload to ensure fresh state
    window.location.reload();
  };

  const register = async (
    username: string,
    email: string,
    password: string,
    fullName: string,
    userType: string,
  ) => {
    // Clear any existing auth data first
    localStorage.removeItem("accessToken");
    localStorage.removeItem("refreshToken");
    localStorage.removeItem("user");
    setUser(null);
    setAccessToken(null);

    const response = await fetch(
      `${process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000/api"}/auth/register/`,
      {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
        },
        body: JSON.stringify({
          username,
          email,
          password,
          full_name: fullName,
          user_type: userType,
        }),
      },
    );

    if (!response.ok) {
      const error = await response.json();
      throw new Error(error.error || "Registration failed");
    }

    const data = await response.json();

    setUser(data.user);
    setAccessToken(data.access);

    localStorage.setItem("accessToken", data.access);
    localStorage.setItem("refreshToken", data.refresh);
    localStorage.setItem("user", JSON.stringify(data.user));

    // Set up automatic token refresh
    setupTokenRefresh();

    // Google Ads / GA4 conversion: free-account registration completed.
    // Defer to the next page load — the reload below would otherwise wipe the
    // event from gtag's queue before it's sent. The effect above fires it.
    try {
      sessionStorage.setItem("jmi_pending_signup", "1");
    } catch {
      // sessionStorage unavailable — fall back to firing inline (best effort).
      trackSignUp("email");
    }

    // Force reload to ensure fresh state
    window.location.reload();
  };

  const DEFAULT_SUB: SubscriptionInfo = {
    tier: "explorer",
    effective_tier: "explorer",
  };
  const subscription: SubscriptionInfo = user?.subscription ?? DEFAULT_SUB;

  return (
    <AuthContext.Provider
      value={{
        user,
        accessToken,
        isAuthenticated: !!user,
        isLoading,
        subscription,
        login,
        register,
        logout,
        refreshAccessToken,
      }}
    >
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth() {
  const context = useContext(AuthContext);
  if (context === undefined) {
    throw new Error("useAuth must be used within an AuthProvider");
  }
  return context;
}
