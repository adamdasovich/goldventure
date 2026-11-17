/**
 * "How to compare X juniors": two short sections per commodity facet,
 * rendered under the company list on /companies/commodity/<slug>.
 *
 * Added 2026-11-17: the facet pages ranked at positions 30-45 for
 * "<metal> mining stocks / companies" on 200-570 words, nearly all of
 * them company cards. Keep each body general and durable (no prices, no
 * counts, no company names): this text is not regenerated from data.
 */

export type CompareSection = { heading: string; body: string };

export const COMMODITY_COMPARE: Record<string, CompareSection[]> = {
  gold: [
    {
      heading: "Reading grade and scale",
      body: "Gold grades are reported in grams per tonne (g/t Au). Bulk-tonnage deposits mined by open pit can be economic near or below 1 g/t, while narrow-vein underground deposits generally need several grams per tonne to carry their higher mining cost. A grade means little without the width of the intercept and the size of the deposit beside it.",
    },
    {
      heading: "Stage matters more than the headline",
      body: "A grassroots explorer, a company with a first resource estimate and a developer with a feasibility study carry very different risks. Check whether the ounces are Inferred, Indicated or Measured, how much cash is on hand against the planned drilling, and how many shares were issued to get there.",
    },
  ],
  silver: [
    {
      heading: "Silver is rarely alone",
      body: "Most silver is mined together with lead, zinc, gold or copper, so resources are often quoted as silver-equivalent (AgEq). An equivalent grade depends on the metal prices and recoveries the company assumed; look for the silver-only grade and the stated assumptions before comparing two deposits.",
    },
    {
      heading: "Primary silver against by-product silver",
      body: "Juniors whose value is mostly silver move hardest with the silver price. Polymetallic projects are steadier, but they depend on base-metal prices and on the terms a smelter will pay for their concentrates.",
    },
  ],
  copper: [
    {
      heading: "Grade against tonnage",
      body: "Porphyry deposits, the source of most mined copper, are large and low grade, often well under 1% Cu, and rely on scale and on by-product gold or molybdenum. Sediment-hosted and volcanogenic massive sulphide (VMS) deposits are smaller and higher grade. Copper-equivalent (CuEq) grades fold the by-products in, so read the assumptions behind them.",
    },
    {
      heading: "Capital and time",
      body: "A large copper project can take well over a decade from discovery to production and cost billions to build, which is why junior copper developers so often end up partnered with, or acquired by, a major. Infrastructure, permitting and jurisdiction weigh as heavily as the resource.",
    },
  ],
  lithium: [
    {
      heading: "Hard rock, brine and clay",
      body: "Spodumene pegmatites are drilled and reported like other hard-rock deposits, in % Li₂O. Brines are pumped rather than mined and are judged on lithium concentration, on impurities such as magnesium, and on how the lithium will be extracted. Clay-hosted deposits are a third style with processing questions of their own.",
    },
    {
      heading: "A volatile price",
      body: "Lithium prices have swung widely in both directions in recent years, and junior valuations have moved with them. Compare projects on stage, grade and processing route rather than on where the shares traded at the last peak.",
    },
  ],
  nickel: [
    {
      heading: "Sulphide against laterite",
      body: "Nickel sulphide deposits are processed into concentrate by conventional flotation and are the usual target of Canadian juniors. Laterites, found in tropical regions, are larger but need more capital-intensive processing. Large low-grade sulphide projects trade grade for scale.",
    },
    {
      heading: "By-products",
      body: "Nickel deposits commonly carry copper, cobalt and platinum-group metals, which can supply a real share of a project's revenue. Check which metals are inside a nickel-equivalent grade and at what assumed prices.",
    },
  ],
  cobalt: [
    {
      heading: "Mostly a by-product",
      body: "Most cobalt is produced as a by-product of copper or nickel mining, so a cobalt project usually depends on the economics of the metal beside it. Primary cobalt deposits exist but are uncommon.",
    },
    {
      heading: "What to check",
      body: "Read the cobalt grade alongside the copper or nickel grade, then look at the proposed processing route and at where the product would be refined.",
    },
  ],
  uranium: [
    {
      heading: "Basin grades and everything else",
      body: "Unconformity-related deposits in Saskatchewan's Athabasca Basin can grade several percent U₃O₈ or more, far above the fractions of a percent typical of sandstone-hosted deposits elsewhere. Lower-grade sandstone deposits can still be mined cheaply by in-situ recovery (ISR), so grade alone does not rank projects.",
    },
    {
      heading: "Permitting and the contract market",
      body: "Uranium projects face long licensing timelines. Most uranium is sold under long-term contracts with utilities rather than at the spot price, so the term price matters as much as the daily quote.",
    },
  ],
  "rare-earths": [
    {
      heading: "TREO is not the whole story",
      body: "A total rare earth oxide (TREO) grade adds up every rare earth in the rock, and much of that is usually low-value cerium and lanthanum. The value sits in the magnet metals: neodymium and praseodymium (NdPr), dysprosium and terbium. Ask what share of the TREO they make up.",
    },
    {
      heading: "Metallurgy decides",
      body: "Rare earths are hard to separate, and the host mineral determines whether a deposit can be processed at a reasonable cost at all. Metallurgical test results matter as much as drill results.",
    },
  ],
  graphite: [
    {
      heading: "Flake size and purity",
      body: "Natural flake graphite is priced by flake size and carbon purity, so the size distribution of a deposit matters as much as its grade in % graphitic carbon (Cg).",
    },
    {
      heading: "Qualification",
      body: "Battery anode material has to be qualified by the customer, which takes time. An offtake agreement or a qualification milestone is a meaningful step for a graphite junior.",
    },
  ],
  "critical-minerals": [
    {
      heading: "A list, not a commodity",
      body: "Critical minerals is a policy label. Canada, the United States and the European Union each publish their own list, and the metals on them have unrelated markets: copper is vast and liquid, while graphite and the rare earths are small and opaque. Judge each company on its own metal.",
    },
    {
      heading: "Policy support",
      body: "Governments have backed critical-mineral projects with tax credits, grants and loans. In Canada, flow-through financing for critical-mineral exploration carries an enhanced federal tax credit (the CMETC).",
    },
  ],
};

/** Guides every facet page links to, with the anchor text they rank for. */
export const COMPARE_GUIDES: { href: string; label: string }[] = [
  {
    href: "/guides/how-to-evaluate-junior-mining-stocks",
    label: "How to evaluate junior mining stocks",
  },
  {
    href: "/guides/how-to-interpret-mining-drill-results",
    label: "How to read mining drill results",
  },
  {
    href: "/guides/inferred-vs-indicated-vs-measured-resources",
    label: "Inferred vs indicated vs measured resources",
  },
  {
    href: "/guides/how-junior-mining-companies-raise-money",
    label: "How junior mining companies raise money",
  },
];

/** Facets with an indexable /news/<slug> archive (the sitemap's seven). */
export const NEWS_FACET_SLUGS = new Set([
  "gold",
  "silver",
  "copper",
  "lithium",
  "nickel",
  "uranium",
  "critical-minerals",
]);
