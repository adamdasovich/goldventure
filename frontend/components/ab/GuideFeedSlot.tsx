"use client";

import type { ReactNode } from "react";
import { isGuideGoalHref } from "@/lib/experiments";
import { useAbArm, useAbExposure, useAbGoal } from "./useAbTest";

/**
 * The guides' A/B test (guide1): the feed (rendered on the server, passed
 * in) is shown to arm B only, chosen in the browser after mount. It sits in
 * the Socrates block, below the fold, so choosing after the first paint
 * shows no flash. Mounted in both arms: the goal (the first click into a
 * tool, a company, an index, the financings, the insider board or
 * Socrates) is measured the same way for both.
 */
export default function GuideFeedSlot({ children }: { children: ReactNode }) {
  const arm = useAbArm("guide1");
  useAbExposure("guide1", arm);
  useAbGoal(
    "guide1",
    arm,
    (el) =>
      el.hasAttribute("data-ab-goal") ||
      isGuideGoalHref(el.getAttribute("href")),
  );
  return arm === "b" ? <>{children}</> : null;
}
