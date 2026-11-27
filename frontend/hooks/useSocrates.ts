"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useAuth } from "@/contexts/AuthContext";
import { sendChatMessage, type UsageRemaining } from "@/lib/chatStream";
import {
  socratesAPI,
  type SocratesCompanyBrief,
  type SocratesDialogueBrief,
} from "@/lib/api";
import { SIGNUP_OFFER_FALLBACK, type SignupOffer } from "@/lib/signupOffer";
import { loadSignupOffer, peekSignupOffer } from "@/lib/accountCardData";
import type { ChatMessage, ChatMode } from "@/types/api";
import {
  CROSS_EXAMINE_MESSAGE,
  SOCRATES_ANSWERED_EVENT,
  mergeSources,
  type SocratesMessage,
  type SocratesSource,
} from "@/lib/socrates";
import { trackSocrates } from "@/lib/analytics";
import { savePendingAction, takePendingAction } from "@/lib/pendingAction";

export interface SocratesScope {
  companyId: number;
  companyName: string;
}

export interface UseSocratesOptions {
  /** Fixed company scope (the company page's dock). Changeable otherwise. */
  scope?: SocratesScope | null;
  /** Where this instance lives, for analytics. */
  surface: "page" | "modal" | "dock" | "embed";
  /** false = keep nothing server-side (the turns still render). */
  save?: boolean;
  /** Called just before a question kept through sign-up is sent here, so a
   *  closed surface (the company dock) can open itself to show it. */
  onReplay?: () => void;
}

let nextId = 1;
const mid = () => `m${Date.now().toString(36)}${(nextId++).toString(36)}`;

/** Local calendar day, for the daily-limit reset. The server is the
 *  authority — a send that is still over quota is refused with
 *  limit_reached and sets the flag again. */
const dayKey = () => new Date().toDateString();

/**
 * One conversation with Socrates: the messages, the sources they drew on,
 * the follow-up chip, the saved dialogue they belong to, and the limits.
 *
 * Shared by the /ask-socrates page, the site-wide modal and the company
 * dock so the three cannot drift: same send policy (lib/chatStream), same
 * sign-in gate, same quota handling.
 */
export function useSocrates(options: UseSocratesOptions) {
  const {
    accessToken,
    subscription,
    refreshAccessToken,
    isLoading: authLoading,
  } = useAuth();
  const [messages, setMessages] = useState<SocratesMessage[]>([]);
  const [input, setInput] = useState("");
  const [isLoading, setIsLoading] = useState(false);
  const [limitReached, setLimitReached] = useState(false);
  // The server answered 402: the AI account is out of credit. Holds the
  // composer like limitReached, for this page load; a reload asks again.
  const [paused, setPaused] = useState(false);
  const [streamStatus, setStreamStatus] = useState<string | null>(null);
  const [needsAccount, setNeedsAccount] = useState(false);
  /* Whether the account card follows a question that was kept for after
     sign-up (true) or an expired session, where nothing was kept (false):
     the card only says "your question is saved" when it is. */
  const [questionSaved, setQuestionSaved] = useState(false);
  const [usageRemaining, setUsageRemaining] = useState<UsageRemaining | null>(
    null,
  );
  const [dialogueId, setDialogueId] = useState<number | null>(null);
  /* The active dialogue's flags (Agora listing, published slug), from the
     answer itself, so the page never refetches the transcript to read them. */
  const [dialogueMeta, setDialogueMeta] =
    useState<SocratesDialogueBrief | null>(null);
  /* The user's own @company choice, used by unscoped surfaces; a fixed
     scope (the company page's dock) follows the prop instead, so the
     company page can change company under the same hook. */
  const [ownScope, setOwnScope] = useState<SocratesScope | null>(
    options.scope ?? null,
  );
  const scope = options.scope !== undefined ? options.scope : ownScope;
  /* Sources that arrive mid-stream, before the answer has a message to
     hang them on. Folded into the assistant message on completion. */
  const [liveSources, setLiveSources] = useState<SocratesSource[]>([]);
  /* From the page load's copy when it has already arrived (the pop-up asks
     for it at the click that opens it, lib/accountCardData.ts), so the
     account card draws with its real offer line the first time. */
  const [offer, setOffer] = useState<SignupOffer>(
    () => peekSignupOffer() ?? SIGNUP_OFFER_FALLBACK,
  );
  /* Bumped whenever a dialogue is created or deleted so a rail can refetch. */
  const [dialoguesVersion, setDialoguesVersion] = useState(0);

  // Fetched rather than hardcoded so the prompt cannot promise a trial that
  // WELCOME_FREE_MONTH_ENABLED has since turned off.
  useEffect(() => {
    let cancelled = false;
    loadSignupOffer().then((o) => {
      if (!cancelled) setOffer(o);
    });
    return () => {
      cancelled = true;
    };
  }, []);

  const tier = subscription?.effective_tier || "explorer";
  const dailyLimit = subscription?.features?.daily_chat_limit ?? 3;

  const history = useCallback(
    (upTo: SocratesMessage[]): ChatMessage[] =>
      upTo
        .filter((m) => !m.error && m.content.trim())
        .map((m) => ({ role: m.role, content: m.content })),
    [],
  );

  const messagesRef = useRef(messages);
  useEffect(() => {
    messagesRef.current = messages;
  }, [messages]);

  // A send in flight. `isLoading` is state and so stale inside a callback
  // created before it was set: two clicks in the same tick both passed the
  // guard and created two dialogues.
  const sendingRef = useRef(false);
  // The in-flight request; aborted by a new send, a reset and unmount.
  const abortRef = useRef<AbortController | null>(null);
  // The day the quota flag was set, so a tab left open resets at midnight.
  const limitDayRef = useRef<string | null>(null);

  useEffect(() => {
    return () => {
      abortRef.current?.abort();
      abortRef.current = null;
    };
  }, []);

  const send = useCallback(
    async (
      text: string,
      mode: ChatMode = "",
      /** A scope to use instead of the current one: a replayed question
       *  sets its company in the same tick, before state has caught up. */
      scopeOverride?: SocratesScope | null,
    ) => {
      const msg = text.trim();
      if (!msg || sendingRef.current) return;
      const activeScope = scopeOverride !== undefined ? scopeOverride : scope;

      if (!accessToken) {
        // Keep their question on screen — it is the reason they are here,
        // and seeing it sit there unanswered is what makes the ask land.
        setMessages((prev) => [
          ...prev,
          { id: mid(), role: "user", content: msg },
        ]);
        setNeedsAccount(true);
        setQuestionSaved(true);
        setInput("");
        // Registration and sign-in end in a full reload, which used to
        // wipe this question; it is kept and sent once they are signed in
        // (the replay effect below, or AssistantProvider for the modal).
        savePendingAction({
          kind: "socrates",
          question: msg,
          surface: options.surface,
          companyId: activeScope?.companyId,
          companyName: activeScope?.companyName,
        });
        trackSocrates("signin_prompt", {
          surface: options.surface,
          scoped: activeScope ? 1 : 0,
        });
        return;
      }
      if (limitReached) {
        if (limitDayRef.current === dayKey()) return;
        // A new day: let the server decide again.
        limitDayRef.current = null;
        setLimitReached(false);
      }

      sendingRef.current = true;
      abortRef.current?.abort();
      const controller = new AbortController();
      abortRef.current = controller;

      setInput("");
      setIsLoading(true);
      setLiveSources([]);
      trackSocrates(mode === "cross_examine" ? "cross_examine" : "question", {
        surface: options.surface,
        scoped: activeScope ? 1 : 0,
      });

      // The history is read from the ref; the list itself is only ever
      // updated functionally, so nothing a concurrent update added is lost.
      const before = messagesRef.current;
      const userMessage: SocratesMessage = {
        id: mid(),
        role: "user",
        content: msg,
        mode,
      };
      const assistantId = mid();
      setMessages((prev) => [...prev, userMessage]);

      const applyAssistant = (patch: Partial<SocratesMessage>) =>
        setMessages((prev) => {
          const idx = prev.findIndex((m) => m.id === assistantId);
          const base: SocratesMessage =
            idx === -1
              ? { id: assistantId, role: "assistant", content: "" }
              : prev[idx];
          const next = { ...base, ...patch };
          if (idx === -1) return [...prev, next];
          const copy = prev.slice();
          copy[idx] = next;
          return copy;
        });

      try {
        const outcome = await sendChatMessage({
          message: msg,
          history: history(before),
          accessToken,
          refreshAccessToken,
          companyId: activeScope?.companyId,
          mode,
          dialogueId,
          save: options.save !== false,
          signal: controller.signal,
          onStatus: setStreamStatus,
          onText: (fullText) => applyAssistant({ content: fullText }),
          onSources: (items) =>
            setLiveSources((prev) => mergeSources([prev, items])),
        });

        if (outcome.kind === "answer") {
          applyAssistant({
            content: outcome.text.trimEnd(),
            sources: outcome.sources,
            followUp: outcome.followUp,
            toolsCalled: outcome.toolsCalled,
          });
          if (outcome.firstQuestion) {
            // Once per account, decided by the server: the account has
            // now tried Socrates.
            trackSocrates("first_question", { surface: options.surface });
          }
          if (outcome.dialogue) setDialogueMeta(outcome.dialogue);
          if (outcome.dialogueId) {
            // The account now has a dialogue: the dashboard's "Start
            // here", if it is on this page, ticks its Socrates step.
            window.dispatchEvent(new Event(SOCRATES_ANSWERED_EVENT));
          }
          if (outcome.dialogueId && outcome.dialogueId !== dialogueId) {
            // A new dialogue: the rail needs its row. Later answers only
            // touch updated_at, which the rail does not need live.
            setDialogueId(outcome.dialogueId);
            setDialoguesVersion((v) => v + 1);
          }
          const remaining = outcome.usageRemaining;
          if (remaining) {
            setUsageRemaining(remaining);
            if (
              remaining.message_limit > 0 &&
              remaining.messages_today >= remaining.message_limit
            ) {
              limitDayRef.current = dayKey();
              setLimitReached(true);
            } else {
              limitDayRef.current = null;
              setLimitReached(false);
            }
          }
        } else if (outcome.kind === "aborted") {
          // Not an error: keep whatever streamed, drop an empty placeholder.
          if (outcome.partialText) {
            applyAssistant({ content: outcome.partialText.trimEnd() });
          } else {
            setMessages((prev) => prev.filter((m) => m.id !== assistantId));
          }
        } else if (outcome.kind === "session-expired") {
          // refreshAccessToken() has already logged the user out (and is
          // redirecting), but leave a readable trace in case the navigation
          // is interrupted.
          applyAssistant({
            content: "Your session has expired — please sign in again.",
            error: true,
          });
          setQuestionSaved(false);
          setNeedsAccount(true);
        } else {
          if (outcome.limitReached) {
            limitDayRef.current = dayKey();
            setLimitReached(true);
          }
          if (outcome.paused) setPaused(true);
          applyAssistant({
            content: outcome.partialText
              ? `${outcome.partialText}\n\n_[Interrupted: ${outcome.message}]_`
              : outcome.message,
            error: !outcome.partialText,
            paused: outcome.paused,
          });
        }
      } finally {
        // A later send (or a reset) may own the hook's loading state now.
        if (abortRef.current === controller) {
          abortRef.current = null;
          sendingRef.current = false;
          setIsLoading(false);
          setStreamStatus(null);
          setLiveSources([]);
        }
      }
    },
    [
      accessToken,
      dialogueId,
      history,
      limitReached,
      options.save,
      options.surface,
      refreshAccessToken,
      scope,
    ],
  );

  const crossExamine = useCallback(
    () => send(CROSS_EXAMINE_MESSAGE, "cross_examine"),
    [send],
  );

  /* A question the account wall interrupted, sent once the visitor is
     signed in, by the same kind of surface that held it: the page on any
     visit to it, the NI 43-101 embed on the same page, a company's dock
     for the same company. The modal is replayed by AssistantProvider,
     which has to open it first. The visitor pressed Ask, so this sends;
     it counts against the daily cap like any question. */
  const replayed = useRef(false);
  useEffect(() => {
    if (replayed.current || !accessToken || options.surface === "modal") return;
    replayed.current = true;
    const fixedCompany = options.scope?.companyId;
    const action = takePendingAction(
      (a) =>
        a.kind === "socrates" &&
        a.surface === options.surface &&
        (options.surface === "page" || a.path === window.location.pathname) &&
        (options.surface !== "dock" || a.companyId === fixedCompany),
    );
    if (!action || action.kind !== "socrates") return;
    let replayScope: SocratesScope | null | undefined;
    if (options.scope === undefined && action.companyId) {
      replayScope = {
        companyId: action.companyId,
        companyName: action.companyName || "this company",
      };
      // eslint-disable-next-line react-hooks/set-state-in-effect -- the session appears after mount (restored from storage); the scope shows the chip for the replayed question
      setOwnScope(replayScope);
    }
    options.onReplay?.();
    trackSocrates("pending_sent", { surface: options.surface });
    void send(action.question, "", replayScope);
    // Once, when the session appears; the ref is the control.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [accessToken]);

  const reset = useCallback(() => {
    // A stream still running would re-add its message to the emptied list.
    abortRef.current?.abort();
    abortRef.current = null;
    sendingRef.current = false;
    setIsLoading(false);
    setStreamStatus(null);
    setMessages([]);
    setDialogueId(null);
    setDialogueMeta(null);
    setNeedsAccount(false);
    setLiveSources([]);
    setInput("");
    if (options.scope === undefined) setOwnScope(null);
  }, [options.scope]);

  /** Load a saved dialogue into the conversation. */
  const loadDialogue = useCallback(
    async (id: number) => {
      const d = await socratesAPI.getDialogue(id);
      setMessages(
        d.turns.map((t) => ({
          id: `t${t.id}`,
          role: t.role,
          content: t.content,
          mode: (t.mode as SocratesMessage["mode"]) || "",
          sources: t.sources,
          followUp: t.follow_up,
          toolsCalled: t.tools_called,
        })),
      );
      setDialogueId(d.id);
      setDialogueMeta({
        id: d.id,
        title: d.title,
        listed_in_agora: d.listed_in_agora,
        publish_consent: d.publish_consent,
        is_public: d.is_public,
        public_slug: d.public_slug,
        recurring_weekly: d.recurring_weekly,
      });
      setNeedsAccount(false);
      if (options.scope === undefined) {
        setOwnScope(
          d.company
            ? { companyId: d.company.id, companyName: d.company.name }
            : null,
        );
      }
      trackSocrates("dialogue_open", { surface: options.surface });
      return d;
    },
    [options.scope, options.surface],
  );

  const deleteDialogue = useCallback(
    async (id: number) => {
      await socratesAPI.deleteDialogue(id);
      setDialoguesVersion((v) => v + 1);
      if (id === dialogueId) reset();
    },
    [dialogueId, reset],
  );

  /** The rail refetches its list on the next bump (a rename, a publish). */
  const bumpDialogues = useCallback(
    () => setDialoguesVersion((v) => v + 1),
    [],
  );

  const setCompanyScope = useCallback(
    (company: SocratesCompanyBrief | null) => {
      setOwnScope(
        company ? { companyId: company.id, companyName: company.name } : null,
      );
    },
    [],
  );

  /** Every source of the conversation, de-duplicated, newest answer first. */
  const allSources = useMemo(() => {
    const groups: SocratesSource[][] = [];
    for (let i = messages.length - 1; i >= 0; i--) {
      const m = messages[i];
      if (m.role === "assistant" && m.sources?.length) groups.push(m.sources);
    }
    return mergeSources([liveSources, ...groups]);
  }, [messages, liveSources]);

  const lastAssistant = useMemo(() => {
    for (let i = messages.length - 1; i >= 0; i--) {
      if (messages[i].role === "assistant") return messages[i];
    }
    return null;
  }, [messages]);

  return {
    messages,
    input,
    setInput,
    isLoading,
    streamStatus,
    limitReached,
    paused,
    needsAccount,
    questionSaved,
    setNeedsAccount,
    usageRemaining,
    dialogueId,
    dialogueMeta,
    setDialogueMeta,
    dialoguesVersion,
    bumpDialogues,
    scope,
    setCompanyScope,
    scopeLocked: options.scope !== undefined,
    liveSources,
    allSources,
    lastAssistant,
    offer,
    tier,
    dailyLimit,
    isSignedIn: Boolean(accessToken),
    /** The session is still being restored from storage: `isSignedIn` is
     *  false for a member too until this clears. */
    authLoading,
    send,
    crossExamine,
    reset,
    loadDialogue,
    deleteDialogue,
  };
}

export type SocratesChat = ReturnType<typeof useSocrates>;
