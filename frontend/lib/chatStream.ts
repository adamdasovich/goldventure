/**
 * Shared orchestration for every Socrates surface (the /ask-socrates page,
 * the site-wide modal, the company-page dock): stream-first with recovery,
 * in one place so the policy cannot drift between components.
 *
 * Policy:
 * - Stream when signed in; anonymous callers go straight to the blocking
 *   JSON endpoint (the stream endpoints require auth).
 * - A 401 refreshes the token once and retries the stream; a second 401
 *   (or a failed refresh) is a session-expired outcome.
 * - A server-decided rejection or mid-stream error event (ApiError) is
 *   surfaced, never re-posted — the server may already have charged the
 *   message, and re-posting would double-charge and double-run it.
 * - Only a transport-level failure before ANY event arrived (network drop,
 *   proxy trouble — a non-ApiError) falls back to the blocking endpoint. A
 *   status or sources event means the server has started the model, so a
 *   drop after one is an interruption, never a re-post.
 * - An aborted send (modal closed, new question) resolves as "aborted" and
 *   is not an error.
 * - Text callbacks are throttled (~12/s) so a long answer doesn't force a
 *   re-render per SSE chunk.
 * - Sources arrive as their own events while the model is still reading;
 *   the follow-up question and the saved dialogue id ride on the final event.
 */

import { claudeAPI, ApiError } from "@/lib/api";
import type {
  ChatMessage,
  ChatStreamResult,
  SocratesDialogueBrief,
} from "@/lib/api";
import type { ChatMode, SocratesSource } from "@/types/api";
import type { SocratesReceipt } from "@/lib/receipts";

export type UsageRemaining = NonNullable<ChatStreamResult["usage_remaining"]>;

export type ChatOutcome =
  | {
      kind: "answer";
      text: string;
      usageRemaining?: UsageRemaining;
      followUp: string | null;
      sources: SocratesSource[];
      /** Markers in the answer's text (lib/receipts.ts). */
      receipts: SocratesReceipt[];
      toolsCalled: string[];
      dialogueId: number | null;
      dialogue: SocratesDialogueBrief | null;
      /** The server marked this answer as the account's first ever. */
      firstQuestion: boolean;
      /** False when the server gave the question back (an answer that was
       *  never written, or whose only finding was a company not on file).
       *  True when it did not say. */
      counted: boolean;
      /** Why it was given back ("unwritten", "not_on_file"); "" when it
       *  counted or the server did not say. */
      givenBack: string;
      /** "thesis" when the server answered the question as one. */
      mode: string;
      /** The company names his tools could not find; [] when the server
       *  named none (or is older than 2026-12-07). */
      notOnFile: string[];
    }
  | { kind: "session-expired" }
  | {
      kind: "aborted";
      /** Whatever streamed before the caller aborted. */
      partialText: string;
    }
  | {
      kind: "error";
      message: string;
      /** Whatever streamed before the failure — show it with an interruption marker. */
      partialText: string;
      /** True only for the backend's own daily-quota rejection. */
      limitReached: boolean;
      /** The count that rejection carried (servers from 2026-11-27). */
      usageRemaining?: UsageRemaining;
      /** True for the server's 402: the AI account is out of credit. */
      paused: boolean;
      /** What the server said about the charge: false when the question
       *  was given back. Undefined when it said nothing (a dropped
       *  connection, an older server). */
      counted?: boolean;
      /** A tool round had been announced before the failure. */
      afterTools?: boolean;
    };

export interface SendChatOptions {
  message: string;
  history: ChatMessage[];
  accessToken: string | null;
  /** From useAuth(); enables the 401 refresh-and-retry. */
  // null: session over; undefined: the refresh could not be decided (5xx,
  // network), the session is still valid.
  refreshAccessToken?: () => Promise<string | null | undefined>;
  /** Set to target /api/companies/{id}/chat/ instead of the main assistant. */
  companyId?: number;
  /** "cross_examine" asks what the evidence does not support. */
  mode?: ChatMode;
  /** Append to this saved dialogue; null starts a new one. */
  dialogueId?: number | null;
  /** false = keep nothing server-side. */
  save?: boolean;
  /** Aborts the request (and cancels the stream) when signalled. */
  signal?: AbortSignal;
  /** Live tool activity ("Reading the 43-101"), null when it clears. */
  onStatus: (status: string | null) => void;
  /** The full accumulated answer text so far (not a delta), throttled. */
  onText: (fullText: string) => void;
  /** Sources from one tool result, as soon as it ran. */
  onSources?: (items: SocratesSource[]) => void;
}

const TEXT_FLUSH_MS = 80;

/** `not_on_file` as the final event gives it: names only, [] when absent. */
const namesNotOnFile = (value: unknown): string[] =>
  Array.isArray(value)
    ? value.filter((n): n is string => typeof n === "string" && n.trim() !== "")
    : [];

export async function sendChatMessage(
  opts: SendChatOptions,
): Promise<ChatOutcome> {
  const request = {
    message: opts.message,
    conversation_history: opts.history,
    mode: (opts.mode || "") as ChatMode,
    dialogue_id: opts.dialogueId ?? null,
    save: opts.save !== false,
  };

  let text = "";
  // Set by the first status / sources / text event: the server has begun
  // the turn, so a transport drop after this must not re-POST it.
  let anyEventReceived = false;
  let flushTimer: ReturnType<typeof setTimeout> | null = null;
  const streamedSources: SocratesSource[] = [];

  const flush = () => {
    flushTimer = null;
    opts.onText(text);
  };
  const finalFlush = () => {
    if (flushTimer) {
      clearTimeout(flushTimer);
      flush();
    }
  };

  // A step label lasts until the words that follow it. Until 2026-11-27
  // (item 16 of the engagement plan) only the first words cleared it, and
  // the page showed none once text had begun, so a tool round after a
  // preamble left the answer looking stalled; now each label is shown
  // (SocratesConversation) and each run of words after one clears it.
  let stepShown = false;
  const callbacks = {
    onStatus: (status: string) => {
      anyEventReceived = true;
      stepShown = Boolean(status);
      opts.onStatus(status);
    },
    onText: (delta: string) => {
      anyEventReceived = true;
      const first = text === "";
      text += delta;
      if (first || stepShown) {
        stepShown = false;
        opts.onStatus(null);
      }
      if (first) {
        // Paint the first words immediately; batch the rest.
        flush();
      } else if (!flushTimer) {
        flushTimer = setTimeout(flush, TEXT_FLUSH_MS);
      }
    },
    onSources: (items: SocratesSource[]) => {
      anyEventReceived = true;
      streamedSources.push(...items);
      opts.onSources?.(items);
    },
  };

  const streamOnce = async (token: string): Promise<ChatStreamResult> => {
    text = "";
    anyEventReceived = false;
    streamedSources.length = 0;
    try {
      return opts.companyId != null
        ? await claudeAPI.companyChatStream(
            opts.companyId,
            request,
            token,
            callbacks,
            opts.signal,
          )
        : await claudeAPI.chatStream(request, token, callbacks, opts.signal);
    } finally {
      finalFlush();
    }
  };

  const blockingOnce = async (token: string | null): Promise<ChatOutcome> => {
    const response =
      opts.companyId != null
        ? await claudeAPI.companyChat(
            opts.companyId,
            request,
            token || undefined,
            opts.signal,
          )
        : await claudeAPI.chat(request, token || undefined, opts.signal);
    text = response.message;
    opts.onStatus(null);
    opts.onText(text);
    const sources = response.sources ?? [];
    if (sources.length) opts.onSources?.(sources);
    return {
      kind: "answer",
      text,
      usageRemaining: response.usage_remaining,
      followUp: response.follow_up ?? null,
      sources,
      receipts: response.receipts ?? [],
      toolsCalled: (response.tool_calls ?? []).map((t) => t.tool),
      dialogueId: response.dialogue_id ?? null,
      dialogue: response.dialogue ?? null,
      firstQuestion: response.first_question === true,
      counted: response.counted !== false,
      givenBack: response.counted === false ? (response.given_back ?? "") : "",
      mode: response.mode ?? "",
      notOnFile: namesNotOnFile(response.not_on_file),
    };
  };

  const answer = (result: ChatStreamResult): ChatOutcome => ({
    kind: "answer",
    text,
    usageRemaining: result.usage_remaining,
    followUp: result.follow_up ?? null,
    // The done event carries the de-duplicated list; the streamed ones are
    // the fallback for a stream that ended without it.
    sources: result.sources ?? streamedSources.slice(),
    receipts: result.receipts ?? [],
    toolsCalled: result.tools_called ?? [],
    dialogueId: result.dialogue_id ?? null,
    dialogue: result.dialogue ?? null,
    firstQuestion: result.first_question === true,
    counted: result.counted !== false,
    givenBack: result.counted === false ? (result.given_back ?? "") : "",
    mode: result.mode ?? "",
    notOnFile: namesNotOnFile(result.not_on_file),
  });

  const aborted = (): ChatOutcome => ({ kind: "aborted", partialText: text });

  const failure = (error: unknown): ChatOutcome => {
    const limitReached = error instanceof ApiError && error.limitReached;
    const said =
      error instanceof ApiError && error.body && typeof error.body === "object"
        ? (error.body as {
            usage_remaining?: UsageRemaining;
            counted?: unknown;
            after_tools?: unknown;
          })
        : null;
    return {
      kind: "error",
      message:
        error instanceof Error ? error.message : "Failed to get response",
      partialText: text,
      limitReached,
      usageRemaining: limitReached ? said?.usage_remaining : undefined,
      paused: error instanceof ApiError && error.status === 402,
      // Only the server's own word: a failure it never reported (the
      // connection dropped) says nothing about the charge.
      counted: typeof said?.counted === "boolean" ? said.counted : undefined,
      afterTools: said?.after_tools === true || undefined,
    };
  };

  const emptyAnswer = (): ChatOutcome => ({
    kind: "error",
    message: "Socrates returned an empty answer — please try again.",
    partialText: "",
    limitReached: false,
    paused: false,
  });

  try {
    if (!opts.accessToken) {
      return await blockingOnce(null);
    }

    try {
      const result = await streamOnce(opts.accessToken);
      // A completed stream with no text is a server-side oddity. The server
      // gives the question back (since 2026-12-02; `counted` on the done
      // event says so), and a re-post here would ask it a second time
      // unseen, so it is surfaced instead.
      return text ? answer(result) : emptyAnswer();
    } catch (error) {
      if (opts.signal?.aborted) return aborted();
      if (
        error instanceof ApiError &&
        error.status === 401 &&
        opts.refreshAccessToken
      ) {
        const newToken = await opts.refreshAccessToken();
        if (newToken === null) return { kind: "session-expired" };
        // The refresh itself failed on the server or network: not a dead
        // session, so report the original error rather than "sign in again".
        if (!newToken) return failure(error);
        try {
          const result = await streamOnce(newToken);
          return text ? answer(result) : emptyAnswer();
        } catch (retryError) {
          if (opts.signal?.aborted) return aborted();
          if (retryError instanceof ApiError && retryError.status === 401) {
            return { kind: "session-expired" };
          }
          return failure(retryError);
        }
      }

      if (error instanceof ApiError) {
        // Definitive server answer (429 quota, 400, relayed provider error):
        // never re-post.
        return failure(error);
      }

      if (!text && !anyEventReceived) {
        // Transport-level failure before anything arrived — the blocking
        // endpoint may still be reachable. Once a status event has arrived
        // the server is already running the model: re-posting would run
        // (and charge) the message twice.
        return await blockingOnce(opts.accessToken);
      }

      // Died mid-answer: keep the partial text, mark the interruption.
      return failure(error);
    }
  } catch (error) {
    if (opts.signal?.aborted) return aborted();
    if (error instanceof ApiError && error.status === 401 && opts.accessToken) {
      return { kind: "session-expired" };
    }
    return failure(error);
  }
}
