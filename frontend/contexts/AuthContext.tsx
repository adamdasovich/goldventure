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
import { markInternalTraffic, trackSignUp } from "@/lib/analytics";
import { hasPendingAction, peekPendingAction } from "@/lib/pendingAction";
import { markNewAccount } from "@/lib/firstQuestion";
import { noteEmailVisit } from "@/lib/emailVisit";
import {
  refreshAccessToken as refreshStoredSession,
  SESSION_EVENT,
  type RefreshResult,
} from "@/lib/api";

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
  /** The Saturday watchlist email's opt-in; offered at the first Watch. */
  email_briefing_enabled?: boolean;
  /** ISO timestamp; on /auth/me only. */
  date_joined?: string | null;
  is_staff?: boolean;
  is_superuser?: boolean;
  company_id?: number | null;
  company_name?: string | null;
  company_slug?: string | null;
  subscription?: SubscriptionInfo;
}

interface AuthContextType {
  user: User | null;
  accessToken: string | null;
  isAuthenticated: boolean;
  isLoading: boolean;
  subscription: SubscriptionInfo;
  login: (username: string, password: string) => Promise<void>;
  /** No username: since 2026-11-26 the form does not ask for one and the
   *  server builds the @handle from the name. */
  register: (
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
  refreshAccessToken: () => Promise<RefreshResult>;
}

const AuthContext = createContext<AuthContextType | undefined>(undefined);

// Token refresh interval: 50 minutes (tokens expire in 1 hour)
const TOKEN_REFRESH_INTERVAL = 50 * 60 * 1000;

/** The front-door pages: registering from one of these lands on the
 *  dashboard. From anywhere else the page reloads in place (see register).
 *  /pricing is not one: a visitor there signed up to choose a plan. */
const SIGNUP_TO_DASHBOARD_PATHS = new Set([
  "/",
  "/platform",
  "/daily-briefing",
  "/about",
  "/dashboard",
]);
const API_BASE = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000/api";

/** `/auth/me/` failed; `status` is 0 for a network failure. */
class UserFetchError extends Error {
  status: number;
  constructor(status: number) {
    super(status ? `Failed to fetch user (${status})` : "Failed to fetch user");
    this.status = status;
  }
}

/** Only these mean the token itself was rejected. A 5xx or a network drop
 *  says nothing about the session. */
const isAuthRejection = (err: unknown) =>
  err instanceof UserFetchError && (err.status === 401 || err.status === 403);

function parseStoredUser(raw: string | null): User | null {
  if (!raw) return null;
  try {
    return JSON.parse(raw) as User;
  } catch {
    return null;
  }
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [accessToken, setAccessToken] = useState<string | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const refreshIntervalRef = useRef<NodeJS.Timeout | null>(null);
  // Set when /auth/me/ failed for a reason other than the token (5xx,
  // network): the next interval tick fetches the user again.
  const userFetchPendingRef = useRef(false);

  const logout = (options?: { redirect?: boolean }) => {
    // Clear the token refresh interval
    if (refreshIntervalRef.current) {
      clearInterval(refreshIntervalRef.current);
      refreshIntervalRef.current = null;
    }
    userFetchPendingRef.current = false;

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
  // Read by the refresh wrapper and the storage listener, which are created
  // once; the ref keeps them on the current logout without re-subscribing.
  const logoutRef = useRef(logout);
  useEffect(() => {
    logoutRef.current = logout;
  });

  const fetchCurrentUser = async (token: string) => {
    let response: Response;
    try {
      response = await fetch(`${API_BASE}/auth/me/`, {
        headers: {
          Authorization: `Bearer ${token}`,
        },
      });
    } catch {
      throw new UserFetchError(0);
    }

    if (!response.ok) {
      throw new UserFetchError(response.status);
    }

    const userData = await response.json();
    userFetchPendingRef.current = false;
    setUser(userData);
    localStorage.setItem("user", JSON.stringify(userData));
  };

  // Refresh the access token. The refresh itself (single-flight, cross-tab
  // claim, adopt-the-other-tab wait, localStorage writes) lives in lib/api so
  // a data fetch that races hourly expiry and this provider share ONE refresh:
  // the backend blacklists a rotated refresh token, so two refreshes with the
  // same token mean the loser is logged out of a live session. Here we only
  // mirror the outcome into React state.
  const refreshAccessToken = useCallback(async (): Promise<RefreshResult> => {
    const result = await refreshStoredSession();
    if (typeof result === "string") {
      setAccessToken(result);
    } else if (result === null) {
      // Storage is already cleared; drop the React state without a redirect
      // (background refreshes and page-mount checks land here, and the user
      // opened a specific page).
      logoutRef.current({ redirect: false });
    }
    return result;
  }, []);

  // Set up automatic token refresh
  const setupTokenRefresh = useCallback(() => {
    // Clear any existing interval
    if (refreshIntervalRef.current) {
      clearInterval(refreshIntervalRef.current);
    }

    // Set up new refresh interval
    refreshIntervalRef.current = setInterval(async () => {
      const token = await refreshAccessToken();
      // A user fetch that failed on the server or network earlier is
      // retried here, with the fresh token.
      if (token && userFetchPendingRef.current) {
        fetchCurrentUser(token).catch((err) => {
          if (isAuthRejection(err)) logoutRef.current({ redirect: false });
        });
      }
    }, TOKEN_REFRESH_INTERVAL);
  }, [refreshAccessToken]);

  // Load user from localStorage on mount
  // Fire the deferred sign_up conversion on the page load that FOLLOWS
  // registration. register() sets this flag and then reloads; firing the event
  // before the reload drops it, because the reload wipes gtag's in-memory queue
  // before analytics.js can dispatch it.
  useEffect(() => {
    // A visit from one of our emails is remembered for the tab, before
    // /ask-socrates strips the query string it arrived with.
    noteEmailVisit();
    try {
      const pending = sessionStorage.getItem("jmi_pending_signup");
      if (pending) {
        sessionStorage.removeItem("jmi_pending_signup");
        // "1" from before the user type was recorded; otherwise the type.
        trackSignUp("email", pending === "1" ? undefined : pending);
      }
    } catch {
      // sessionStorage unavailable — nothing to do.
    }
  }, []);

  // The owner's own visits are tagged for GA4. A sign-in reloads the page
  // and components/GoogleAnalytics.tsx picks the session up there; this
  // covers a session adopted from another tab, where nothing reloads.
  useEffect(() => {
    if (user?.is_superuser) markInternalTraffic();
  }, [user?.is_superuser]);

  /* eslint-disable react-hooks/set-state-in-effect -- the session is restored
     from localStorage after mount: reading it during render would differ from
     the server HTML (no session) and fail hydration */
  useEffect(() => {
    const storedToken = localStorage.getItem("accessToken");
    const storedUser = localStorage.getItem("user");

    if (storedToken && storedUser) {
      setAccessToken(storedToken);
      // Safely parse user data with error handling
      const parsed = parseStoredUser(storedUser);
      if (!parsed) {
        // Corrupted user data, clear storage
        localStorage.removeItem("user");
        localStorage.removeItem("accessToken");
        localStorage.removeItem("refreshToken");
        setIsLoading(false);
        return;
      }
      setUser(parsed);

      // Verify token is still valid, or try to refresh it.
      // Failures here clear state without redirecting — the user opened a
      // specific page; don't hijack them to the homepage over stale tokens.
      fetchCurrentUser(storedToken).catch(async (err) => {
        if (!isAuthRejection(err)) {
          // The server or network failed, not the token: keep the stored
          // session and fetch the user again on the next interval tick.
          userFetchPendingRef.current = true;
          return;
        }
        // Token might be expired, try to refresh
        const newToken = await refreshAccessToken();
        if (newToken) {
          // Refresh succeeded, fetch user with new token
          fetchCurrentUser(newToken).catch((err2) => {
            if (isAuthRejection(err2)) logoutRef.current({ redirect: false });
            else userFetchPendingRef.current = true;
          });
        }
        // null: refreshAccessToken already cleared the session.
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

  // Cross-tab session. `storage` fires in every OTHER tab when one tab
  // writes localStorage: a login or a token refresh there is adopted here
  // (so this tab stops holding a token the backend has since rotated out),
  // and a logout there clears this tab too — before this, the other tabs
  // kept a dead session on screen until their next request 401ed.
  // SESSION_EVENT is the same-tab counterpart: lib/api fires it when a data
  // fetch's own 401 → refresh changed or ended the session.
  useEffect(() => {
    const adopt = (token: string | null, rawUser: string | null) => {
      if (!token) {
        if (localStorage.getItem("accessToken")) return; // mid-login clear
        logoutRef.current({ redirect: false });
        return;
      }
      setAccessToken(token);
      const parsed = parseStoredUser(rawUser);
      if (parsed) setUser(parsed);
      if (!refreshIntervalRef.current) setupTokenRefresh();
    };

    const onStorage = (e: StorageEvent) => {
      if (e.key !== "accessToken" && e.key !== "user" && e.key !== null) return;
      adopt(localStorage.getItem("accessToken"), localStorage.getItem("user"));
    };
    const onSession = (e: Event) => {
      const token = (e as CustomEvent<string | null>).detail ?? null;
      adopt(token, localStorage.getItem("user"));
    };

    window.addEventListener("storage", onStorage);
    window.addEventListener(SESSION_EVENT, onSession);
    return () => {
      window.removeEventListener("storage", onStorage);
      window.removeEventListener(SESSION_EVENT, onSession);
    };
  }, [setupTokenRefresh]);

  const login = async (username: string, password: string) => {
    // Clear any existing auth data first
    localStorage.removeItem("accessToken");
    localStorage.removeItem("refreshToken");
    localStorage.removeItem("user");
    setUser(null);
    setAccessToken(null);

    const response = await fetch(`${API_BASE}/auth/login/`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
      },
      body: JSON.stringify({ username, password }),
    });

    if (!response.ok) {
      // A proxy error page is HTML, not JSON.
      const error = await response.json().catch(() => ({}));
      throw new Error(error.error || "Login failed");
    }

    const data = await response.json();

    // Stored, not set in state: the reload below restores the session from
    // storage. Setting it here signed the outgoing page in for a moment,
    // and its effects (the pending question or Watch replays) took the
    // saved action and started its request just before the unload killed
    // it, so the reloaded page found nothing to carry out.
    localStorage.setItem("accessToken", data.access);
    localStorage.setItem("refreshToken", data.refresh);
    localStorage.setItem("user", JSON.stringify(data.user));

    // Force reload to ensure fresh state
    window.location.reload();
  };

  const register = async (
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

    const response = await fetch(`${API_BASE}/auth/register/`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
      },
      body: JSON.stringify({
        email,
        password,
        full_name: fullName,
        user_type: userType,
      }),
    });

    if (!response.ok) {
      const error = await response.json().catch(() => ({}));
      throw new Error(error.error || "Registration failed");
    }

    const data = await response.json();

    // Stored, not set in state, for the reason login() gives: the page
    // load that follows restores the session and carries out any pending
    // question or Watch exactly once.
    localStorage.setItem("accessToken", data.access);
    localStorage.setItem("refreshToken", data.refresh);
    localStorage.setItem("user", JSON.stringify(data.user));

    // Google Ads / GA4 conversion: free-account registration completed.
    // Defer to the next page load — the reload below would otherwise wipe the
    // event from gtag's queue before it's sent. The effect above fires it.
    try {
      sessionStorage.setItem("jmi_pending_signup", userType || "1");
    } catch {
      // sessionStorage unavailable — fall back to firing inline (best effort).
      trackSignUp("email", userType);
    }

    // A registration that carried no question (and no Watch, which has its
    // own offer, the Saturday email) is offered a first question on the
    // page load that follows: components/socrates/FirstQuestionOffer.tsx.
    // A forum Join kept through sign-up (2026-12-01) has no offer of its
    // own, so it still gets this one; `pending` below (the redirect) counts
    // every kind.
    const pending = hasPendingAction();
    const kept = peekPendingAction();
    if (kept?.kind !== "socrates" && kept?.kind !== "watch") markNewAccount();

    // Stay on the page when signing up was about it: a question or a Watch
    // the account wall interrupted is carried out there (lib/pendingAction
    // .ts), and on any other page the account is what unlocks it (a gated
    // tool, a financing, an event). Only from the front-door pages, where
    // registering is about the account itself, does a new account go to
    // the dashboard and its "Start here". Either way a full load.
    if (pending || !SIGNUP_TO_DASHBOARD_PATHS.has(window.location.pathname)) {
      window.location.reload();
    } else {
      // A full load on purpose, as the reload above: every provider starts
      // from the new session instead of patching the signed-out state.
      // eslint-disable-next-line @next/next/no-location-assign-relative-destination
      window.location.href = "/dashboard";
    }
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
