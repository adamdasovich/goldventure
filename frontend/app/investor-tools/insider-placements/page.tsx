import Link from "next/link";
import ToolPageLayout from "../ToolPageLayout";
import { InsiderPlacementFindings } from "../ToolFindings";
import InsiderPlacementsClient from "./InsiderPlacementsClient";
import { toolLiteralNote, toolTitle } from "../tools";

export const revalidate = 3600;

/**
 * Content checked against insider_placements in core/views/insider_placements.py:
 * rows are financings announced inside the window with placement filings
 * (SEDI via TMX Money) matched by company, a date window around the round
 * and, where both are known, a price within 15% of the round's.
 */
export default function InsiderPlacementsPage() {
  return (
    <ToolPageLayout
      slug="insider-placements"
      badge="Capital Structure"
      title="Skin in the Round"
      intro="Which financings the insiders put their own money into, and how much of each round they took — from the SEDI filings directors, officers and 10% holders must make when they buy into a placement."
      tool={<InsiderPlacementsClient />}
      findings={<InsiderPlacementFindings />}
      related={["dilution-tracker", "warrant-radar", "financing-flow"]}
      relatedNote={
        <>
          A round insiders took up is still dilution;{" "}
          <Link
            href="/investor-tools/dilution-tracker"
            className="text-gold-400 hover:underline"
          >
            {toolTitle("dilution-tracker")}
          </Link>
          {toolLiteralNote("dilution-tracker")} shows what it did to the share
          count, and the{" "}
          <Link href="/insiders" className="text-gold-400 hover:underline">
            insider board
          </Link>{" "}
          shows whether the same people are also buying in the market.
        </>
      }
      sections={[
        {
          id: "what-it-does",
          heading: "What this tool does",
          body: (
            <>
              <p>
                When a junior announces a private placement, the press release
                says how much is being raised and at what price. It rarely says
                who is writing the cheques. The insiders find out first, and
                whether they participate — and how heavily — is one of the few
                honest signals a financing gives off.
              </p>
              <p>
                Canadian insiders must file every placement purchase on SEDI
                within five days. This tool matches those filings to the round
                they belong to and shows, for every financing in the window, the
                dollars insiders took, the share of the round that represents,
                and how many of them bought.
              </p>
            </>
          ),
        },
        {
          id: "how-to-read",
          heading: "How to read the output",
          body: (
            <>
              <p>
                <strong className="text-slate-100">Insiders took</strong> is the
                Canadian-dollar value of the placement filings matched to the
                round. <strong className="text-slate-100">Share</strong> is that
                value against the round&apos;s announced size; it is capped at
                100% because upsizes and tranches can make the two disagree.
              </p>
              <p>
                <strong className="text-slate-100">Insiders</strong> is the
                number of distinct people or holders who filed. Three directors
                each taking a modest slice says something different from one 10%
                holder taking the whole round: the first is management
                conviction, the second is a strategic investor, and the profile
                &apos;s Insiders tab shows which it was.
              </p>
              <p>
                Open rounds usually show nothing yet. Insiders file after the
                closing, so take-up appears when the round closes and its
                filings land, typically a week or two later.
              </p>
            </>
          ),
        },
        {
          id: "what-good-looks-like",
          heading: "What good looks like",
          body: (
            <>
              <p>
                Management taking a meaningful slice of a round at the same
                price and terms as outside investors is the pattern to look for.
                It means the people who see the drill core before you do chose
                to add, with cash, at a price the market set. Repeated across
                several rounds it is a stronger statement still.
              </p>
              <p>
                Zero insider take-up in a round is not damning on its own —
                officers of a small explorer may simply lack the cash — but a
                company whose insiders never participate while regularly raising
                is one to read more carefully. Pair it with the open-market
                record on the insider board.
              </p>
            </>
          ),
        },
        {
          id: "method",
          heading: "Method and limitations",
          body: (
            <>
              <p>
                A filing is matched to a round when it is by that company&apos;s
                insider, is dated from a week before the announcement to 45 days
                after the closing (capped at about six months), and, where both
                prices are known, its unit price is within 15% of the
                round&apos;s. It is an inference, and it is labelled as one.
              </p>
              <ul className="list-disc pl-6 flex flex-col gap-3">
                <li>
                  <strong className="text-slate-100">
                    Two rounds close together can be confused.
                  </strong>{" "}
                  The price band separates most of them; two rounds at the same
                  price within a few weeks will share filings.
                </li>
                <li>
                  <strong className="text-slate-100">
                    Dollar totals are Canadian dollars only.
                  </strong>{" "}
                  A filing priced in another currency is counted but not summed.
                </li>
                <li>
                  <strong className="text-slate-100">
                    Coverage follows TMX Money.
                  </strong>{" "}
                  Companies whose ticker TMX does not return filings for show no
                  take-up; the coverage list is maintained separately.
                </li>
                <li>
                  <strong className="text-slate-100">
                    Only announced financings are checked.
                  </strong>{" "}
                  A placement we did not capture from the company&apos;s
                  releases has no row to match against.
                </li>
              </ul>
            </>
          ),
        },
      ]}
      faqs={[
        {
          q: "Is insider participation in a private placement a good sign?",
          a: "Usually. Insiders see the results before the market does, and choosing to add at the round's price with their own cash is a clear statement. The exceptions are rounds priced well below market, where participating is close to free money, and rounds a single strategic holder takes wholesale, which is a corporate decision rather than personal conviction.",
        },
        {
          q: "Why does an open round show no insider take-up?",
          a: "Insiders file within five days of acquiring the shares, and the shares are issued at closing. A round announced this week has nothing to file yet. Take-up appears once the round closes and the filings land.",
        },
        {
          q: "How is a filing matched to a specific round?",
          a: "By company, by date (a week before the announcement to 45 days after the closing) and, when both are known, by price within 15% of the round's. Two rounds at the same price close together can share filings; the filing list on the company's Insiders tab shows the individual entries.",
        },
        {
          q: "Does a 10% holder count as an insider?",
          a: "Yes, under Canadian insider reporting rules a holder of 10% or more must file, so a strategic investor topping up in a placement appears here. The insiders count and the names on the profile's Insiders tab tell you whether the take-up was management or a strategic.",
        },
      ]}
    />
  );
}
