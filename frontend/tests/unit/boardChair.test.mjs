// Run with `npm run test:unit`. The module is TypeScript: it is transpiled here
// with the typescript package already in devDependencies, so no Node flag is
// needed and any Node 18 or newer can run it.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import ts from "typescript";

const source = readFileSync(
  new URL("../../lib/boardChair.ts", import.meta.url),
  "utf8",
);
const js = ts.transpileModule(source, {
  compilerOptions: {
    module: ts.ModuleKind.ESNext,
    target: ts.ScriptTarget.ES2022,
  },
}).outputText;
const { chairsTheBoard } = await import(
  `data:text/javascript;base64,${Buffer.from(js).toString("base64")}`
);

const T = true;
const F = false;

// [title, is it the chair of the board]
const HAND = [
  ["Chairman of the Board and Member of the Audit Committee", T],
  ["Chair of the Audit Committee", F],
  ["Audit Committee Chair", F],
  ["Chair, Audit and Risk Committee", F],
  ["Vice Chair", F],
  ["Vice-Chairman of the Board", F],
  ["Vice Executive Chairman and Member of the Audit Committee", F],
  ["Executive Chairman", T],
  [
    "Independent Director, Chair of the Compensation and Nominating Committee",
    F,
  ],
  ["Chair, Director and Member of the Audit Committee", T],
  ["Board Chair", T],
  ["Président du conseil", T],
  ["Président du comité d’audit", F],
  ["Co-Chair", T],
  ["Lead Director", F],
  ["Chair of the Audit & Risk Committee", F],
  ["Chair of the Compensation, Nominating and Governance Committee", F],
  ["Director (Chair, Audit & Risk Committee)", F],
  ["Chairman (Audit Committee)", F],
  ["Chair of the Board’s Audit Committee", F],
  ["Audit & Risk Committee Chair", F],
  ["Audit Committee Executive Chairman", F],
  ["Independent Director and Chair of the Audit Committee", F],
  ["Chair of the Audit Committee and Director", F],
  ["Chairman, President and CEO", T],
  ["Chair of the Board, Member of Audit Committee", T],
  ["Présidente du conseil et membre du comité d’audit", T],
  ["Présidente du conseil et du comité de direction", T],
  ["Chairperson of the Nominating, Corporate Governance Committee", F],
  ["Chairman and CEO", T],
  ["Chair of the Board of Directors", T],
  ["Director; Chair, Technical Committee", F],
  ["Non-Executive Chairman", T],
  ["Chairman of the Board (Independent)", T],
  ["Chair, Health, Safety & Environment Committee", F],
  ["Chair - Audit Committee", F],
  ["Chair of HSE Committee; Director", F],
  ["Interim Chair", T],
  ["Chairman and Audit Committee Member", T],
  ["Board Chair and Compensation Committee Member", T],
  ["Non-Executive Chairman and Technical Committee Member", T],
  ["Chairman (Audit Committee Member)", T],
  ["Chairman and Chair of the Audit Committee", T],
  ["Chair of the Compensation and Leadership Development Committee", F],
  ["Chair, Independent Directors Committee", F],
  ["Chair of the Sustainability (ESG) Committee", F],
  ["Chair of the Audit (Finance) Committee", F],
  // the chair listed after another role, a seat, or a committee
  ["Vice President, Chairman of the Board", T],
  ["Executive Vice President, Chairman", T],
  ["Vice-President; Chairman", T],
  ["Audit Committee Member; Chairman of the Board", T],
  ["Member of the Audit Committee, Executive Chairman", T],
  ["Member of the Audit Committee | Chairman of the Board", T],
  ["Founder, Vice-Chairman, Chair of the Board", T],
  // a board chair who also chairs a committee, joined any way
  ["Chairman & Audit Committee Chair", T],
  ["Chairman and Audit Committee Chair", T],
  ["Chairman, Audit Committee Chair", T],
  ["Chairman | Audit Committee Chair", T],
  ["Chairman / Audit Committee Chair", T],
  ["Chairman • Audit Committee Chair", T],
  ["Chairman - Audit Committee Chair", T],
  ["Chairman (Audit Committee Chair)", T],
  ["Chairman, Audit Committee Chair and Director", T],
  ["Executive Chairman, Technical Committee Chair", T],
  ["Chairman, Compensation Committee Chairman", T],
  ["Chairman, Audit Chair", T],
  ["Member of the Audit Committee & Chairman", T],
  ["Director, Audit Committee & Chairman", T],
  ["Chairman | Chair of the Audit Committee", T],
  ["Chairman / Chair of the Audit Committee", T],
  ["Chairman • Chair of the Audit Committee", T],
  ["Chairman & Chair of the Audit Committee", T],
  ["Chairman | Director | Audit Committee", T],
  ["Chairman, Strategy and Chair of the Audit Committee", T],
  ["Chair of the Board, Audit Committee Chair", T],
  // a committee chair written without "of" or a comma, or as "<Committee> Chair"
  ["Chair Audit Committee", F],
  ["Chairman Compensation Committee", F],
  ["Chair — Audit Committee", F],
  ["Chair | Audit Committee", F],
  ["Chair / Audit Committee", F],
  ["Audit Chair", F],
  ["Compensation Chair", F],
  ["Environmental Chair", F],
  ["Reserves Chair", F],
  ["Audit Committee: Chairman", F],
  // an advisory board is not the board
  ["Chair of the Advisory Board", F],
  ["Advisory Board Chair", F],
  ["Director and Chairman of the Technical Advisory Board", F],
  ["Chairman of the Board and Chair of the Advisory Board", T],
  ["Président du conseil consultatif", F],
  ["Administrateur et président du conseil consultatif", F],
  ["Président du conseil et président du conseil consultatif", T],
  // not the chair
  ["Deputy Chairman", F],
  ["Honorary Chairman", F],
  ["Chairman Emeritus", F],
  ["Chairwoman Emerita", F],
  ["Emeritus Chairman", F],
  ["Présidente du conseil, administratrice et présidente du comité d’audit", T],
];

test("hand-written titles", () => {
  for (const [title, want] of HAND) {
    assert.equal(chairsTheBoard(title), want, title);
  }
});

// A generated grid: every head, committee and extra role, in each way a title
// links, or does not link, them. Many templates ignore the extra role, so the
// titles are counted distinct.
const HEADS = [
  "Chair",
  "Chairman",
  "Chairwoman",
  "Chairperson",
  "Executive Chairman",
  "Non-Executive Chair",
  "Interim Chair",
];
const COMMITTEES = [
  "Audit Committee",
  "Audit & Risk Committee",
  "Compensation Committee",
  "Compensation, Nominating and Governance Committee",
  "Technical Committee",
  "Sustainability (ESG) Committee",
  "Health, Safety and Environment Committee",
  "Leadership Development Committee",
  "Independent Directors Committee",
  "Audit (Finance) Committee",
  "Technical Advisory Board",
];
const EXTRAS = [
  "",
  "Director",
  "President and CEO",
  "Independent Director",
  "Lead Director",
];
const JOINS = [" and ", " & ", " | ", " / ", " • ", ", "];

test("generated grid", () => {
  const grid = new Map();
  for (const h of HEADS)
    for (const c of COMMITTEES)
      for (const e of EXTRAS) {
        const pre = e ? `${e}, ` : "";
        const add = (title, want) => grid.set(title, want);
        add(`${pre}${h} of the ${c}`, F);
        add(`${pre}${h}, ${c}`, F);
        add(`${c} ${h}`, F);
        add(`${pre}${h} (${c})`, F);
        add(`${h} - ${c}`, F);
        add(`${h} and Member of the ${c}`, T);
        add(`${h} of the Board and Member of the ${c}`, T);
        add(`${h} and ${c} Member`, T);
        add(`${h}, Director and Member of the ${c}`, T);
        add(`Vice ${h} and Member of the ${c}`, F);
        for (const j of JOINS) {
          // the chair of the board and a seat, or a committee chair, either way round
          add(`${h}${j}Chair of the ${c}`, T);
          add(`${h}${j}${c} Chair`, T);
          add(`Member of the ${c}${j}${h}`, T);
          if (j !== ", ") add(`${e || "Director"}, ${c}${j}${h}`, T);
        }
      }
  for (const [title, want] of grid) {
    assert.equal(chairsTheBoard(title), want, title);
  }
  assert.equal(grid.size, 4620, "distinct generated titles");
});
