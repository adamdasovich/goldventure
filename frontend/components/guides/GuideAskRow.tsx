"use client";

import AskBox from "@/components/socrates/AskBox";

interface GuideAskRowProps {
  /** The guide's slug, for GA4. */
  guide: string;
  /** What the box offers to answer, to finish "Ask Socrates about …":
   *  "gold grades", "a drill result". Short: a phone shows
   *  "Ask about {topic}…" in about 31 characters. */
  topic: string;
}

/**
 * A question box under a guide's opening paragraph, on the first screen.
 *
 * The guide's full Socrates block stays where it is, after section 1 (the
 * owner's decision of 2026-11-04, kept on 2026-11-26): measured that day it
 * sat 1.5 to 3.2 screens down on a desktop and 2.4 to 5 on a phone, and
 * moving it above section 1 gained about one screen because the
 * introductions are long. In the 28 days before, 220 readers saw a guide,
 * 4 clicked a chip and 6 pressed Ask. This row is one line, so the guide's
 * own text barely moves.
 */
export default function GuideAskRow({ guide, topic }: GuideAskRowProps) {
  return (
    <AskBox
      id="guide-ask-box"
      via="guide_ask_box"
      hint={`Ask Socrates about ${topic}…`}
      hintShort={`Ask about ${topic}…`}
      context={{ guide }}
      className="mt-6"
    />
  );
}
