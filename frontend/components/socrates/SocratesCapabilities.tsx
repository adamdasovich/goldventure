import {
  CAPABILITIES_INTRO,
  CAPABILITIES_SOURCES,
  CAPABILITIES_WONT,
  CAPABILITY_SECTIONS,
} from "@/lib/socratesCapabilities";
import { questionsADay } from "@/lib/socrates";

interface SocratesCapabilitiesProps {
  /** With no session, the last line says what a free account gets. */
  signedIn: boolean;
  /** The free account's questions a day (the offer payload); 0 or less, or
   *  an implausible count, says nothing of a count. */
  dailyLimit: number;
}

/**
 * What Socrates can do (lib/socratesCapabilities.ts), set as his own message
 * in the pop-up the header's "See what Socrates can do" button opens. The
 * conversation draws the avatar and the bubble around it; this is the text.
 * Nothing is asked to show it, and the box under it is live.
 */
export default function SocratesCapabilities({
  signedIn,
  dailyLimit,
}: SocratesCapabilitiesProps) {
  return (
    <div className="text-sm leading-relaxed text-slate-200">
      <p>{CAPABILITIES_INTRO}</p>
      {CAPABILITY_SECTIONS.map((section) => (
        <section key={section.title} className="mt-3.5">
          <h3 className="text-xs font-semibold uppercase tracking-[0.12em] text-gold-400">
            {section.title}
          </h3>
          <ul className="mt-1.5 list-disc space-y-1 pl-5 text-slate-300 marker:text-gold-500/70">
            {section.items.map((item) => (
              <li key={item}>{item}</li>
            ))}
          </ul>
        </section>
      ))}
      <p className="mt-3.5 text-slate-300">{CAPABILITIES_SOURCES}</p>
      <p className="mt-3 rounded-lg border border-slate-700/60 bg-slate-800/40 px-3 py-2 text-slate-300">
        <strong className="font-semibold text-slate-100">
          What I won&apos;t do:
        </strong>{" "}
        {CAPABILITIES_WONT}
      </p>
      <p className="mt-3 text-slate-400">
        Ask me below.
        {!signedIn && dailyLimit > 0 && dailyLimit <= 100
          ? ` A free account gets ${questionsADay(dailyLimit).toLowerCase()}.`
          : ""}
      </p>
    </div>
  );
}
