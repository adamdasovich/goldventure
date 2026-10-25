"use client";

import {
  createContext,
  useContext,
  useState,
  useEffect,
  useCallback,
  useRef,
  ReactNode,
} from "react";
import { useAuth } from "./AuthContext";

interface IdleTimeoutContextType {
  isIdle: boolean;
  showWarning: boolean;
  remainingTime: number;
  resetTimer: () => void;
}

const IdleTimeoutContext = createContext<IdleTimeoutContextType | undefined>(
  undefined,
);

// Configuration
const IDLE_TIMEOUT = 30 * 60 * 1000; // 30 minutes in ms
const WARNING_BEFORE = 5 * 60 * 1000; // Show warning 5 minutes before logout
const WARNING_TIME = IDLE_TIMEOUT - WARNING_BEFORE; // 25 minutes
// Shared across tabs: the idle clock used to be per tab while the logout it
// triggers clears the one localStorage session, so a tab left in the
// background logged out the tab the user was typing in.
const LAST_ACTIVITY_KEY = "jmi_last_activity";

function readSharedActivity(): number {
  try {
    const raw = localStorage.getItem(LAST_ACTIVITY_KEY);
    const at = raw ? parseInt(raw, 10) : NaN;
    return Number.isFinite(at) ? at : 0;
  } catch {
    return 0;
  }
}

function writeSharedActivity(at: number) {
  try {
    localStorage.setItem(LAST_ACTIVITY_KEY, String(at));
  } catch {
    // storage unavailable: this tab keeps its own clock
  }
}

interface IdleTimeoutProviderProps {
  children: ReactNode;
}

export function IdleTimeoutProvider({ children }: IdleTimeoutProviderProps) {
  const { isAuthenticated, logout } = useAuth();
  const [lastActivity, setLastActivity] = useState<number>(() => Date.now());
  // Mirror of lastActivity readable synchronously inside effects. The idle
  // check below runs immediately when isAuthenticated flips to true, in the
  // same commit as the login-reset effect — a state value would still be the
  // stale one from before login in that closure, the ref is not.
  const lastActivityRef = useRef<number>(lastActivity);
  const [showWarning, setShowWarning] = useState(false);
  const [remainingTime, setRemainingTime] = useState(WARNING_BEFORE);
  const [isIdle, setIsIdle] = useState(false);

  const markActivity = useCallback(() => {
    const now = Date.now();
    lastActivityRef.current = now;
    writeSharedActivity(now);
    setLastActivity(now);
  }, []);

  // Another tab's activity arrives through the storage event; the check
  // below also re-reads the key, so a missed event only delays this by a tick.
  useEffect(() => {
    const onStorage = (e: StorageEvent) => {
      if (e.key !== LAST_ACTIVITY_KEY) return;
      const at = readSharedActivity();
      if (at > lastActivityRef.current) lastActivityRef.current = at;
    };
    window.addEventListener("storage", onStorage);
    return () => window.removeEventListener("storage", onStorage);
  }, []);

  // Reset the timer on user activity
  const resetTimer = useCallback(() => {
    markActivity();
    setShowWarning(false);
    setIsIdle(false);
    setRemainingTime(WARNING_BEFORE);
  }, [markActivity]);

  // Start the idle clock fresh on every login. Without this, a logged-out
  // page left open for 30+ minutes (exactly what the idle logout leaves
  // behind) carried its stale timestamp into the next login: the check below
  // fired on the isAuthenticated flip, saw "idle", and called logout() —
  // wiping the just-issued tokens from localStorage before login()'s reload
  // landed. The first login after an idle logout therefore never took; the
  // reload reset the timestamp, so the second one did. Declared before the
  // check effect so it runs first within the same commit.
  const wasAuthenticatedRef = useRef(isAuthenticated);
  useEffect(() => {
    if (isAuthenticated && !wasAuthenticatedRef.current) {
      markActivity();
    }
    wasAuthenticatedRef.current = isAuthenticated;
  }, [isAuthenticated, markActivity]);

  // Track user activity — while logged out too, so typing into the login
  // form counts and the clock is current the moment the session starts.
  useEffect(() => {
    const events = [
      "mousedown",
      "mousemove",
      "keydown",
      "scroll",
      "touchstart",
      "click",
    ];

    const handleActivity = () => {
      // Only reset if not showing warning (user must explicitly dismiss)
      if (!showWarning) {
        markActivity();
      }
    };

    // Throttle the activity handler to avoid too many updates
    let throttleTimeout: NodeJS.Timeout | null = null;
    const throttledHandler = () => {
      if (!throttleTimeout) {
        handleActivity();
        throttleTimeout = setTimeout(() => {
          throttleTimeout = null;
        }, 1000); // Only update once per second
      }
    };

    events.forEach((event) => {
      window.addEventListener(event, throttledHandler, { passive: true });
    });

    return () => {
      events.forEach((event) => {
        window.removeEventListener(event, throttledHandler);
      });
      if (throttleTimeout) {
        clearTimeout(throttleTimeout);
      }
    };
  }, [showWarning, markActivity]);

  // Check for idle state
  useEffect(() => {
    if (!isAuthenticated) {
      // eslint-disable-next-line react-hooks/set-state-in-effect -- the warning and idle flags are owned by the interval below; they are reset when the session ends, where no timer runs
      setShowWarning(false);
      setIsIdle(false);
      return;
    }

    const checkIdle = () => {
      const now = Date.now();
      // Any active tab keeps every tab alive.
      const shared = readSharedActivity();
      if (shared > lastActivityRef.current) lastActivityRef.current = shared;
      const timeSinceActivity = now - lastActivityRef.current;

      if (timeSinceActivity >= IDLE_TIMEOUT) {
        // Time's up - logout
        setIsIdle(true);
        setShowWarning(false);
        logout();
      } else if (timeSinceActivity >= WARNING_TIME) {
        // Show warning
        setShowWarning(true);
        setRemainingTime(IDLE_TIMEOUT - timeSinceActivity);
      } else {
        setShowWarning(false);
        setIsIdle(false);
      }
    };

    // Check every second when warning is shown, every 10 seconds otherwise
    const interval = setInterval(checkIdle, showWarning ? 1000 : 10000);
    checkIdle(); // Check immediately

    return () => clearInterval(interval);
  }, [isAuthenticated, lastActivity, showWarning, logout]);

  return (
    <IdleTimeoutContext.Provider
      value={{
        isIdle,
        showWarning,
        remainingTime,
        resetTimer,
      }}
    >
      {children}
    </IdleTimeoutContext.Provider>
  );
}

export function useIdleTimeout() {
  const context = useContext(IdleTimeoutContext);
  if (context === undefined) {
    throw new Error(
      "useIdleTimeout must be used within an IdleTimeoutProvider",
    );
  }
  return context;
}
