"use client";

import { useEffect, useRef, useState } from "react";
import {
  armCookie,
  chooseArm,
  cookieName,
  exposureEvent,
  goalEvent,
  phase,
  readCookie,
  type Arm,
  type ExperimentId,
} from "@/lib/experiments";
import { trackAb } from "@/lib/analytics";

/**
 * The browser's side of an A/B test (lib/experiments.ts).
 *
 * `rendered` is the arm the server already chose (the profile: the proxy
 * rewrote to arm B's route, or did not). Without it the arm is chosen here,
 * after mount, and stored in the test's cookie: for a surface whose variant
 * is below the fold (a guide's Socrates block) or behind a click (the hero's
 * dropdown), where choosing after the first paint shows no flash.
 *
 * Returns the visitor's arm while the test runs and they are in it, else
 * null. `enabled` false keeps a visitor out (the hero: members, or answers
 * not yet published), with no cookie and no event.
 */
export function useAbArm(
  id: ExperimentId,
  opts: { rendered?: Arm; enabled?: boolean } = {},
): Arm | null {
  const { rendered, enabled = true } = opts;
  const [arm, setArm] = useState<Arm | null>(null);

  // The arm is read from the cookies after mount, so the server's HTML and
  // the first render agree (no hydration mismatch); the effect sets it.
  /* eslint-disable react-hooks/set-state-in-effect -- the arm is read from document.cookie after mount, which the server cannot see */
  useEffect(() => {
    if (!enabled) {
      setArm(null);
      return;
    }
    const now = new Date();
    if (phase(id, now) !== "running") {
      // A cookie set by hand still shows a variant before the start (the
      // server honours it); nothing is counted.
      if (!rendered) {
        const kept = chooseArm(
          id,
          readCookie(document.cookie, cookieName(id)),
          null,
          now,
        );
        setArm(kept && !kept.assign ? kept.arm : null);
      }
      return;
    }
    const cookies = document.cookie;
    if (rendered) {
      // In the test only if the page matches the cookie: a page cached
      // before the cookie landed is not counted under either arm.
      setArm(
        readCookie(cookies, cookieName(id)) === rendered ? rendered : null,
      );
      return;
    }
    const choice = chooseArm(
      id,
      readCookie(cookies, cookieName(id)),
      readCookie(cookies, "_ga"),
      now,
    );
    if (!choice) return;
    if (choice.assign) {
      document.cookie = armCookie(
        id,
        choice.arm,
        location.protocol === "https:",
      );
    }
    setArm(choice.arm);
  }, [id, rendered, enabled]);
  /* eslint-enable react-hooks/set-state-in-effect */

  return arm;
}

/** Whether a test is counting now (its events are sent). */
export function abCounting(id: ExperimentId): boolean {
  return phase(id, new Date()) === "running";
}

/** One exposure event per page load per test, once the arm is known. */
export function useAbExposure(id: ExperimentId, arm: Arm | null): void {
  const sent = useRef(false);
  useEffect(() => {
    if (!arm || sent.current || !abCounting(id)) return;
    sent.current = true;
    trackAb(exposureEvent(id, arm));
  }, [id, arm]);
}

/** Clicks that are never a goal: the site's own navigation and footer
 *  line, and anything inside a dialog (what opened it already counted). */
const IGNORED =
  'nav[aria-label="Main navigation"], [data-site-disclaimer], [role="dialog"], [data-ab-ignore]';

/**
 * The goal: the first qualifying click (or form submit) of the page load,
 * sent once. `qualifies` decides for a clicked link, tab or marked element.
 */
export function useAbGoal(
  id: ExperimentId,
  arm: Arm | null,
  qualifies: (el: Element) => boolean,
): void {
  const sent = useRef(false);
  const test = useRef(qualifies);
  useEffect(() => {
    test.current = qualifies;
  }, [qualifies]);
  useEffect(() => {
    if (!arm || !abCounting(id)) return;
    const fire = () => {
      if (sent.current) return;
      sent.current = true;
      trackAb(goalEvent(id, arm));
    };
    const onClick = (e: MouseEvent) => {
      const target = e.target instanceof Element ? e.target : null;
      if (!target || target.closest(IGNORED)) return;
      const el = target.closest('a[href], [role="tab"], [data-ab-goal]');
      if (el && test.current(el)) fire();
    };
    const onSubmit = (e: SubmitEvent) => {
      const form = e.target instanceof Element ? e.target : null;
      if (form && !form.closest(IGNORED) && form.closest("[data-ab-goal-form]"))
        fire();
    };
    document.addEventListener("click", onClick, true);
    document.addEventListener("submit", onSubmit, true);
    return () => {
      document.removeEventListener("click", onClick, true);
      document.removeEventListener("submit", onSubmit, true);
    };
  }, [id, arm]);
}
