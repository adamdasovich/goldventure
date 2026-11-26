import { useEffect } from "react";

/*
 * The company the page is showing, said by the page itself (the company
 * profile's Socrates dock publishes it), for a component in the root layout
 * that cannot see the page's data: the first-question offer after sign-up
 * (components/socrates/FirstQuestionOffer.tsx) asks about this company by
 * name. Same shape as app/investor-tools/toolCompany.ts.
 */
export type PageCompany = { id: number; name: string };

let current: PageCompany | null = null;
const listeners = new Set<() => void>();

function publish(next: PageCompany | null) {
  current = next;
  listeners.forEach((l) => l());
}

export function getPageCompany(): PageCompany | null {
  return current;
}

export function subscribePageCompany(listener: () => void) {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

/** Publish the page's company while the caller is mounted. */
export function usePublishPageCompany(id: number, name: string) {
  useEffect(() => {
    if (!Number.isFinite(id) || !name) return;
    publish({ id, name });
    return () => publish(null);
  }, [id, name]);
}

/**
 * The page's company once it is known, or null after `timeoutMs`. A profile
 * renders its dock only when its data has loaded, which can be after the
 * session is restored.
 */
export function waitForPageCompany(
  companyId: number,
  timeoutMs: number,
): Promise<PageCompany | null> {
  const hit = () => (current && current.id === companyId ? current : null);
  const now = hit();
  if (now) return Promise.resolve(now);
  return new Promise((resolve) => {
    const done = (value: PageCompany | null) => {
      window.clearTimeout(timer);
      unsubscribe();
      resolve(value);
    };
    const unsubscribe = subscribePageCompany(() => {
      const found = hit();
      if (found) done(found);
    });
    const timer = window.setTimeout(() => done(null), timeoutMs);
  });
}
