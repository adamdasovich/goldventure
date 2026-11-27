/**
 * The two things the account card shows that come from the server: the
 * offer line (what a new account gets today) and one published answer to
 * link under the button. Kept for the page load, so they can be asked for
 * before the card exists and be there when it first draws.
 *
 * Why: the pop-up that holds the card ends where the card ends
 * (components/ChatInterface.tsx). Fetched after the card appeared, as both
 * were until 2026-11-26, the offer line arrived a line longer than its
 * fallback and then the link arrived under the button, and the pop-up grew
 * twice in its first third of a second (367, 390, 455px at 1366x900).
 * AssistantProvider asks for both when a visitor with no session first
 * reaches a launcher (pointer over it, a finger on it, focus in it: `warm`)
 * and again at the click, where a chip's company is known. The pop-up's own
 * code takes 300ms or more to draw; at the click alone, on a connection not
 * yet open, the link still came after the first frame in three openings of
 * four. When they are late the card fills in as before.
 */

import { socratesAPI, type SocratesPublicRow } from "@/lib/api";
import {
  SIGNUP_OFFER_FALLBACK,
  fetchSignupOfferClient,
  type SignupOffer,
} from "@/lib/signupOffer";

let offer: SignupOffer | null = null;
let offerRequest: Promise<SignupOffer> | null = null;

/** The offer, fetched once a page load. Never rejects. */
export function loadSignupOffer(): Promise<SignupOffer> {
  offerRequest ??= fetchSignupOfferClient().then((o) => {
    if (o === SIGNUP_OFFER_FALLBACK) {
      // The endpoint failed: say so now, ask again next time.
      offerRequest = null;
    } else {
      offer = o;
    }
    return o;
  });
  return offerRequest;
}

/** The offer if it has arrived, else null. */
export function peekSignupOffer(): SignupOffer | null {
  return offer;
}

const answers = new Map<number, SocratesPublicRow | null>();
const answerRequests = new Map<number, Promise<SocratesPublicRow | null>>();

/**
 * One answer he has already given, to read without an account: about the
 * company the question is scoped to when one is published, else the newest.
 * Both lists are asked for at once, so a scoped question waits one round
 * trip, not two. Never rejects; a failure is not kept.
 */
export function loadProofAnswer(
  companyId?: number | null,
): Promise<SocratesPublicRow | null> {
  const key = companyId || 0;
  let request = answerRequests.get(key);
  if (!request) {
    request = (
      key
        ? Promise.all([socratesAPI.publicList(key), loadProofAnswer()]).then(
            ([own, newest]) => own.results?.[0] ?? newest,
          )
        : socratesAPI.publicList().then((all) => all.results?.[0] ?? null)
    )
      .then((row) => {
        answers.set(key, row);
        return row;
      })
      .catch(() => {
        answerRequests.delete(key);
        return null;
      });
    answerRequests.set(key, request);
  }
  return request;
}

/** That answer if it has arrived: undefined while it has not, null when
 *  nothing is published. */
export function peekProofAnswer(
  companyId?: number | null,
): SocratesPublicRow | null | undefined {
  return answers.get(companyId || 0);
}
