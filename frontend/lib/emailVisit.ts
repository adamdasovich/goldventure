/**
 * Whether this visit arrived from one of the platform's own emails.
 *
 * Every link in them carries utm_source=email (backend email_service.add_utm,
 * core/socrates_emails.py), and they go to account holders only. A reader who
 * follows one is usually signed out, the session lasting three days, and on
 * pressing Ask was shown "Create a free account" with sign-in as the small
 * print: the wrong first offer for someone who has an account. The Socrates
 * account card leads with "Sign in" for these visits (SocratesConversation).
 *
 * Noted at page load, in sessionStorage: /ask-socrates strips its query
 * string once it has read the question, and the reader may press Ask on a
 * later page of the same visit.
 */

const KEY = "jmi_email_visit";

/** Call once per page load (AuthProvider does). */
export function noteEmailVisit(): void {
  try {
    const params = new URLSearchParams(window.location.search);
    if (params.get("utm_source") === "email") sessionStorage.setItem(KEY, "1");
  } catch {
    /* storage blocked: the card as every visitor sees it */
  }
}

export function isEmailVisit(): boolean {
  try {
    return sessionStorage.getItem(KEY) === "1";
  } catch {
    return false;
  }
}
