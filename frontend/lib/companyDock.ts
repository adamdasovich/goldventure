/*
 * A question for the company page's Socrates dock from elsewhere on the
 * page: the question box at the top of the Overview tab
 * (components/socrates/CompanyAskBox.tsx). The dock owns the conversation
 * (components/CompanyChatbot.tsx), so the box hands it the question and the
 * dock opens itself and sends it under the company, exactly as if it had
 * been typed there: a signed-out visitor gets the account card with the
 * question kept, a member gets the answer.
 *
 * A window event, not a shared store: the two components are mounted far
 * apart in a 3,000-line page and neither needs the other's state.
 */

const EVENT = "jmi:company-dock-ask";

export function askCompanyDock(question: string): void {
  window.dispatchEvent(new CustomEvent<string>(EVENT, { detail: question }));
}

/** Listen for questions; returns the unsubscribe. */
export function onCompanyDockAsk(handler: (question: string) => void) {
  const listener = (e: Event) => {
    const question = (e as CustomEvent<string>).detail;
    if (typeof question === "string" && question.trim()) handler(question);
  };
  window.addEventListener(EVENT, listener);
  return () => window.removeEventListener(EVENT, listener);
}
