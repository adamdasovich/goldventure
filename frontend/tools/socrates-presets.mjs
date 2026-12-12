// Every preset question the site puts in front of a visitor for Ask
// Socrates, read out of the sources that hold them and written to one list:
// backend/core/test_data/socrates_presets.json. The server's
// `manage.py check_socrates_presets` asks each one and records how long the
// answer took and whether it found anything (item 9 of the engagement plan,
// 2026-11-27). A chip nobody has asked is a guess: one on the NI 43-101
// guide took 90 seconds, and one written for /companies took 103 seconds
// and US$0.43.
//
//   node tools/socrates-presets.mjs            write the list
//   node tools/socrates-presets.mjs --check    exit 1 if the list on file is out of date
//
// tests/unit/socratesPresets.test.mjs runs the same comparison, so a chip
// added or reworded without the list being regenerated fails `npm run
// test:unit`.
//
// Three kinds:
// - "fixed": a question written out in full (the full page's examples, the
//   home hero, /companies, /platform, the guides, the tool pages, the
//   analyzer).
// - "company": a wording with a {company} in it (the company panel's seven,
//   each tool page's company wording). Asked once, about a sample company.
// - "row": a chip on a row of data (a release, a financing, an insider, an
//   index, a report, an MD&A section, a briefing card). Its words are built
//   in JSX, so they are written again here, each with the fragment of source
//   it must still match: reword the chip and the check below fails until
//   this table is brought into step.
import { readFileSync, readdirSync, writeFileSync } from "node:fs";
import { fileURLToPath, pathToFileURL } from "node:url";
import path from "node:path";
import ts from "typescript";

const FRONTEND = path.resolve(
  path.dirname(fileURLToPath(import.meta.url)),
  "..",
);
export const MANIFEST_PATH = path.resolve(
  FRONTEND,
  "..",
  "backend",
  "core",
  "test_data",
  "socrates_presets.json",
);

const read = (rel) => readFileSync(path.join(FRONTEND, rel), "utf8");

/** A literal expression's value: strings, numbers, booleans, arrays and
 *  objects of those, and strings joined with +. Anything else is undefined,
 *  and the callers below insist on the fields they need. */
function literal(node) {
  if (ts.isStringLiteral(node) || ts.isNoSubstitutionTemplateLiteral(node)) {
    return node.text;
  }
  if (ts.isNumericLiteral(node)) return Number(node.text);
  if (node.kind === ts.SyntaxKind.TrueKeyword) return true;
  if (node.kind === ts.SyntaxKind.FalseKeyword) return false;
  if (node.kind === ts.SyntaxKind.NullKeyword) return null;
  if (
    ts.isParenthesizedExpression(node) ||
    ts.isAsExpression(node) ||
    ts.isSatisfiesExpression(node)
  ) {
    return literal(node.expression);
  }
  if (
    ts.isBinaryExpression(node) &&
    node.operatorToken.kind === ts.SyntaxKind.PlusToken
  ) {
    const a = literal(node.left);
    const b = literal(node.right);
    return typeof a === "string" && typeof b === "string" ? a + b : undefined;
  }
  if (ts.isArrayLiteralExpression(node)) return node.elements.map(literal);
  if (ts.isObjectLiteralExpression(node)) {
    const out = {};
    for (const p of node.properties) {
      if (
        ts.isPropertyAssignment(p) &&
        (ts.isIdentifier(p.name) || ts.isStringLiteral(p.name))
      ) {
        out[p.name.text] = literal(p.initializer);
      }
    }
    return out;
  }
  return undefined;
}

/** The value of a top-level `const NAME = <literal>` in a source file. */
function constValue(rel, name) {
  const source = ts.createSourceFile(
    rel,
    read(rel),
    ts.ScriptTarget.ES2022,
    true,
    rel.endsWith(".tsx") ? ts.ScriptKind.TSX : ts.ScriptKind.TS,
  );
  for (const statement of source.statements) {
    if (!ts.isVariableStatement(statement)) continue;
    for (const d of statement.declarationList.declarations) {
      if (ts.isIdentifier(d.name) && d.name.text === name && d.initializer) {
        const value = literal(d.initializer);
        if (value === undefined) {
          throw new Error(`${rel}: ${name} is not a plain literal`);
        }
        return value;
      }
    }
  }
  throw new Error(`${rel}: no top-level const ${name}`);
}

/** A module that imports nothing at run time, transpiled and loaded. */
async function load(rel) {
  const js = ts.transpileModule(read(rel), {
    compilerOptions: {
      module: ts.ModuleKind.ESNext,
      target: ts.ScriptTarget.ES2022,
      removeComments: true,
    },
  }).outputText;
  if (/\bfrom\s+["']/.test(js)) {
    throw new Error(`${rel} now imports something at run time`);
  }
  return import(
    `data:text/javascript;base64,${Buffer.from(js).toString("base64")}`
  );
}

const text = (value, where) => {
  if (typeof value !== "string" || !value.trim()) {
    throw new Error(`${where}: expected a question written out in full`);
  }
  return value.trim();
};

/** Chips whose words are assembled in JSX. `question` is the wording with
 *  its blanks named; `anchors` are fragments of source that spell it. */
const ROW_TEMPLATES = [
  {
    id: "row.news",
    place: "/news, a release's row",
    scope: "company",
    question:
      'What does this release add to what {company} said before? The release: "{title}" ({date}).',
    anchors: [
      [
        "app/news/ReleaseList.tsx",
        "What does this release add to what ${r.company.name} said before? The release:",
      ],
    ],
  },
  {
    id: "row.profile_news",
    place: "company profile, News tab, a release's row",
    scope: "company",
    question:
      'What does the release "{title}" add to what {company} said before?',
    anchors: [
      [
        "app/companies/[id]/CompanyDetailClient.tsx",
        'What does the release "${release.title}" add to what ${company.name} said before?',
      ],
    ],
  },
  {
    id: "row.financing",
    place:
      "/open-financings and /closed-financings, a round's card; the LIFE and flow-through guides' record feed (A/B guide1, arm B)",
    scope: "company",
    question:
      "How do these terms compare with {company}'s previous raises? The round: {terms}.",
    anchors: [
      [
        "app/open-financings/OpenFinancingsClient.tsx",
        "How do these terms compare with ${f.company_name}'s previous raises? The round: ${terms}.",
      ],
      [
        "app/closed-financings/ClosedFinancingsClient.tsx",
        "How do these terms compare with ${f.company_name}'s previous raises? The round: ${terms}.",
      ],
      [
        // roundQuestion() joins the terms with ", " and ends with "."
        "components/guides/GuideFeed.tsx",
        "How do these terms compare with ${name}'s previous raises? The round: ${terms",
      ],
    ],
  },
  {
    id: "row.profile_financing",
    place: "company profile, Financings tab, a round's row",
    scope: "company",
    question:
      "How do the terms of {company}'s {type} announced {announced} compare with its previous raises?",
    anchors: [
      [
        "app/companies/[id]/CompanyDetailClient.tsx",
        "How do the terms of ${company.name}'s ${(",
      ],
      [
        "app/companies/[id]/CompanyDetailClient.tsx",
        ").toLowerCase()} announced ${f.announced_date} compare with its previous raises?",
      ],
    ],
  },
  {
    id: "row.insider",
    place: "/insiders/people, a person's row and page",
    scope: null,
    question: "What else has {person} bought or sold, and in which companies?",
    anchors: [
      [
        "app/insiders/people/InsiderPeopleClient.tsx",
        "What else has ${displayInsiderName(p.name)} bought or sold, and in which companies?",
      ],
      [
        "app/insiders/people/InsiderPersonClient.tsx",
        "What else has ${displayInsiderName(data.name)} bought or sold, and in which companies?",
      ],
    ],
  },
  {
    id: "row.index",
    place: "/indexes and an index's page",
    scope: null,
    question: "Which members moved the {index} in the past 7 days?",
    anchors: [
      [
        "app/indexes/IndexesClient.tsx",
        "Which members moved the ${selected.name} in the past 7 days?",
      ],
      [
        "app/indexes/[code]/page.tsx",
        "Which members moved the ${idx.name} in the past 7 days?",
      ],
    ],
  },
  {
    id: "row.report",
    place:
      "company profile, a report on file; the NI 43-101 guide's record feed (A/B guide1, arm B)",
    scope: "company",
    question: "What does {report} assume?",
    anchors: [
      ["components/company/ReportsOnFile.tsx", "What does ${r.title} assume?"],
      ["components/guides/GuideFeed.tsx", "What does ${r.title} assume?"],
    ],
  },
  {
    id: "row.mda",
    place: "company profile, an MD&A section",
    scope: "company",
    question: "What does {company}'s latest MD&A say about {section}?",
    anchors: [
      [
        "components/company/MdaSections.tsx",
        "What does ${companyName}'s latest MD&A say about ${lowerFirst(s.label)}?",
      ],
    ],
  },
  {
    id: "row.briefing",
    place: "dashboard, a watched company's card and Start here",
    scope: "company",
    question: "What changed at {company} in the past {days} days?",
    anchors: [
      [
        "components/dashboard/DailyBriefing.tsx",
        "What changed at ${company.name} in the past ${windowDays} days?",
      ],
      [
        "components/dashboard/StartHere.tsx",
        "What changed at ${firstCompany.name} in the past ${windowDays} days?",
      ],
    ],
  },
];

export async function buildManifest() {
  const presets = [];
  const add = (p) =>
    presets.push({
      id: p.id,
      surface: p.surface,
      place: p.place,
      kind: p.kind,
      scope: p.scope ?? null,
      label: p.label ?? null,
      question: p.question,
      source: p.source,
    });

  // The full page's example chips, and the company panel's questions.
  const socrates = await load("lib/socrates.ts");
  socrates.EXAMPLE_PROMPTS.forEach((c, i) =>
    add({
      id: `page.example.${i + 1}`,
      surface: "full page",
      place: "/ask-socrates, an example chip",
      kind: "fixed",
      label: c.label,
      question: text(c.prompt, "EXAMPLE_PROMPTS"),
      source: "lib/socrates.ts",
    }),
  );
  // The same chips by sign-up role (item 17, 2026-11-27): the empty state
  // shows a prospector, a mining company or a broker their own six.
  for (const [role, chips] of Object.entries(socrates.ROLE_EXAMPLE_PROMPTS)) {
    chips.forEach((c, i) =>
      add({
        id: `page.example.${role}.${i + 1}`,
        surface: "full page",
        place: `an example chip for a ${role} account (page, pop-up)`,
        kind: "fixed",
        label: c.label,
        question: text(c.prompt, "ROLE_EXAMPLE_PROMPTS"),
        source: "lib/socrates.ts",
      }),
    );
  }
  socrates.companyPrompts("{company}").forEach((c, i) =>
    add({
      id: `panel.${i + 1}`,
      surface: "company panel",
      place: "a company's dock and the box on its Overview tab",
      kind: "company",
      scope: "company",
      label: c.label,
      question: text(c.prompt, "companyPrompts"),
      source: "lib/socrates.ts",
    }),
  );

  // The first question a new account is offered.
  const first = await load("lib/firstQuestion.ts");
  add({
    id: "first.companies",
    surface: "first question",
    place: "the offer after sign-up on /companies",
    kind: "fixed",
    question: text(first.FIRST_QUESTION_COMPANIES, "FIRST_QUESTION_COMPANIES"),
    source: "lib/firstQuestion.ts",
  });
  add({
    id: "first.default",
    surface: "first question",
    place: "the offer after sign-up elsewhere, and Start here",
    kind: "fixed",
    question: text(first.FIRST_QUESTION_DEFAULT, "FIRST_QUESTION_DEFAULT"),
    source: "lib/firstQuestion.ts",
  });
  add({
    id: "first.company",
    surface: "first question",
    place: "the offer after sign-up on a company's page",
    kind: "company",
    scope: "company",
    question: text(
      first.firstQuestionForCompany("{company}"),
      "firstQuestionForCompany",
    ),
    source: "lib/firstQuestion.ts",
  });

  // Home, /companies, /platform, the analyzer.
  constValue("app/HomeClient.tsx", "HERO_QUESTIONS").forEach((c, i) =>
    add({
      id: `home.hero.${i + 1}`,
      surface: "home",
      place: "home hero, the example dropdown (a chip from 640px until 2026-12-01)",
      kind: "fixed",
      label: c.label,
      question: text(c.question, "HERO_QUESTIONS"),
      source: "app/HomeClient.tsx",
    }),
  );
  constValue("app/HomeClient.tsx", "HERO_MENU_EXTRA").forEach((c, i) =>
    add({
      id: `home.menu.${i + 1}`,
      surface: "home",
      place: "home hero, the example dropdown",
      kind: "fixed",
      label: c.label,
      question: text(c.question, "HERO_MENU_EXTRA"),
      source: "app/HomeClient.tsx",
    }),
  );
  constValue(
    "app/companies/CompaniesClient.tsx",
    "COMPANIES_ASK_CHIPS",
  ).forEach((c, i) =>
    add({
      id: `companies.chip.${i + 1}`,
      surface: "companies",
      place: "/companies, a chip under the question box",
      kind: "fixed",
      label: c.label,
      question: text(c.prompt, "COMPANIES_ASK_CHIPS"),
      source: "app/companies/CompaniesClient.tsx",
    }),
  );
  constValue("components/socrates/AskSocratesPanel.tsx", "QUESTIONS").forEach(
    (q, i) =>
      add({
        id: `platform.preset.${i + 1}`,
        surface: "platform",
        place: "/platform, a preset",
        kind: "fixed",
        question: text(q, "AskSocratesPanel QUESTIONS"),
        source: "components/socrates/AskSocratesPanel.tsx",
      }),
  );
  constValue(
    "app/investor-tools/ni43-101-analyzer/page.tsx",
    "EXAMPLE_QUERIES",
  ).forEach((q, i) =>
    add({
      id: `analyzer.example.${i + 1}`,
      surface: "analyzer",
      place: "NI 43-101 analyzer, an example",
      kind: "fixed",
      question: text(q, "EXAMPLE_QUERIES"),
      source: "app/investor-tools/ni43-101-analyzer/page.tsx",
    }),
  );

  // The guides: every page that declares SOCRATES_PROMPTS.
  const guides = readdirSync(path.join(FRONTEND, "app", "guides"), {
    withFileTypes: true,
  })
    .filter((d) => d.isDirectory())
    .map((d) => d.name)
    .sort();
  for (const slug of guides) {
    const rel = `app/guides/${slug}/page.tsx`;
    let source;
    try {
      source = read(rel);
    } catch {
      continue;
    }
    if (!/\bconst SOCRATES_PROMPTS\b/.test(source)) {
      // A guide with a Socrates block must name its prompts this way, or
      // they would be left out of the list without anyone noticing.
      if (/<AskSocratesBlock\b/.test(source)) {
        throw new Error(
          `${rel} has an AskSocratesBlock but no SOCRATES_PROMPTS`,
        );
      }
      continue;
    }
    constValue(rel, "SOCRATES_PROMPTS").forEach((c, i) =>
      add({
        id: `guide.${slug}.${i + 1}`,
        surface: "guide",
        place: `/guides/${slug}, a chip`,
        kind: "fixed",
        label: c.label,
        question: text(c.prompt, `${rel} SOCRATES_PROMPTS`),
        source: rel,
      }),
    );
  }

  // The tool pages: a sector wording and a company wording each.
  for (const tool of constValue("app/investor-tools/tools.ts", "TOOLS")) {
    if (!tool.available) continue;
    const where = `tools.ts ${tool.slug}`;
    const prompt = tool.socratesPrompt ?? {};
    add({
      id: `tool.${tool.slug}.sector`,
      surface: "tool page",
      place: `/investor-tools/${tool.slug}, the chip`,
      kind: "fixed",
      label: tool.title,
      question: text(prompt.sector, `${where} sector`),
      source: "app/investor-tools/tools.ts",
    });
    const company = text(prompt.company, `${where} company`);
    if (!company.includes("{company}")) {
      throw new Error(`${where}: the company wording has no {company}`);
    }
    add({
      id: `tool.${tool.slug}.company`,
      surface: "tool page",
      place: `/investor-tools/${tool.slug}?company_id=, the chip`,
      kind: "company",
      scope: "company",
      label: tool.title,
      question: company,
      source: "app/investor-tools/tools.ts",
    });
  }

  // Chips built in JSX: each must still be spelled in its source.
  for (const row of ROW_TEMPLATES) {
    for (const [rel, fragment] of row.anchors) {
      if (!read(rel).replace(/\s+/g, " ").includes(fragment)) {
        throw new Error(
          `${row.id}: ${rel} no longer contains ${JSON.stringify(fragment)}; ` +
            "bring ROW_TEMPLATES in tools/socrates-presets.mjs into step with the chip",
        );
      }
    }
    add({
      id: row.id,
      surface: "row chip",
      place: row.place,
      kind: "row",
      scope: row.scope,
      question: row.question,
      source: [...new Set(row.anchors.map(([rel]) => rel))].join(", "),
    });
  }

  const ids = new Set();
  for (const p of presets) {
    if (ids.has(p.id)) throw new Error(`two presets share the id ${p.id}`);
    ids.add(p.id);
  }
  return {
    note:
      "Generated by frontend/tools/socrates-presets.mjs from the sources " +
      "that hold each question. Do not edit by hand: change the chip, then " +
      "run `npm run presets` in frontend/.",
    presets,
  };
}

const serialise = (manifest) => `${JSON.stringify(manifest, null, 2)}\n`;

if (
  process.argv[1] &&
  import.meta.url === pathToFileURL(process.argv[1]).href
) {
  const manifest = await buildManifest();
  if (process.argv.includes("--check")) {
    let onFile = null;
    try {
      onFile = JSON.parse(readFileSync(MANIFEST_PATH, "utf8"));
    } catch {
      // no list yet
    }
    if (JSON.stringify(onFile) !== JSON.stringify(manifest)) {
      console.error(
        "backend/core/test_data/socrates_presets.json is out of date: run `npm run presets` in frontend/",
      );
      process.exit(1);
    }
    console.log(`up to date: ${manifest.presets.length} presets`);
  } else {
    writeFileSync(MANIFEST_PATH, serialise(manifest), "utf8");
    const by = {};
    for (const p of manifest.presets) by[p.surface] = (by[p.surface] ?? 0) + 1;
    console.log(
      `${manifest.presets.length} presets written: ` +
        Object.entries(by)
          .map(([k, n]) => `${k} ${n}`)
          .join(", "),
    );
  }
}
