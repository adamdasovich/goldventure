"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useAuth } from "@/contexts/AuthContext";
import { useEditorChat } from "@/hooks/useEditorChat";

/**
 * "Message the Editor" — a floating, live conversation with a real person.
 *
 * The homepage already has an AI assistant in the hero, so this one works
 * hard to say what it *isn't*: every label points at a human editor, and the
 * panel opens with a line making the distinction explicit. Anything vaguer
 * ("Chat", "Help") would just read as a second robot.
 *
 * The socket only opens once the panel has been opened at least once —
 * mounting this on the homepage shouldn't cost every visitor a WebSocket.
 */

/**
 * Anything on the page can open the panel by dispatching this event — the
 * platform map's "Message the Editor" card does. A window event rather than a
 * context because the widget is mounted per page, not in the layout, and a
 * card on a page without the widget should simply do nothing.
 */
export const ASK_EDITOR_OPEN_EVENT = "ask-editor:open";

export function openAskEditor() {
  if (typeof window === "undefined") return;
  window.dispatchEvent(new Event(ASK_EDITOR_OPEN_EVENT));
}

interface AskEditorWidgetProps {
  /** Opens the site's login modal — the widget needs a signed-in user so a
   *  reply has somewhere to go. */
  onSignInClick?: () => void;
}

/**
 * A page marks the blocks the launcher must never sit on — controls a reader
 * stops at, such as the homepage hero, the platform map, a footer — with
 * `data-editor-launcher-avoid`. The launcher hides while its
 * box, grown by AVOID_CLEARANCE_PX, meets one, at any width and any scroll
 * position, and comes back once the block has moved clear. A fixed scroll
 * threshold could not do this: at 64px it put the launcher on the hero's
 * label, a question chip or the news pill at 320x568, 375x667 and 360x740,
 * and never hid it on a phone held sideways. Content in between is not
 * marked; it passes under the launcher as under any floating button.
 */
const AVOID_SELECTOR = "[data-editor-launcher-avoid]";
const AVOID_CLEARANCE_PX = 16;

function formatTime(iso: string) {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  });
}

export default function AskEditorWidget({
  onSignInClick,
}: AskEditorWidgetProps) {
  const { isAuthenticated, accessToken } = useAuth();
  const [isOpen, setIsOpen] = useState(false);
  /* Latched: once opened, keep the socket alive while the page lives so a
     reply still arrives (and badges the launcher) after the panel is shut. */
  const [hasOpened, setHasOpened] = useState(false);
  /* Nothing marked is under the launcher. Starts false so the server render
     and first paint never put it on the hero; the first check runs on mount. */
  const [clear, setClear] = useState(false);
  const [launcherFocused, setLauncherFocused] = useState(false);
  const [draft, setDraft] = useState("");
  const [error, setError] = useState<string | null>(null);

  const transcriptRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const launcherRef = useRef<HTMLButtonElement>(null);
  const closeRef = useRef<HTMLButtonElement>(null);
  const signInRef = useRef<HTMLButtonElement>(null);
  // Where focus was when the panel opened, and whether closing returns it.
  const returnFocusRef = useRef<HTMLElement | null>(null);
  const restoreFocusRef = useRef(false);
  const typingStopRef = useRef<ReturnType<typeof setTimeout> | undefined>(
    undefined,
  );

  const {
    isConnected,
    hasLoaded,
    messages,
    thread,
    peerTyping,
    sendMessage,
    markRead,
    setTyping,
  } = useEditorChat({
    token: isAuthenticated ? accessToken : null,
    enabled: hasOpened,
    onError: setError,
  });

  const unread = thread?.unread_for_user ?? 0;

  const open = useCallback(() => {
    const active = document.activeElement;
    returnFocusRef.current =
      active instanceof HTMLElement && active !== document.body ? active : null;
    setHasOpened(true);
    setIsOpen(true);
    setError(null);
  }, []);

  /* restoreFocus false when something else takes focus straight away: the
     sign-in button hands over to the login modal. */
  const close = useCallback((restoreFocus = true) => {
    restoreFocusRef.current = restoreFocus;
    setIsOpen(false);
  }, []);

  // Scroll the transcript as it grows, and again when the panel reopens.
  useEffect(() => {
    if (!isOpen) return;
    const el = transcriptRef.current;
    if (el) el.scrollTo({ top: el.scrollHeight, behavior: "smooth" });
  }, [messages, isOpen, peerTyping]);

  // Reading the panel clears the badge.
  useEffect(() => {
    if (isOpen && isConnected && unread > 0) markRead();
  }, [isOpen, isConnected, unread, markRead]);

  /* Opening moves focus into the panel: the composer, or for a signed-out
     reader (no composer) the sign-in button. Opening unmounts the launcher,
     so without this focus fell to <body>. Closing returns it to where it was,
     or to the remounted launcher when that was the launcher itself. */
  useEffect(() => {
    if (isOpen) {
      (inputRef.current ?? signInRef.current ?? closeRef.current)?.focus();
      return;
    }
    if (!restoreFocusRef.current) return;
    restoreFocusRef.current = false;
    const back = returnFocusRef.current;
    returnFocusRef.current = null;
    (back?.isConnected ? back : launcherRef.current)?.focus();
  }, [isOpen]);

  // Escape closes the panel, matching the site's other overlays.
  useEffect(() => {
    if (!isOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") close();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [isOpen, close]);

  // Opened from elsewhere on the page (the platform map card).
  useEffect(() => {
    window.addEventListener(ASK_EDITOR_OPEN_EVENT, open);
    return () => window.removeEventListener(ASK_EDITOR_OPEN_EVENT, open);
  }, [open]);

  /* Re-checked on scroll, on resize (a phone turned sideways) and whenever
     the page's height changes (images, the Core Shack card arriving), once
     per frame. The hidden launcher keeps its box (visibility, not display),
     so the check measures where it actually sits, safe-area inset included. */
  useEffect(() => {
    if (isOpen) return;
    let frame = 0;
    const check = () => {
      frame = 0;
      const launcher = launcherRef.current;
      if (!launcher) return;
      const l = launcher.getBoundingClientRect();
      const top = l.top - AVOID_CLEARANCE_PX;
      const left = l.left - AVOID_CLEARANCE_PX;
      const hit = Array.from(document.querySelectorAll(AVOID_SELECTOR)).some(
        (el) => {
          const r = el.getBoundingClientRect();
          return (
            r.bottom > top &&
            r.top < l.bottom &&
            r.right > left &&
            r.left < l.right
          );
        },
      );
      setClear(!hit);
    };
    const schedule = () => {
      if (!frame) frame = requestAnimationFrame(check);
    };
    check();
    window.addEventListener("scroll", schedule, { passive: true });
    window.addEventListener("resize", schedule);
    const resize = new ResizeObserver(schedule);
    resize.observe(document.body);
    return () => {
      window.removeEventListener("scroll", schedule);
      window.removeEventListener("resize", schedule);
      resize.disconnect();
      if (frame) cancelAnimationFrame(frame);
    };
  }, [isOpen]);

  /* Once the panel has been used the launcher stays, since it carries the
     reply badge; while it has focus it stays too, so keyboard focus is
     never left on an invisible control. */
  const launcherVisible = hasOpened || clear || launcherFocused;

  const handleSend = useCallback(() => {
    const body = draft.trim();
    if (!body) return;
    if (!sendMessage(body)) {
      setError("Not connected right now — hold on a moment and try again.");
      return;
    }
    setDraft("");
    setError(null);
    setTyping(false);
  }, [draft, sendMessage, setTyping]);

  const handleDraftChange = useCallback(
    (value: string) => {
      setDraft(value);
      setTyping(true);
      if (typingStopRef.current) clearTimeout(typingStopRef.current);
      typingStopRef.current = setTimeout(() => setTyping(false), 2500);
    },
    [setTyping],
  );

  useEffect(
    () => () => {
      if (typingStopRef.current) clearTimeout(typingStopRef.current);
    },
    [],
  );

  const statusLabel = useMemo(() => {
    if (!isAuthenticated) return "Sign in to ask";
    if (!hasOpened) return "";
    return isConnected ? "Connected" : "Reconnecting…";
  }, [isAuthenticated, hasOpened, isConnected]);

  return (
    <>
      {/* ─── Launcher ───────────────────────────────────────────────────
          Bottom-right, above the mobile safe area; hidden while it would sit
          on a block marked data-editor-launcher-avoid (see AVOID_SELECTOR).
          On a phone the global WatchEmailPrompt toast shares this edge and
          sits above it (z-50) until answered. */}
      {!isOpen && (
        <button
          ref={launcherRef}
          type="button"
          onClick={open}
          onFocus={() => setLauncherFocused(true)}
          onBlur={() => setLauncherFocused(false)}
          aria-label="Message the editor a question about this site"
          className={`group fixed z-40 right-4 bottom-[calc(1rem+env(safe-area-inset-bottom))] sm:right-6 sm:bottom-6
                     flex items-center gap-2.5 rounded-full border border-gold-500/50 bg-slate-900/95
                     px-4 py-3 min-h-12 shadow-xl shadow-black/40 backdrop-blur
                     transition-[color,background-color,border-color,opacity,visibility] duration-200 hover:border-gold-500 hover:bg-slate-800
                     ${launcherVisible ? "visible opacity-100" : "invisible opacity-0"}`}
        >
          <span className="relative flex h-6 w-6 shrink-0 items-center justify-center">
            <svg
              className="h-6 w-6 text-gold-400"
              fill="none"
              stroke="currentColor"
              viewBox="0 0 24 24"
              aria-hidden="true"
            >
              <path
                strokeLinecap="round"
                strokeLinejoin="round"
                strokeWidth={1.8}
                d="M11 5H6a2 2 0 00-2 2v11a2 2 0 002 2h11a2 2 0 002-2v-5m-1.414-9.414a2 2 0 112.828 2.828L11.828 15H9v-2.828l8.586-8.586z"
              />
            </svg>
            {unread > 0 && (
              <span
                className="absolute -right-1.5 -top-1.5 flex h-4 min-w-4 items-center justify-center
                           rounded-full bg-gold-500 px-1 text-[10px] font-bold text-slate-900"
                aria-hidden="true"
              >
                {unread > 9 ? "9+" : unread}
              </span>
            )}
          </span>
          <span className="text-sm font-semibold text-slate-100 group-hover:text-white">
            Message the Editor
          </span>
        </button>
      )}

      {/* ─── Panel ──────────────────────────────────────────────────────── */}
      {isOpen && (
        <div
          role="dialog"
          aria-modal="false"
          aria-labelledby="ask-editor-title"
          className="fixed z-50 inset-x-3 bottom-[calc(0.75rem+env(safe-area-inset-bottom))]
                     sm:inset-x-auto sm:right-6 sm:bottom-6 sm:w-[26rem]
                     flex max-h-[min(32rem,calc(100dvh-2rem))] flex-col overflow-hidden
                     rounded-xl border border-gold-500/40 bg-slate-900 shadow-2xl shadow-black/60"
        >
          {/* Header */}
          <div className="flex items-start gap-3 border-b border-slate-700 bg-slate-800/60 px-4 py-3">
            <div className="min-w-0 flex-1">
              <h2
                id="ask-editor-title"
                className="flex items-center gap-2 text-base font-bold text-gold-400"
              >
                Message the Editor
                {statusLabel && (
                  <span className="flex items-center gap-1.5 text-[11px] font-medium text-slate-400">
                    <span
                      className={`h-1.5 w-1.5 rounded-full ${
                        isConnected ? "bg-emerald-400" : "bg-slate-500"
                      }`}
                      aria-hidden="true"
                    />
                    {statusLabel}
                  </span>
                )}
              </h2>
              <p className="mt-0.5 text-xs leading-snug text-slate-400">
                A real person — the site&apos;s editor and developer. Not
                Socrates.
              </p>
            </div>
            <button
              ref={closeRef}
              type="button"
              onClick={() => close()}
              aria-label="Close Message the Editor"
              className="-mr-2 -mt-1 rounded-lg p-2 text-slate-400 transition-colors hover:bg-slate-700/60 hover:text-slate-200"
            >
              <svg
                className="h-5 w-5"
                fill="none"
                stroke="currentColor"
                viewBox="0 0 24 24"
                aria-hidden="true"
              >
                <path
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  strokeWidth={2}
                  d="M6 18L18 6M6 6l12 12"
                />
              </svg>
            </button>
          </div>

          {/* Signed out — the editor needs an account to reply into. */}
          {!isAuthenticated ? (
            <div className="flex flex-1 flex-col items-center justify-center gap-3 px-6 py-10 text-center">
              <p className="text-sm text-slate-300">
                Sign in and your question goes straight to the editor. Replies
                land right here.
              </p>
              <button
                ref={signInRef}
                type="button"
                onClick={() => {
                  close(false);
                  onSignInClick?.();
                }}
                className="rounded-lg bg-gold-500 px-5 py-2.5 min-h-11 text-sm font-semibold text-slate-900 transition-colors hover:bg-gold-400"
              >
                Sign in to ask
              </button>
            </div>
          ) : (
            <>
              {/* Transcript */}
              <div
                ref={transcriptRef}
                className="flex-1 space-y-3 overflow-y-auto px-4 py-4"
              >
                {!hasLoaded ? (
                  <p className="py-8 text-center text-sm text-slate-500">
                    Loading your conversation…
                  </p>
                ) : messages.length === 0 ? (
                  <div className="space-y-3 py-4">
                    <p className="text-sm text-slate-300">
                      Ask anything about the site — where a number comes from,
                      why a company is missing, a bug you hit, or a feature
                      you&apos;d like.
                    </p>
                    <p className="text-xs text-slate-500">
                      One person answers these, so it may take a little while.
                      Your reply appears here and you&apos;ll see a badge on the
                      button.
                    </p>
                  </div>
                ) : (
                  messages.map((m) => (
                    <div
                      key={m.id}
                      className={`flex ${m.is_from_editor ? "justify-start" : "justify-end"}`}
                    >
                      <div
                        className={`max-w-[85%] rounded-xl px-3 py-2 ${
                          m.is_from_editor
                            ? "bg-slate-800 text-slate-200"
                            : "bg-gold-500/15 text-slate-100"
                        }`}
                      >
                        <div className="mb-0.5 flex items-baseline gap-2">
                          <span
                            className={`text-[11px] font-semibold ${
                              m.is_from_editor
                                ? "text-gold-400"
                                : "text-slate-400"
                            }`}
                          >
                            {m.is_from_editor ? "Editor" : "You"}
                          </span>
                          <span className="text-[10px] text-slate-500">
                            {formatTime(m.created_at)}
                          </span>
                        </div>
                        <p className="whitespace-pre-wrap break-words text-sm leading-relaxed">
                          {m.content}
                        </p>
                      </div>
                    </div>
                  ))
                )}

                {peerTyping !== null && (
                  <p className="text-xs italic text-slate-500">
                    The editor is typing…
                  </p>
                )}
              </div>

              {error && (
                <p className="border-t border-red-500/30 bg-red-500/10 px-4 py-2 text-xs text-red-300">
                  {error}
                </p>
              )}

              {/* Composer */}
              <div className="border-t border-slate-700 bg-slate-800/40 p-3">
                <div className="flex items-end gap-2">
                  <textarea
                    ref={inputRef}
                    value={draft}
                    onChange={(e) => handleDraftChange(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter" && !e.shiftKey) {
                        e.preventDefault();
                        handleSend();
                      }
                    }}
                    rows={2}
                    maxLength={5000}
                    aria-label="Your question for the editor"
                    placeholder="Message the editor a question…"
                    className="min-h-11 flex-1 resize-none rounded-lg border border-slate-600 bg-slate-900 px-3 py-2
                               text-sm text-slate-100 placeholder-slate-500 outline-none
                               focus:border-gold-500/70 focus:ring-1 focus:ring-gold-500/40"
                  />
                  <button
                    type="button"
                    onClick={handleSend}
                    disabled={!draft.trim() || !isConnected}
                    className="shrink-0 rounded-lg bg-gold-500 px-4 py-2.5 min-h-11 text-sm font-semibold text-slate-900
                               transition-colors hover:bg-gold-400 disabled:cursor-not-allowed disabled:opacity-40"
                  >
                    Send
                  </button>
                </div>
                <p className="mt-1.5 text-[11px] text-slate-500">
                  Enter to send · Shift+Enter for a new line
                </p>
              </div>
            </>
          )}
        </div>
      )}
    </>
  );
}
