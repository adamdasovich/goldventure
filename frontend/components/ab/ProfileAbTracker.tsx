"use client";

import type { Arm } from "@/lib/experiments";
import { useAbArm, useAbExposure, useAbGoal } from "./useAbTest";

/**
 * The profile's A/B test (prof1) in the browser: one exposure per page load
 * for a visitor whose cookie matches the arm the server rendered, and one
 * goal at the first click deeper into the company (a tab, any link on the
 * page outside the site's own navigation, a Socrates question). Mounted by
 * both routes, so both arms are measured the same way.
 */
export default function ProfileAbTracker({ rendered }: { rendered: Arm }) {
  const arm = useAbArm("prof1", { rendered });
  useAbExposure("prof1", arm);
  useAbGoal("prof1", arm, () => true);
  return null;
}
