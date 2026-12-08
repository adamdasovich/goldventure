"use client";

import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
} from "react";
import { useAuth } from "@/contexts/AuthContext";
import { sendChatMessage } from "@/lib/chatStream";
import {
  applyUsage,
  cancelReminder as cancelQuotaReminder,
  clearKept,
  getQuotaState,
  getServerQuotaState,
  keepQuestion,
  loadQuota,
  registerUnlimitedInterest,
  requestReminder as requestQuotaReminder,
  setSaturdayEmail,
  subscribeQuota,
} from "@/lib/quota";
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
    user,
  } = useAuth();
  const userId = user?.id ?? null;
  const [messages, setMessages] = useState<SocratesMessage[]>([]);
  const [input, setInput] = useState("");
  const [isLoading, setIsLoading] = useState(false);
  /* Today's count, the same for every surface of the page (lib/quota.ts):
     asked for when a surface mounts with a session, replaced by each answer
     and each refusal, dropped when the server's day turns over. */
  const quotaState = useSyncExternalStore(
    subscribeQuota,
    getQuotaState,
    getServerQuotaState,
  );
  useEffect(() => {
    if (accessToken) void loadQuota();
  }, [accessToken]);
  const limitReached = Boolean(accessToken) && quotaState.capped;
  // The server answered 402: the AI account is out of credit. Holds the
  // composer for this page load; a reload asks again.
  const [paused, setPaused] = useState(false);
  const [streamStatus, setStreamStatus] = useState<string | null>(null);
  const [needsAccount, setNeedsAccount] = useState(false);
  /* Whether the account card follows a question that was kept for after
     sign-up (true) or an expired session, where nothing was kept (false):
     the card only says "your question is saved" when it is. */
  const [questionSaved, setQuestionSaved] = useState(false);
  /* What the count line shows. Until a question has been asked today it is
     the tier's "3 questions a day", as before; from the first one on, the
     server's count, now also after a reload or in another surface. */
  const quota = quotaState.quota;
  const usageRemaining = useMemo(
    () =>
      accessToken && quota && quota.messageLimit > 0 && quota.messagesToday > 0
        ? {
            messages_today: quota.messagesToday,
            message_limit: quota.messageLimit,
          }
        : null,
    [accessToken, quota],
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
      /* No question left today: it is kept for when they are back (the cap
         panel shows it, the reminder email carries it), not sent into a
         refusal. Read from the store, not from this render's copy: a
         launcher can call send in the tick the count arrives. */
      const keep = (
        question: string,
        source: "typed" | "next",
        id = dialogueId,
      ) =>
        // Not the Cross-examine button's fixed message: it is a press on
        // the answer above it, not a question to bring back tomorrow.
        (source === "next" || mode !== "cross_examine") &&
        keepQuestion({
          question,
          source,
          dialogueId: id,
          companyId: activeScope?.companyId ?? null,
          companyName: activeScope?.companyName ?? null,
          userId,
        });
      if (getQuotaState().capped) {
        keep(msg, "typed");
        setInput("");
        trackSocrates("cap_kept", { surface: options.surface });
        return;
      }
      /* The reader is asking again: the question kept from the last cap is
         this one, or was Socrates' proposal and they have moved on. Their
         own kept words stay until used or dismissed. */
      const keptNow = getQuotaState().kept;
      if (keptNow && (keptNow.source === "next" || keptNow.question === msg)) {
        clearKept();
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
          if (outcome.mode === "thesis") {
            // The server read the question as a thesis (Cross-Examine My
            // Thesis): the reader's message is labelled so, and the chip
            // under the answer is his one question back.
            setMessages((prev) =>
              prev.map((m) =>
                m.id === userMessage.id ? { ...m, mode: "thesis" } : m,
              ),
            );
            trackSocrates("thesis_answer", { surface: options.surface });
          }
          applyAssistant({
            content: outcome.text.trimEnd(),
            sources: outcome.sources,
            receipts: outcome.receipts,
            followUp: outcome.followUp,
            toolsCalled: outcome.toolsCalled,
            // Said under the answer only when the server gave the question
            // back (he ran out of room, or wrote nothing).
            counted: outcome.counted ? undefined : false,
            // Companies his tools could not find: the notice under the
            // answer offers one email when the first is added.
            notOnFile: outcome.notOnFile.length ? outcome.notOnFile : undefined,
          });
          if (outcome.givenBack) {
            // The question was given back: `kind` says why (unwritten,
            // not_on_file). Never the question or a company's name.
            trackSocrates("question_returned", {
              surface: options.surface,
              kind: outcome.givenBack,
            });
          }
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
          if (outcome.usageRemaining) {
            applyUsage(outcome.usageRemaining);
            // That was the day's last: the question Socrates would ask next
            // is kept, where the page used to withhold it.
            if (getQuotaState().capped && outcome.followUp) {
              keep(outcome.followUp, "next", outcome.dialogueId ?? dialogueId);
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
        } else if (outcome.limitReached) {
          /* The server refused it: the day's questions were used somewhere
             this page had not heard of (another tab, another device). Not
             an error to show in red with "Try again in a moment", as it was
             until 2026-11-27: the cap panel takes over, and the question is
             kept instead of left on screen unanswered. */
          const limit = dailyLimit > 0 ? dailyLimit : 3;
          applyUsage(
            outcome.usageRemaining ?? {
              messages_today: limit,
              message_limit: limit,
            },
          );
          keep(msg, "typed");
          setMessages((prev) =>
            prev.filter((m) => m.id !== userMessage.id && m.id !== assistantId),
          );
          trackSocrates("cap_refused", { surface: options.surface });
        } else {
          if (outcome.paused) setPaused(true);
          applyAssistant({
            content: outcome.partialText
              ? `${outcome.partialText}\n\n_[Interrupted: ${outcome.message}]_`
              : outcome.message,
            error: !outcome.partialText,
            paused: outcome.paused,
            counted: outcome.counted,
            afterTools: outcome.afterTools,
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
      dailyLimit,
      dialogueId,
      history,
      options.save,
      options.surface,
      refreshAccessToken,
      scope,
      userId,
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
          receipts: t.receipts,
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
        publish_requested: d.publish_requested,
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

  /* ── The reader at the cap (lib/capCopy.ts, lib/quota.ts) ── */

  /* The question kept for this reader, where this surface can use it: any
     account's own on the page and in the pop-up; in a company's dock only
     one that was kept under that company. */
  const fixedCompanyId =
    options.scope !== undefined
      ? (options.scope?.companyId ?? null)
      : undefined;
  const keptQuestion = useMemo(() => {
    const k = quotaState.kept;
    if (!k || !accessToken) return null;
    if (k.userId != null && userId != null && k.userId !== userId) return null;
    if (
      fixedCompanyId !== undefined &&
      (k.companyId ?? null) !== fixedCompanyId
    ) {
      return null;
    }
    return k;
  }, [quotaState.kept, accessToken, userId, fixedCompanyId]);

  /** Put the kept question in the box, in the conversation it belongs to:
   *  a follow-up means nothing outside it. Never sends. */
  const takeKept = useCallback(async () => {
    const k = getQuotaState().kept;
    if (!k) return;
    if (k.dialogueId && k.dialogueId !== dialogueId) {
      try {
        await loadDialogue(k.dialogueId);
      } catch {
        /* deleted since: the question alone */
      }
    } else if (!k.dialogueId && k.companyId && options.scope === undefined) {
      setOwnScope({
        companyId: k.companyId,
        companyName: k.companyName || "this company",
      });
    }
    setInput(k.question);
    trackSocrates("kept_use", { surface: options.surface });
  }, [dialogueId, loadDialogue, options.scope, options.surface]);

  /** "Email me when I can ask again": one email the morning the questions
   *  are back, with the kept question. Rejects when the server refuses. */
  const requestReminder = useCallback(async () => {
    await requestQuotaReminder({
      dialogueId,
      companyId: scope?.companyId ?? null,
    });
    trackSocrates("cap_reminder", { surface: options.surface });
  }, [dialogueId, scope, options.surface]);

  const cancelReminder = useCallback(async () => {
    await cancelQuotaReminder();
    trackSocrates("cap_reminder_cancel", { surface: options.surface });
  }, [options.surface]);

  /** "Tell me when unlimited questions are available" on the cap panel:
   *  the demand count the paid tier waits on. Rejects on failure. */
  const askForUnlimited = useCallback(async () => {
    await registerUnlimitedInterest();
    trackSocrates("cap_upgrade_interest", { surface: options.surface });
  }, [options.surface]);

  /* What "Ask this every Saturday" asks again: the conversation's first
     question (core/tasks_socrates.first_question), named on the button so
     the reader knows which. */
  const firstQuestion = useMemo(
    () =>
      messages.find((m) => m.role === "user" && m.mode !== "cross_examine")
        ?.content ?? null,
    [messages],
  );

  /** The cap screen's one tap: the weekly re-ask of this conversation's
   *  first question and the Saturday email it is mailed in, together (the
   *  button says the answer comes by email). Off leaves the email as it
   *  is. Rejects with the server's reason (three Saturday questions). */
  const setSaturday = useCallback(
    async (on: boolean) => {
      if (!dialogueId) return;
      const id = dialogueId;
      const d = await socratesAPI.updateDialogue(
        id,
        on
          ? { recurring_weekly: true, saturday_email: true }
          : { recurring_weekly: false },
      );
      setDialogueMeta((m) =>
        m && m.id === id
          ? { ...m, recurring_weekly: d.recurring_weekly === true }
          : m,
      );
      if (typeof d.saturday_email === "boolean") {
        setSaturdayEmail(d.saturday_email);
      }
      setDialoguesVersion((v) => v + 1);
      // Since 2026-11-27 (item 17) the same tap sits under every latest
      // answer, not only at the cap: `at_cap` tells the two apart.
      trackSocrates("cap_saturday", {
        surface: options.surface,
        on: on ? 1 : 0,
        at_cap: limitReached ? 1 : 0,
      });
    },
    [dialogueId, options.surface, limitReached],
  );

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
    /** When today's count turns over, on this device's clock (ms since the
     *  epoch), if known: what a countdown runs to. */
    resetsAt: quota?.resetsAt ?? null,
    /** That moment as the server names it, for the reader's local time. */
    resetsClock: quota?.resetsClock ?? quota?.resetsAt ?? null,
    /** The daily limit the count is measured against, from the server's
     *  count when it has arrived, else the tier's. */
    capLimit: quota && quota.messageLimit > 0 ? quota.messageLimit : dailyLimit,
    keptQuestion,
    takeKept,
    dismissKept: clearKept,
    reminder: accessToken ? quotaState.reminder : null,
    requestReminder,
    cancelReminder,
    unlimitedInterest: accessToken ? quotaState.unlimitedInterest : false,
    askForUnlimited,
    firstQuestion,
    setSaturday,
    /** Whether the reader's Saturday email is on; null until known. */
    saturdayEmail: quotaState.saturdayEmail,
  };
}

export type SocratesChat = ReturnType<typeof useSocrates>;
